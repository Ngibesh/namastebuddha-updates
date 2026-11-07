"""Cloud backup helpers.

Two independent paths are provided:

1. ``FolderBackup`` copies verified SQLite backups into any folder the user
   chooses. If that folder is inside Google Drive, OneDrive or Dropbox desktop
   sync, the backup is uploaded by the provider's own client. This path is
   fully testable without credentials.

2. ``GoogleDriveClient`` talks to the Google Drive REST API directly using an
   OAuth 2.0 installed-application flow. It requires the user's own OAuth
   client JSON (Desktop app) from Google Cloud Console. No client credentials
   are bundled with this software, so live Drive upload cannot be verified in
   this environment.
"""
import datetime
import hashlib
import json
import os
import secrets
import shutil
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

import requests

from database import DB_PATH, backup_database, get_db, record_audit, restore_database, validate_database

APP_DIR = os.path.dirname(DB_PATH)
CONFIG_PATH = os.path.join(APP_DIR, "cloud_config.json")
TOKEN_DIR = os.path.join(APP_DIR, "cloud_tokens")
DEFAULT_CLIENT_PATH = os.path.join(APP_DIR, "google_client_secret.json")
SCOPES = "https://www.googleapis.com/auth/drive.file"
ROOT_FOLDER_NAME = "NAMASTE BUDDHA"
BACKUP_SUBFOLDERS = (
    "DATABASE_BACKUPS",
    "STUDENT_RECORDS",
    "ADMISSION_FORMS",
    "PAYMENT_RECEIPTS",
    "EXPENSE_RECEIPTS",
    "CERTIFICATES",
    "REPORTS",
    "COMPANY_ASSETS",
    "APPLICATION_CONFIG",
    "AUDIT_LOGS",
    "VERSIONED_SNAPSHOTS",
)


def _load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_config(data):
    os.makedirs(APP_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def list_connected_account_labels():
    """Return account labels that have a local token file."""
    labels = []
    if not os.path.isdir(TOKEN_DIR):
        return labels
    for name in sorted(os.listdir(TOKEN_DIR)):
        if name.startswith("token_") and name.endswith(".json"):
            labels.append(name[len("token_"):-len(".json")])
    return labels


def storage_overview(accounts=None, timeout=30):
    """Summarize each connected Google account independently.

    Google quotas are never pooled. The combined value below is the sum of
    verified quotas only and is provided for planning; each account keeps its
    own authoritative limit/usage values.
    """
    accounts = list(accounts or list_connected_account_labels())
    overview = []
    combined_limit = 0
    combined_usage = 0
    for account in accounts:
        client = GoogleDriveClient(account)
        identity = client.verified_identity() if client.connected() else {}
        quota = client.storage_quota() if client.connected() else {}
        limit = int(quota.get("limit") or 0) if quota else 0
        usage = int(quota.get("usage") or 0) if quota else 0
        combined_limit += limit
        combined_usage += usage
        overview.append({
            "account": account,
            "email": identity.get("email", ""),
            "verified": bool(identity.get("email_verified")),
            "limit_bytes": limit,
            "used_bytes": usage,
            "remaining_bytes": max(0, limit - usage) if limit else 0,
            "connected": bool(client.connected()),
        })
    return {
        "accounts": overview,
        "combined_verified_limit_bytes": combined_limit,
        "combined_verified_usage_bytes": combined_usage,
    }


DEFAULT_THRESHOLDS = {"warning": 75, "critical": 90, "stop": 95}
DEFAULT_ACCOUNT_META = {
    "role": "Secondary Storage",
    "priority": 99,
    "enabled": True,
    "auto_upload": True,
    "allocation_limit_bytes": None,
    "categories": [],
    "status": "Authorization Required",
    "last_error": "",
    "last_upload_at": "",
    "last_sync_at": "",
}


def _account_meta_from_config(label):
    accounts = _load_config().get("accounts", {})
    meta = dict(DEFAULT_ACCOUNT_META)
    if isinstance(accounts.get(label), dict):
        meta.update(accounts[label])
    meta["label"] = label
    return meta


def save_account_meta(label, **updates):
    config = _load_config()
    accounts = config.get("accounts", {})
    if not isinstance(accounts, dict):
        accounts = {}
    current = dict(DEFAULT_ACCOUNT_META)
    if isinstance(accounts.get(label), dict):
        current.update(accounts[label])
    current.update(updates)
    current["updated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    accounts[label] = current
    config["accounts"] = accounts
    _save_config(config)
    return current


def get_allocation_settings():
    allocation = _load_config().get("allocation", {})
    settings = {
        "strategy": allocation.get("strategy", "least-used-first"),
        "manual_account": allocation.get("manual_account", ""),
        "thresholds": dict(DEFAULT_THRESHOLDS),
    }
    thresholds = allocation.get("thresholds", {})
    if isinstance(thresholds, dict):
        for key in DEFAULT_THRESHOLDS:
            try:
                settings["thresholds"][key] = float(thresholds.get(key, DEFAULT_THRESHOLDS[key]))
            except Exception:
                settings["thresholds"][key] = DEFAULT_THRESHOLDS[key]
    return settings


def save_allocation_settings(strategy=None, manual_account=None, thresholds=None):
    config = _load_config()
    allocation = config.get("allocation", {})
    if strategy is not None:
        allocation["strategy"] = strategy
    if manual_account is not None:
        allocation["manual_account"] = manual_account
    if thresholds is not None:
        allocation["thresholds"] = thresholds
    config["allocation"] = allocation
    _save_config(config)
    return get_allocation_settings()


def list_storage_accounts(include_quota=True):
    labels = []
    for label in list_connected_account_labels():
        if label not in labels:
            labels.append(label)
    accounts_cfg = _load_config().get("accounts", {})
    if isinstance(accounts_cfg, dict):
        for label in accounts_cfg:
            if label not in labels:
                labels.append(label)
    overview_map = {}
    if include_quota:
        for item in storage_overview(accounts=labels).get("accounts", []):
            overview_map[item["account"]] = item
    accounts = []
    for label in labels:
        meta = _account_meta_from_config(label)
        overview = overview_map.get(label, {})
        accounts.append({
            "label": label,
            "email": overview.get("email", ""),
            "connected": bool(overview.get("connected")),
            "verified": bool(overview.get("verified")),
            "role": meta.get("role", "Secondary Storage"),
            "priority": meta.get("priority", 99),
            "enabled": bool(meta.get("enabled", True)),
            "auto_upload": bool(meta.get("auto_upload", True)),
            "allocation_limit_bytes": meta.get("allocation_limit_bytes"),
            "categories": meta.get("categories", []),
            "status": meta.get("status", "Authorization Required"),
            "last_error": meta.get("last_error", ""),
            "last_upload_at": meta.get("last_upload_at", ""),
            "last_sync_at": meta.get("last_sync_at", ""),
            "limit_bytes": overview.get("limit_bytes", 0),
            "used_bytes": overview.get("used_bytes", 0),
            "remaining_bytes": overview.get("remaining_bytes", 0),
            "usage_percent": (overview.get("used_bytes", 0) / overview.get("limit_bytes", 1) * 100)
            if overview.get("limit_bytes") else 0,
        })
    return sorted(accounts, key=lambda item: (item["priority"], item["label"]))


def choose_account_for_upload(size_bytes=0, category=None, manual_account=None):
    settings = get_allocation_settings()
    manual = manual_account or settings.get("manual_account")
    strategy = settings.get("strategy", "least-used-first")
    stop_pct = float(settings["thresholds"].get("stop", 95))
    accounts = [a for a in list_storage_accounts(include_quota=True) if a["connected"] and a["enabled"]]
    if manual:
        candidates = [a for a in accounts if a["label"] == manual]
    else:
        candidates = [a for a in accounts if a["auto_upload"]]
    if category:
        scoped = [a for a in candidates if not a["categories"] or category in a["categories"]]
        if scoped:
            candidates = scoped
    eligible = []
    for account in candidates:
        limit = account.get("limit_bytes") or 0
        usage_pct = account.get("usage_percent", 0)
        if limit and usage_pct >= stop_pct:
            continue
        alloc_limit = account.get("allocation_limit_bytes")
        if alloc_limit and account.get("used_bytes", 0) >= alloc_limit:
            continue
        if limit and (limit - account.get("used_bytes", 0)) < size_bytes:
            continue
        eligible.append(account)
    if not eligible:
        return None
    if strategy == "priority-based" or strategy == "primary-first":
        return sorted(eligible, key=lambda item: (item["priority"], item["usage_percent"]))[0]["label"]
    if strategy == "capacity-aware":
        return sorted(eligible, key=lambda item: item["remaining_bytes"], reverse=True)[0]["label"]
    return sorted(eligible, key=lambda item: (item["usage_percent"], item["priority"]))[0]["label"]


def create_drive_job(category, file_path, source_entity=None, source_id=None):
    if not file_path or not os.path.exists(file_path):
        raise RuntimeError("Drive job file not found.")
    now = datetime.datetime.now().isoformat(timespec="seconds")
    conn = get_db()
    try:
        cur = conn.execute(
            """INSERT INTO drive_jobs(category,file_path,file_name,sha256,status,source_entity,source_id,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (category, file_path, os.path.basename(file_path), _sha256_file(file_path), "QUEUED",
             source_entity, source_id, now, now),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def list_drive_jobs(status=None, limit=100):
    conn = get_db()
    try:
        if status:
            rows = conn.execute("SELECT * FROM drive_jobs WHERE status=? ORDER BY id DESC LIMIT ?", (status, limit)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM drive_jobs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _set_drive_job(job_id, **updates):
    allowed = {"status", "account_label", "file_id", "attempts", "last_error", "updated_at"}
    fields = [f"{key}=?" for key in updates if key in allowed]
    if not fields:
        return
    values = [updates[key] for key in updates if key in allowed]
    values.append(datetime.datetime.now().isoformat(timespec="seconds"))
    conn = get_db()
    try:
        conn.execute(f"UPDATE drive_jobs SET {','.join(fields)}, updated_at=? WHERE id=?", (*values, job_id))
        conn.commit()
    finally:
        conn.close()


def process_drive_jobs_once(limit=10):
    now = datetime.datetime.now().isoformat(timespec="seconds")
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT * FROM drive_jobs WHERE status IN ('QUEUED','RETRY_SCHEDULED') ORDER BY id LIMIT ?",
            (limit,),
        ).fetchall()
        jobs = [dict(r) for r in rows]
    finally:
        conn.close()
    results = []
    for job in jobs:
        job_id = job["id"]
        attempts = int(job.get("attempts") or 0) + 1
        _set_drive_job(job_id, status="UPLOADING", attempts=attempts, last_error="")
        try:
            size = os.path.getsize(job["file_path"]) if os.path.exists(job["file_path"]) else 0
            label = choose_account_for_upload(size_bytes=size, category=job.get("category"))
            if not label:
                _set_drive_job(job_id, status="RETRY_SCHEDULED", last_error="No eligible connected Drive account.")
                results.append({"id": job_id, "status": "RETRY_SCHEDULED"})
                continue
            client = GoogleDriveClient(label)
            _set_drive_job(job_id, status="VERIFYING", account_label=label)
            uploaded = client.upload_verified(job["file_path"])
            _set_drive_job(job_id, status="SYNCHRONIZED", account_label=label, file_id=uploaded.get("id", ""))
            save_account_meta(label, status="Connected", last_error="", last_upload_at=now, last_sync_at=now)
            record_audit("system", "Drive upload verified", f"job={job_id} account={label}")
            results.append({"id": job_id, "status": "SYNCHRONIZED", "account": label})
        except Exception as exc:
            message = str(exc)
            if "revoked" in message.lower() or "401" in message or "unauthorized" in message.lower():
                status = "ACCESS_REVOKED"
            elif attempts >= 5:
                status = "FAILED"
            else:
                status = "RETRY_SCHEDULED"
            _set_drive_job(job_id, status=status, last_error=message[:500])
            record_audit("system", "Drive upload failed", f"job={job_id} status={status} error={message[:200]}")
            results.append({"id": job_id, "status": status, "error": message})
    return results


def get_storage_dashboard():
    accounts = list_storage_accounts(include_quota=True)
    jobs = list_drive_jobs(limit=500)
    counts = {}
    for job in jobs:
        counts[job["status"]] = counts.get(job["status"], 0) + 1
    conn = get_db()
    try:
        pending_sync = conn.execute("SELECT COUNT(*) FROM sync_outbox WHERE synced=0").fetchone()[0]
    finally:
        conn.close()
    return {
        "accounts": accounts,
        "combined_limit_bytes": sum(a.get("limit_bytes", 0) for a in accounts),
        "combined_used_bytes": sum(a.get("used_bytes", 0) for a in accounts),
        "combined_remaining_bytes": sum(a.get("remaining_bytes", 0) for a in accounts),
        "job_counts": counts,
        "pending_sync": pending_sync,
        "allocation": get_allocation_settings(),
    }


class FolderBackup:
    """Verified backup into a user-selected folder (may be cloud-synced)."""

    def __init__(self, folder=None, keep=30):
        self.folder = folder or _load_config().get("folder", "")
        self.keep = keep

    def set_folder(self, folder):
        self.folder = folder
        config = _load_config()
        config["folder"] = folder
        _save_config(config)

    def available(self):
        return bool(self.folder) and os.path.isdir(self.folder)

    def backup(self):
        if not self.available():
            raise RuntimeError("Choose an existing backup folder first.")
        source = backup_database(tag="cloud")
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        destination = os.path.join(self.folder, f"namaste_buddha_{stamp}.db")
        shutil.copy2(source, destination)
        ok, message = validate_database(destination)
        if not ok:
            try:
                os.remove(destination)
            except OSError:
                pass
            raise RuntimeError(f"Cloud copy failed verification: {message}")
        self._prune()
        return destination

    def list_backups(self):
        if not self.available():
            return []
        items = []
        for name in os.listdir(self.folder):
            if name.startswith("namaste_buddha_") and name.endswith(".db"):
                path = os.path.join(self.folder, name)
                try:
                    items.append((name, os.path.getsize(path),
                                  datetime.datetime.fromtimestamp(os.path.getmtime(path))))
                except OSError:
                    continue
        return sorted(items, key=lambda item: item[2], reverse=True)

    def restore_latest(self):
        items = self.list_backups()
        if not items:
            raise RuntimeError("No cloud backups found in the selected folder.")
        latest = os.path.join(self.folder, items[0][0])
        return restore_database(latest)

    def _prune(self):
        items = self.list_backups()
        for name, _, _ in items[self.keep:]:
            try:
                os.remove(os.path.join(self.folder, name))
            except OSError:
                pass


class _OAuthCatcher(BaseHTTPRequestHandler):
    code = None
    state = None

    def do_GET(self):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        _OAuthCatcher.code = (query.get("code") or [None])[0]
        _OAuthCatcher.state = (query.get("state") or [None])[0]
        body = b"<html><body style='font-family:Segoe UI;padding:40px'><h2>Namaste Buddha</h2><p>Authorization received. You can close this window.</p></body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class GoogleDriveClient:
    """Minimal Google Drive REST client with per-account token storage."""

    def __init__(self, account="default"):
        self.account = account or "default"
        os.makedirs(TOKEN_DIR, exist_ok=True)
        self.config = _load_config()
        self.client_path = self.config.get("google_client", DEFAULT_CLIENT_PATH)
        safe = "".join(ch for ch in self.account if ch.isalnum() or ch in "-_") or "default"
        self.token_path = os.path.join(TOKEN_DIR, f"token_{safe}.json")

    def configured(self):
        return os.path.exists(self.client_path)

    def connected(self):
        token = self._load_token() if os.path.exists(self.token_path) else None
        return bool(token and (token.get("access_token") or token.get("refresh_token")))

    def disconnect(self):
        """Disconnect this local account without deleting the OAuth client."""
        try:
            os.remove(self.token_path)
        except FileNotFoundError:
            pass

    def _client_data(self):
        if not self.configured():
            raise RuntimeError("Google OAuth client JSON is not configured.")
        with open(self.client_path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data.get("installed") or data.get("web") or data

    def _load_token(self):
        if not self.connected():
            return None
        try:
            with open(self.token_path, "r", encoding="utf-8") as handle:
                return json.load(handle)
        except Exception:
            return None

    def _save_token(self, token):
        token["obtained_at"] = int(time.time())
        with open(self.token_path, "w", encoding="utf-8") as handle:
            json.dump(token, handle, indent=2)

    def authorize(self, timeout=180):
        client = self._client_data()
        client_id = client.get("client_id")
        client_secret = client.get("client_secret")
        if not client_id or not client_secret:
            raise RuntimeError("OAuth client JSON is missing client_id/client_secret.")
        state = secrets.token_urlsafe(16)
        redirect_uri = "http://127.0.0.1:8765/"
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": SCOPES,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
        url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(params)
        _OAuthCatcher.code = None
        _OAuthCatcher.state = None
        server = HTTPServer(("127.0.0.1", 8765), _OAuthCatcher)
        thread = threading.Thread(target=server.handle_request, daemon=True)
        thread.start()
        webbrowser.open(url)
        deadline = time.time() + timeout
        while time.time() < deadline and _OAuthCatcher.code is None:
            time.sleep(0.25)
        server.server_close()
        if not _OAuthCatcher.code:
            raise RuntimeError("Google authorization was not completed.")
        if _OAuthCatcher.state != state:
            raise RuntimeError("OAuth state mismatch.")
        response = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": _OAuthCatcher.code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
            timeout=30,
        )
        response.raise_for_status()
        token = response.json()
        token["client_id"] = client_id
        token["client_secret"] = client_secret
        self._save_token(token)
        try:
            identity = self.verify_identity()
        except Exception:
            identity = {}
        if identity.get("email"):
            token["email"] = identity["email"]
            token["email_verified"] = bool(identity.get("email_verified"))
            self._save_token(token)
        return self.account

    def _access_token(self):
        token = self._load_token()
        if not token:
            raise RuntimeError("Google Drive account is not connected.")
        if token.get("expires_in") and token.get("obtained_at"):
            if time.time() > int(token["obtained_at"]) + int(token["expires_in"]) - 60:
                response = requests.post(
                    "https://oauth2.googleapis.com/token",
                    data={
                        "client_id": token.get("client_id"),
                        "client_secret": token.get("client_secret"),
                        "refresh_token": token.get("refresh_token"),
                        "grant_type": "refresh_token",
                    },
                    timeout=30,
                )
                response.raise_for_status()
                refreshed = response.json()
                token.update(refreshed)
                self._save_token(token)
        return token.get("access_token")

    def _headers(self):
        return {"Authorization": f"Bearer {self._access_token()}"}

    def verified_identity(self):
        """Verify and return Google OIDC user info without trusting form input."""
        response = requests.get(
            "https://www.googleapis.com/oauth2/v3/userinfo",
            headers=self._headers(),
            timeout=30,
        )
        response.raise_for_status()
        info = response.json()
        email = (info.get("email") or "").strip().lower()
        if not email:
            raise RuntimeError("Google did not return a verified email address.")
        if info.get("email_verified") is False:
            raise RuntimeError("Google email is not verified.")
        token = self._load_token() or {}
        token["email"] = email
        token["email_verified"] = True
        token["sub"] = info.get("sub", "")
        self._save_token(token)
        return {"email": email, "email_verified": True, "sub": info.get("sub", "")}

    def storage_quota(self):
        """Return actual Drive storage quota for this account."""
        response = requests.get(
            "https://www.googleapis.com/drive/v3/about",
            headers=self._headers(),
            params={"fields": "storageQuota"},
            timeout=30,
        )
        response.raise_for_status()
        quota = response.json().get("storageQuota", {})
        return {
            "limit": int(quota.get("limit") or 0),
            "usage": int(quota.get("usage") or 0),
        }

    def _find_or_create_folder(self, name, parent_id=None):
        conditions = [
            f"name='{name}'",
            "mimeType='application/vnd.google-apps.folder'",
            "trashed=false",
        ]
        if parent_id:
            conditions.append(f"'{parent_id}' in parents")
        response = requests.get(
            "https://www.googleapis.com/drive/v3/files",
            headers=self._headers(),
            params={"q": " and ".join(conditions), "fields": "files(id,name)"},
            timeout=30,
        )
        response.raise_for_status()
        files = response.json().get("files", [])
        if files:
            return files[0]["id"]
        payload = {"name": name, "mimeType": "application/vnd.google-apps.folder"}
        if parent_id:
            payload["parents"] = [parent_id]
        response = requests.post(
            "https://www.googleapis.com/drive/v3/files",
            headers={**self._headers(), "Content-Type": "application/json"},
            json=payload,
            timeout=30,
        )
        response.raise_for_status()
        return response.json()["id"]

    def _ensure_folder(self, name="NamasteBuddhaBackups"):
        return self._find_or_create_folder(name)

    def ensure_backup_structure(self):
        root_id = self._find_or_create_folder(ROOT_FOLDER_NAME)
        return {
            name: self._find_or_create_folder(name, parent_id=root_id)
            for name in BACKUP_SUBFOLDERS
        }

    def upload(self, path):
        if not os.path.exists(path):
            raise RuntimeError("Backup file not found.")
        folder_id = self.ensure_backup_structure()["DATABASE_BACKUPS"]
        metadata = {"name": os.path.basename(path), "parents": [folder_id]}
        boundary = "namaste" + secrets.token_hex(12)
        with open(path, "rb") as handle:
            payload = handle.read()
        body = (
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
            f"{json.dumps(metadata)}\r\n--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n"
        ).encode("utf-8") + payload + f"\r\n--{boundary}--\r\n".encode("utf-8")
        response = requests.post(
            "https://www.googleapis.com/upload/drive/v3/files",
            headers={**self._headers(), "Content-Type": f"multipart/related; boundary={boundary}"},
            params={"uploadType": "multipart", "fields": "id,name,size"},
            data=body,
            timeout=120,
        )
        response.raise_for_status()
        return response.json()

    def list_backups(self):
        response = requests.get(
            "https://www.googleapis.com/drive/v3/files",
            headers=self._headers(),
            params={"q": "name contains 'namaste_buddha_' and trashed=false",
                    "fields": "files(id,name,size,modifiedTime)", "orderBy": "modifiedTime desc"},
            timeout=30,
        )
        response.raise_for_status()
        return response.json().get("files", [])

    def download(self, file_id, destination):
        self.download_raw(file_id, destination)
        if destination.lower().endswith(".db"):
            ok, message = validate_database(destination)
            if not ok:
                raise RuntimeError(f"Downloaded backup is invalid: {message}")
        return destination

    def download_raw(self, file_id, destination):
        response = requests.get(
            f"https://www.googleapis.com/drive/v3/files/{file_id}",
            headers=self._headers(),
            params={"alt": "media"},
            timeout=120,
        )
        response.raise_for_status()
        with open(destination, "wb") as handle:
            handle.write(response.content)
        return destination

    def delete_file(self, file_id):
        response = requests.delete(
            f"https://www.googleapis.com/drive/v3/files/{file_id}",
            headers=self._headers(),
            timeout=30,
        )
        response.raise_for_status()
        return True

    def upload_verified(self, path, delete_remote=False):
        """Upload, download, compare SHA-256, and optionally clean up."""
        expected = _sha256_file(path)
        uploaded = self.upload(path)
        file_id = uploaded.get("id")
        if not file_id:
            raise RuntimeError("Google did not return an uploaded file ID.")
        roundtrip = os.path.join(APP_DIR, "cloud_roundtrip.tmp")
        try:
            self.download_raw(file_id, roundtrip)
            actual = _sha256_file(roundtrip)
            if actual != expected:
                raise RuntimeError("Uploaded file hash mismatch.")
        finally:
            try:
                os.remove(roundtrip)
            except OSError:
                pass
        result = {**uploaded, "sha256": expected, "verified": True}
        if delete_remote:
            self.delete_file(file_id)
            result["deleted_after_verification"] = True
        return result
