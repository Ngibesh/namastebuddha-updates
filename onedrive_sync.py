"""Microsoft OneDrive backend for Namaste Buddha ERP.

Replaces/complements Google Drive when a free, no-credit-card path is required.
Uses Microsoft Graph API delegated permissions with the OAuth 2.0 device-code
flow, so no client secret and no billing account are ever required. Personal
Microsoft accounts (Outlook / Hotmail) can authorize this flow.

Design notes
------------
* device code flow: the ERP shows a one-time code; the user opens
  https://microsoft.com/devicelogin and enters it. No local redirect server
  is needed, and the flow works behind NAT, inside VMs, and on air-gapped
  LAN PCs with internet access.
* tokens are encrypted at rest using the Windows DPAPI (user scope). If
  DPAPI (win32crypt) is unavailable, token storage fails closed and the
  account is never marked CONNECTED. Plaintext tokens are never written.
* uploads are SHA-256 verified by downloading the remote object and
  comparing hashes before the result is recorded.
* all quota numbers reported by `storage_quota` are taken directly from the
  Graph API `drive` resource. Nothing is estimated or hard-coded.
"""
import datetime
import hashlib
import json
import os
import re
import time
from typing import Optional
from urllib.parse import parse_qs, quote, urlsplit

import requests

from database import DB_PATH

# Keep OneDrive state beside the ERP database, including frozen builds and
# NAMASTE_BUDDHA_DATA_DIR overrides. Never use PyInstaller's _MEIPASS here.
APP_DIR = os.path.dirname(os.path.abspath(DB_PATH))
CONFIG_PATH = os.path.join(APP_DIR, "cloud_config.json")
TOKEN_DIR = os.path.join(APP_DIR, "cloud_tokens")

_CLIENT_ID_PATTERN = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)

AUTHORITY = "https://login.microsoftonline.com/common/oauth2/v2.0"
GRAPH = "https://graph.microsoft.com/v1.0"
SCOPES = "User.Read Files.ReadWrite offline_access"

ROOT_FOLDER_NAME = "Namaste Buddha ERP"
SUBFOLDERS = (
    "DATABASE_BACKUPS",
    "STUDENT_RECORDS",
    "ADMISSION_FORMS",
    "PAYMENT_RECEIPTS",
    "EXPENSE_RECEIPTS",
    "CERTIFICATES",
    "REPORTS",
    "AUDIT_LOGS",
    "VERSIONED_SNAPSHOTS",
)

GRAPH_TIMEOUT = 60
CONNECT_TIMEOUT = 120

# Relay objects are small, immutable evidence files.  These generic byte/list
# helpers are deliberately bounded and do not change the backup upload paths.
MAX_GENERIC_FILE_BYTES = 512 * 1024
MAX_LIST_PAGE_SIZE = 200
MAX_LIST_PAGES = 100
MAX_DOWNLOAD_REDIRECTS = 5
_DOWNLOAD_HOST_SUFFIXES = (".files.1drv.com",)
_UPLOAD_HOST_SUFFIXES = (".1drv.com", ".onedrive.com", ".sharepoint.com")


class GraphRequestError(RuntimeError):
    """Sanitized Graph failure; never includes URLs, tokens, or response bodies."""

    def __init__(self, message: str, *, code: str = "graph_error",
                 status_code: Optional[int] = None) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _positive_limit(value, name: str, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise ValueError(f"{name} must be an integer between 1 and {maximum}")
    return value


def _validated_relative_path(path: str) -> str:
    if not isinstance(path, str) or not path or len(path) > 1024:
        raise ValueError("destination path is invalid")
    if path.startswith("/") or "\\" in path or any(ord(ch) < 32 for ch in path):
        raise ValueError("destination path is invalid")
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("destination path is invalid")
    return path


def _drive_url(path: str, operation: str) -> str:
    path = _validated_relative_path(path)
    encoded = "/".join(quote(part, safe="") for part in path.split("/"))
    return f"{GRAPH}/me/drive/root:/{encoded}:/{operation}"


def _validated_listing_cursor(cursor: str, path: str, page_size: int) -> str:
    if not isinstance(cursor, str) or not cursor or len(cursor) > 8192:
        raise ValueError("cursor is invalid")
    url = _validated_https_url(cursor)
    parsed = urlsplit(url)
    if parsed.path != urlsplit(_drive_url(path, "children")).path:
        raise ValueError("cursor does not belong to this folder")
    query = parse_qs(parsed.query, keep_blank_values=True)
    if query.get("$orderby") != ["name asc"]:
        raise ValueError("cursor ordering is invalid")
    if query.get("$top") != [str(page_size)]:
        raise ValueError("cursor page size does not match")
    return url


def _validated_https_url(url: str, *, allowed_suffixes=()) -> str:
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower()
        port = parsed.port
    except (TypeError, ValueError) as exc:
        raise ValueError("remote URL is invalid") from exc
    trusted = host == "graph.microsoft.com" or any(
        host.endswith(suffix) for suffix in allowed_suffixes
    )
    if (parsed.scheme != "https" or not trusted or parsed.username is not None
            or parsed.password is not None or parsed.fragment or port not in (None, 443)):
        raise ValueError("remote URL host is not trusted")
    return url


def _graph_failure(operation: str, status_code: int) -> GraphRequestError:
    if status_code in (401, 403):
        code = "unauthorized"
    elif status_code in (404,):
        code = "not_found"
    elif status_code in (409, 412):
        code = "conflict"
    elif status_code == 429:
        code = "rate_limited"
    elif status_code >= 500:
        code = "server_error"
    else:
        code = "http_error"
    return GraphRequestError(
        f"OneDrive {operation} failed with HTTP {status_code}.",
        code=code, status_code=status_code,
    )


def _response_json(response, operation: str):
    try:
        return response.json()
    except Exception:
        raise GraphRequestError(
            f"OneDrive {operation} returned invalid JSON.", code="invalid_response",
        ) from None


def _bounded_response_bytes(response, maximum: int, operation: str) -> bytes:
    declared = response.headers.get("Content-Length") if response.headers else None
    if declared is not None:
        try:
            if int(declared) > maximum:
                raise GraphRequestError(
                    f"OneDrive {operation} exceeds the byte limit.", code="size_limit",
                )
        except (TypeError, ValueError) as exc:
            raise GraphRequestError(
                f"OneDrive {operation} returned an invalid size.", code="invalid_response",
            ) from exc
    chunks = []
    total = 0
    try:
        for chunk in response.iter_content(chunk_size=64 * 1024):
            if not chunk:
                continue
            total += len(chunk)
            if total > maximum:
                raise GraphRequestError(
                    f"OneDrive {operation} exceeds the byte limit.", code="size_limit",
                )
            chunks.append(bytes(chunk))
    except GraphRequestError:
        raise
    except Exception:
        raise GraphRequestError(
            f"OneDrive {operation} failed while reading the response.", code="network_error",
        ) from None
    return b"".join(chunks)


def validate_client_id(value):
    """Return a normalized public application (client) ID or reject it.

    Microsoft Entra application client IDs are GUIDs. A secret, URL, or other
    credential is never a valid client ID and is never included in the error.
    """
    client_id = str(value or "").strip()
    if not _CLIENT_ID_PATTERN.fullmatch(client_id):
        raise ValueError(
            "Enter the public Microsoft Application (client) ID as a GUID. "
            "No client secret is required."
        )
    return client_id.lower()


def get_client_id():
    value = _load_config().get("onedrive_client_id")
    try:
        return validate_client_id(value)
    except ValueError:
        return ""


def _load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_config(data):
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)


def save_client_id(value):
    """Persist only the public client ID, preserving all other cloud settings."""
    client_id = validate_client_id(value)
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as handle:
            config = json.load(handle)
    except FileNotFoundError:
        config = {}
    except Exception as exc:
        raise RuntimeError("Existing cloud configuration is unreadable; no changes were saved.") from exc
    if not isinstance(config, dict):
        raise RuntimeError("Existing cloud configuration is not an object; no changes were saved.")
    # This flow is public-client only. Remove a legacy secret field rather than
    # preserving or requiring it; never include its value in logs or errors.
    config.pop("onedrive_client_secret", None)
    config["onedrive_client_id"] = client_id
    _save_config(config)
    return client_id


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# --------------------------------------------------------------------------
# DPAPI (Windows) encrypted token storage
# --------------------------------------------------------------------------
def _dpapi_available():
    try:
        import win32crypt  # noqa: F401
        return True
    except Exception:
        return False


def _dpapi_encrypt(data: bytes) -> bytes:
    import win32crypt
    return win32crypt.CryptProtectData(data, "namaste_buddha_onedrive", None, None, None, 0)


def _dpapi_decrypt(blob: bytes) -> bytes:
    import win32crypt
    return win32crypt.CryptUnprotectData(blob, None, None, None, 0)[1]


def token_path(label):
    safe = "".join(ch for ch in (label or "default") if ch.isalnum() or ch in "-_") or "default"
    return os.path.join(TOKEN_DIR, f"onedrive_token_{safe}.dpapi")


def save_token(label, token):
    if not _dpapi_available():
        raise RuntimeError(
            "Windows DPAPI (win32crypt) is unavailable; refusing to store the "
            "OneDrive token in plaintext. Install pywin32 or run on the primary Windows host."
        )
    os.makedirs(TOKEN_DIR, exist_ok=True)
    token = dict(token)
    token["obtained_at"] = int(time.time())
    raw = json.dumps(token, ensure_ascii=False).encode("utf-8")
    blob = _dpapi_encrypt(raw)
    with open(token_path(label), "wb") as handle:
        handle.write(blob)


def load_token(label):
    path = token_path(label)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "rb") as handle:
            raw = _dpapi_decrypt(handle.read())
        token = json.loads(raw.decode("utf-8"))
        return token if isinstance(token, dict) else None
    except Exception:
        return None


def token_present(label):
    return os.path.exists(token_path(label)) and load_token(label) is not None


# --------------------------------------------------------------------------
# OAuth 2.0 device-code flow
# --------------------------------------------------------------------------
def request_device_code(client_id, scopes=SCOPES):
    client_id = validate_client_id(client_id)
    response = requests.post(
        f"{AUTHORITY}/devicecode",
        data={"client_id": client_id, "scope": scopes},
        timeout=GRAPH_TIMEOUT,
    )
    response.raise_for_status()
    return response.json()


def poll_for_token(client_id, device_code, interval=5, expires_in=900):
    client_id = validate_client_id(client_id)
    interval = max(1, int(interval or 5))
    deadline = time.time() + max(1, int(expires_in or 900))
    while time.time() < deadline:
        time.sleep(interval)
        response = requests.post(
            f"{AUTHORITY}/token",
            data={
                "client_id": client_id,
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "device_code": device_code,
            },
            timeout=GRAPH_TIMEOUT,
        )
        try:
            body = response.json() if response.content else {}
        except ValueError:
            body = {}
        error = body.get("error")
        if response.status_code == 200:
            token = dict(body)
            # Normalize expires_in to seconds from now.
            token["expires_in"] = int(token.get("expires_in", 3600))
            return token
        if error in ("authorization_pending", "slow_down"):
            if error == "slow_down":
                interval = min(interval + 5, 30)
            continue
        if error in ("expired_token", "authorization_declined", "access_denied"):
            raise RuntimeError(f"Device-code authorization failed: {error}")
        # Never include response bodies: they can contain credential material.
        raise RuntimeError(f"Token endpoint error: {error or response.status_code}")
    raise RuntimeError("Device-code authorization timed out before completion.")


def authorize(client_id, label="primary", on_code_callback=None, expires_in=900):
    """Run the device-code flow. Returns the token dict on success.

    `on_code_callback` receives the Microsoft verification URI and the code the
    user must enter. If None, the code is printed to stdout. The access and
    refresh tokens are returned to the caller and stored only through DPAPI.
    """
    client_id = validate_client_id(client_id)
    code = request_device_code(client_id)
    verification_uri = code.get("verification_uri")
    user_code = code.get("user_code")
    if not verification_uri or not user_code or not code.get("device_code"):
        raise RuntimeError("Microsoft did not return a complete device-code challenge.")
    if on_code_callback:
        on_code_callback(verification_uri, user_code)
    else:
        print("Open:", verification_uri)
        print("Enter code:", user_code)
    interval = int(code.get("interval", 5) or 5)
    lifetime = int(code.get("expires_in") or expires_in or 900)
    token = poll_for_token(client_id, code["device_code"], interval=interval, expires_in=lifetime)
    token["client_id"] = client_id
    save_token(label, token)
    return token


def refresh_access_token(label):
    token = load_token(label)
    if not token:
        raise RuntimeError("OneDrive account is not connected.")
    refresh = token.get("refresh_token")
    if not refresh:
        # Non-expiring personal tokens still refresh via this grant only if granted
        # offline_access; without it, require re-authorization.
        raise RuntimeError("Refresh token missing; re-authorize the OneDrive account.")
    client_id = validate_client_id(token.get("client_id") or get_client_id())
    response = requests.post(
        f"{AUTHORITY}/token",
        data={
            "client_id": client_id,
            "grant_type": "refresh_token",
            "refresh_token": refresh,
            "scope": SCOPES,
        },
        timeout=GRAPH_TIMEOUT,
    )
    response.raise_for_status()
    refreshed = response.json()
    token.update(refreshed)
    if token.get("refresh_token") != refresh:
        # Microsoft rotates refresh tokens; persist the new one immediately.
        pass
    save_token(label, token)
    return token.get("access_token")


class OneDriveClient:
    """Minimal Microsoft Graph OneDrive client."""

    def __init__(self, account="primary"):
        self.account = account or "primary"
        os.makedirs(TOKEN_DIR, exist_ok=True)
        self.config = _load_config()
        self.client_id = get_client_id()

    # -- auth primitives -----------------------------------------------------
    def configured(self):
        try:
            validate_client_id(self.client_id)
            return True
        except ValueError:
            return False

    def connected(self):
        token = load_token(self.account)
        return bool(token and (token.get("access_token") or token.get("refresh_token")))

    def disconnect(self):
        try:
            os.remove(token_path(self.account))
        except FileNotFoundError:
            pass

    def _access_token(self):
        token = load_token(self.account)
        if not token:
            raise RuntimeError("OneDrive account is not connected.")
        expires_in = int(token.get("expires_in", 3600))
        obtained = int(token.get("obtained_at", 0))
        if time.time() > obtained + expires_in - 120:
            return refresh_access_token(self.account)
        return token.get("access_token")

    def _headers(self, extra=None):
        headers = {"Authorization": f"Bearer {self._access_token()}"}
        if extra:
            headers.update(extra)
        return headers

    # -- identity ------------------------------------------------------------
    def cached_identity(self):
        """Return identity previously verified by Graph, without network I/O."""
        token = load_token(self.account) or {}
        if not token.get("identity_verified") or not token.get("email"):
            return {}
        return {
            "email": token["email"],
            "display_name": token.get("display_name") or "",
            "id": token.get("sub") or "",
            "verified": True,
        }

    def verified_identity(self):
        response = requests.get(
            f"{GRAPH}/me",
            headers=self._headers(),
            timeout=GRAPH_TIMEOUT,
        )
        response.raise_for_status()
        info = response.json()
        # Microsoft identifies personal accounts by 'mail' or 'userPrincipalName'.
        email = (info.get("mail") or info.get("userPrincipalName") or "").strip().lower()
        if not email:
            raise RuntimeError("Microsoft Graph did not return an account identity.")
        token = load_token(self.account) or {}
        token["email"] = email
        token["display_name"] = info.get("displayName") or ""
        token["sub"] = info.get("id", "")
        token["identity_verified"] = True
        save_token(self.account, token)
        return {
            "email": email,
            "display_name": info.get("displayName") or "",
            "id": info.get("id", ""),
            "verified": True,
        }

    # -- storage quota ---------------------------------------------------------
    def storage_quota(self):
        response = requests.get(
            f"{GRAPH}/me/drive",
            headers=self._headers(),
            timeout=GRAPH_TIMEOUT,
        )
        response.raise_for_status()
        quota = (response.json() or {}).get("quota", {}) or {}
        total = quota.get("total")
        used = quota.get("used")
        remaining = quota.get("remaining")
        # For unmetered business plans, Microsoft returns null; report honestly.
        return {
            "limit": int(total) if total is not None else None,
            "usage": int(used) if used is not None else None,
            "remaining": int(remaining) if remaining is not None else None,
            "deleted": int(quota.get("deleted", 0) or 0),
            "state": quota.get("state", "unknown"),
        }

    # -- folders ---------------------------------------------------------------
    def _get_folder_path(self, path):
        path = path.strip("/")
        response = requests.get(
            f"{GRAPH}/me/drive/root:/{path}",
            headers=self._headers(),
            timeout=GRAPH_TIMEOUT,
        )
        if response.status_code == 404:
            return None
        response.raise_for_status()
        body = response.json()
        if body.get("error") or body.get("@microsoft.graph.downloadUrl"):
            return None
        if body.get("folder") is None:
            raise RuntimeError(f"{path} exists and is not a folder.")
        return body.get("id")

    def _create_folder(self, parent_path, name):
        parent_path = parent_path.strip("/")
        url = f"{GRAPH}/me/drive/root:/{parent_path}:/children" if parent_path else f"{GRAPH}/me/drive/root/children"
        response = requests.post(
            url,
            headers=self._headers({"Content-Type": "application/json"}),
            json={"name": name, "folder": {}, "@microsoft.graph.conflictBehavior": "fail"},
            timeout=GRAPH_TIMEOUT,
        )
        body = response.json() if response.content else {}
        if response.status_code == 409 or "nameAlreadyExists" in (body.get("error", {}).get("code", "") or ""):
            return self._get_folder_path(f"{parent_path}/{name}".strip("/"))
        response.raise_for_status()
        return response.json().get("id")

    def ensure_backup_structure(self, root_name=ROOT_FOLDER_NAME):
        """Create/locate the ERP root folder and its subfolders.

        Returns dict {subfolder_name: folder_id}.
        """
        root_id = self._get_folder_path(root_name)
        if not root_id:
            root_id = self._create_folder("", root_name)
        result = {"__root__": root_id}
        for name in SUBFOLDERS:
            folder_id = self._get_folder_path(f"{root_name}/{name}")
            if not folder_id:
                folder_id = self._create_folder(root_name, name)
            result[name] = folder_id
        return result

    # -- bounded generic file helpers -----------------------------------------
    def upload_bytes(self, destination_path: str, payload: bytes, *,
                     max_bytes: int = MAX_GENERIC_FILE_BYTES,
                     allow_overwrite: bool = False):
        """Upload exact bytes using a fail-on-conflict Graph upload session.

        A same-name/same-byte retry is a successful no-op.  The preauthorized
        upload URL is validated and never receives the Graph bearer token.
        """
        destination_path = _validated_relative_path(destination_path)
        maximum = _positive_limit(max_bytes, "max_bytes", 16 * 1024 * 1024)
        if not isinstance(payload, (bytes, bytearray)):
            raise ValueError("payload must be bytes")
        payload = bytes(payload)
        if not payload or len(payload) > maximum:
            raise ValueError("payload is empty or exceeds the byte limit")
        if not isinstance(allow_overwrite, bool):
            raise ValueError("allow_overwrite must be a boolean")
        try:
            response = requests.post(
                _drive_url(destination_path, "createUploadSession"),
                headers=self._headers({"Content-Type": "application/json"}),
                json={"item": {
                    "@microsoft.graph.conflictBehavior": (
                        "replace" if allow_overwrite else "fail"
                    ),
                    "name": destination_path.rsplit("/", 1)[-1],
                }},
                timeout=GRAPH_TIMEOUT,
            )
        except requests.RequestException:
            raise GraphRequestError(
                "OneDrive upload-session request failed.", code="network_error",
            ) from None
        try:
            if response.status_code >= 400:
                raise _graph_failure("upload-session request", response.status_code)
            body = _response_json(response, "upload-session request")
            upload_url = body.get("uploadUrl") if isinstance(body, dict) else None
            if not isinstance(upload_url, str):
                raise GraphRequestError(
                    "OneDrive did not return an upload session URL.", code="invalid_response",
                )
            try:
                upload_url = _validated_https_url(
                    upload_url, allowed_suffixes=_UPLOAD_HOST_SUFFIXES,
                )
            except ValueError:
                raise GraphRequestError(
                    "OneDrive returned an untrusted upload session URL.",
                    code="untrusted_redirect",
                ) from None
            try:
                uploaded_response = requests.put(
                    upload_url,
                    headers={
                        "Content-Range": f"bytes 0-{len(payload) - 1}/{len(payload)}",
                        "Content-Length": str(len(payload)),
                    },
                    data=payload,
                    timeout=CONNECT_TIMEOUT,
                    allow_redirects=False,
                )
            except requests.RequestException:
                raise GraphRequestError(
                    "OneDrive byte upload failed.", code="network_error",
                ) from None
            if uploaded_response.status_code >= 400:
                raise _graph_failure("byte upload", uploaded_response.status_code)
            if uploaded_response.status_code not in (200, 201):
                raise GraphRequestError(
                    "OneDrive byte upload did not complete.", code="incomplete_upload",
                )
            uploaded = _response_json(uploaded_response, "byte upload")
            if not isinstance(uploaded, dict):
                raise GraphRequestError(
                    "OneDrive returned invalid uploaded-item metadata.",
                    code="invalid_response",
                )
            return {
                "id": uploaded.get("id"),
                "name": uploaded.get("name") or destination_path.rsplit("/", 1)[-1],
                "size": uploaded.get("size"),
            }
        except GraphRequestError as exc:
            if not allow_overwrite and exc.code == "conflict":
                try:
                    existing = self.download_bytes(
                        destination_path, max_bytes=maximum,
                    )
                except GraphRequestError:
                    raise exc from None
                if existing == payload:
                    return {
                        "id": None,
                        "name": destination_path.rsplit("/", 1)[-1],
                        "size": len(payload),
                    }
            raise

    def download_bytes(self, destination_path: str, *,
                       max_bytes: int = MAX_GENERIC_FILE_BYTES) -> bytes:
        """Download bounded bytes without forwarding auth across redirects."""
        destination_path = _validated_relative_path(destination_path)
        maximum = _positive_limit(max_bytes, "max_bytes", 16 * 1024 * 1024)
        url = _drive_url(destination_path, "content")
        headers = self._headers()
        for redirect_count in range(MAX_DOWNLOAD_REDIRECTS + 1):
            try:
                response = requests.get(
                    url, headers=headers, timeout=CONNECT_TIMEOUT,
                    stream=True, allow_redirects=False,
                )
            except requests.RequestException:
                raise GraphRequestError(
                    "OneDrive download request failed.", code="network_error",
                ) from None
            try:
                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get("Location")
                    if not isinstance(location, str):
                        raise GraphRequestError(
                            "OneDrive returned an invalid download redirect.",
                            code="invalid_response",
                        )
                    try:
                        url = _validated_https_url(
                            location, allowed_suffixes=_DOWNLOAD_HOST_SUFFIXES,
                        )
                    except ValueError:
                        raise GraphRequestError(
                            "OneDrive download redirect host is not trusted.",
                            code="untrusted_redirect",
                        ) from None
                    if redirect_count == MAX_DOWNLOAD_REDIRECTS:
                        raise GraphRequestError(
                            "OneDrive download redirect limit was exceeded.",
                            code="redirect_limit",
                        )
                    # A preauthorized CDN URL must never receive Authorization.
                    headers = {}
                    continue
                if response.status_code >= 400:
                    raise _graph_failure("download", response.status_code)
                return _bounded_response_bytes(response, maximum, "download")
            finally:
                close = getattr(response, "close", None)
                if callable(close):
                    close()

    def list_folder_page(self, path: str, cursor: Optional[str] = None, *,
                         page_size: int = 100):
        """Return one deterministic name-ordered page and an opaque cursor.

        Only Graph nextLink URLs are accepted as cursors; arbitrary URLs can
        never receive the bearer token.  Returned items exclude download URLs.
        """
        path = _validated_relative_path(path)
        page_size = _positive_limit(page_size, "page_size", MAX_LIST_PAGE_SIZE)
        if cursor is None:
            url = _drive_url(path, "children")
            params = {
                "$select": "id,name,size,lastModifiedDateTime,file,folder",
                "$orderby": "name asc",
                "$top": page_size,
            }
        else:
            try:
                url = _validated_listing_cursor(cursor, path, page_size)
            except ValueError:
                raise ValueError("cursor is invalid") from None
            params = None
        try:
            response = requests.get(
                url, headers=self._headers(), params=params,
                timeout=GRAPH_TIMEOUT, allow_redirects=False,
            )
        except requests.RequestException:
            raise GraphRequestError(
                "OneDrive folder listing failed.", code="network_error",
            ) from None
        if response.status_code == 404 and cursor is None:
            return (), None
        if response.status_code >= 400:
            raise _graph_failure("folder listing", response.status_code)
        body = _response_json(response, "folder listing")
        values = body.get("value") if isinstance(body, dict) else None
        if not isinstance(values, list) or len(values) > page_size:
            raise GraphRequestError(
                "OneDrive returned an invalid folder page.", code="invalid_response",
            )
        items = []
        for value in values:
            if not isinstance(value, dict) or not isinstance(value.get("name"), str):
                raise GraphRequestError(
                    "OneDrive returned invalid folder metadata.", code="invalid_response",
                )
            size = value.get("size")
            if size is not None and (
                isinstance(size, bool) or not isinstance(size, int) or size < 0
            ):
                raise GraphRequestError(
                    "OneDrive returned invalid item size.", code="invalid_response",
                )
            items.append({
                "id": value.get("id") if isinstance(value.get("id"), str) else None,
                "name": value["name"],
                "size": size,
                "is_folder": isinstance(value.get("folder"), dict),
                "is_file": isinstance(value.get("file"), dict),
                "last_modified": value.get("lastModifiedDateTime"),
            })
        next_cursor = body.get("@odata.nextLink") if isinstance(body, dict) else None
        if next_cursor is not None:
            if not isinstance(next_cursor, str):
                raise GraphRequestError(
                    "OneDrive returned an invalid listing cursor.", code="invalid_response",
                )
            try:
                _validated_https_url(next_cursor)
                _validated_listing_cursor(next_cursor, path, page_size)
            except ValueError:
                raise GraphRequestError(
                    "OneDrive returned an untrusted or mismatched listing cursor.",
                    code="untrusted_redirect",
                ) from None
        return tuple(items), next_cursor

    def list_folder(self, path: str, *, page_size: int = 100,
                    max_pages: int = MAX_LIST_PAGES):
        """List a folder with bounded pages/items in deterministic name order."""
        page_size = _positive_limit(page_size, "page_size", MAX_LIST_PAGE_SIZE)
        max_pages = _positive_limit(max_pages, "max_pages", MAX_LIST_PAGES)
        items = []
        cursor = None
        for _ in range(max_pages):
            page, cursor = self.list_folder_page(path, cursor, page_size=page_size)
            items.extend(page)
            if cursor is None:
                return tuple(items)
        raise GraphRequestError(
            "OneDrive folder listing page limit was exceeded.", code="page_limit",
        )

    # -- backup files ----------------------------------------------------------
    def _upload_small(self, path, destination_path):
        destination_path = destination_path.strip("/")
        with open(path, "rb") as handle:
            payload = handle.read()
        response = requests.put(
            f"{GRAPH}/me/drive/root:/{destination_path}:/content",
            headers=self._headers({"Content-Type": "application/octet-stream"}),
            data=payload,
            timeout=CONNECT_TIMEOUT,
        )
        response.raise_for_status()
        return response.json()

    def _upload_resumable(self, path, destination_path):
        destination_path = destination_path.strip("/")
        total = os.path.getsize(path)
        response = requests.post(
            f"{GRAPH}/me/drive/root:/{destination_path}:/createUploadSession",
            headers=self._headers({"Content-Type": "application/json"}),
            json={
                "item": {
                    "@microsoft.graph.conflictBehavior": "replace",
                    "name": os.path.basename(path),
                }
            },
            timeout=GRAPH_TIMEOUT,
        )
        response.raise_for_status()
        upload_url = response.json()["uploadUrl"]
        chunk = 4 * 1024 * 1024
        with open(path, "rb") as handle:
            start = 0
            uploaded = None
            while start < total:
                handle.seek(start)
                data = handle.read(chunk)
                end = start + len(data) - 1
                response = requests.put(
                    upload_url,
                    headers={
                        "Content-Range": f"bytes {start}-{end}/{total}",
                        "Content-Length": str(len(data)),
                    },
                    data=data,
                    timeout=CONNECT_TIMEOUT,
                )
                if response.status_code not in (200, 201, 202):
                    response.raise_for_status()
                if response.status_code in (200, 201):
                    uploaded = response.json()
                start = end + 1
        return uploaded or {}

    def upload(self, path, destination_path):
        if not os.path.exists(path):
            raise RuntimeError(f"Backup file not found: {path}")
        size = os.path.getsize(path)
        if size <= 4 * 1024 * 1024:
            uploaded = self._upload_small(path, destination_path)
        else:
            uploaded = self._upload_resumable(path, destination_path)
        return {
            "id": uploaded.get("id"),
            "name": uploaded.get("name") or os.path.basename(path),
            "size": uploaded.get("size"),
            "web_url": uploaded.get("webUrl"),
        }

    def download_raw(self, item_id, destination):
        response = requests.get(
            f"{GRAPH}/me/drive/items/{item_id}/content",
            headers=self._headers(),
            timeout=CONNECT_TIMEOUT,
            allow_redirects=True,
        )
        response.raise_for_status()
        with open(destination, "wb") as handle:
            handle.write(response.content)
        return destination

    def download_path_raw(self, destination_path, destination):
        destination_path = destination_path.strip("/")
        response = requests.get(
            f"{GRAPH}/me/drive/root:/{destination_path}:/content",
            headers=self._headers(),
            timeout=CONNECT_TIMEOUT,
            allow_redirects=True,
        )
        response.raise_for_status()
        with open(destination, "wb") as handle:
            handle.write(response.content)
        return destination

    def upload_verified(self, path, destination_path):
        """Upload, download and SHA-256 verify the round trip."""
        expected = _sha256_file(path)
        uploaded = self.upload(path, destination_path)
        item_id = uploaded.get("id")
        if not item_id:
            raise RuntimeError("Microsoft Graph did not return an uploaded item ID.")
        roundtrip = os.path.join(APP_DIR, "cloud_roundtrip_onedrive.tmp")
        try:
            self.download_raw(item_id, roundtrip)
            actual = _sha256_file(roundtrip)
            if actual != expected:
                raise RuntimeError(
                    f"OneDrive upload SHA-256 mismatch. local={expected} remote={actual}"
                )
        finally:
            try:
                os.remove(roundtrip)
            except OSError:
                pass
        uploaded["sha256"] = expected
        uploaded["verified"] = True
        return uploaded

    def list_backups(self, subfolder="DATABASE_BACKUPS"):
        path = f"{ROOT_FOLDER_NAME}/{subfolder}".strip("/")
        response = requests.get(
            f"{GRAPH}/me/drive/root:/{path}:/children",
            headers=self._headers(),
            params={"$select": "id,name,size,lastModifiedDateTime", "$orderby": "lastModifiedDateTime desc", "$top": 50},
            timeout=GRAPH_TIMEOUT,
        )
        if response.status_code == 404:
            return []
        response.raise_for_status()
        return response.json().get("value", [])
