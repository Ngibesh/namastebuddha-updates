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

from database import DB_PATH, backup_database, restore_database, validate_database

APP_DIR = os.path.dirname(DB_PATH)
CONFIG_PATH = os.path.join(APP_DIR, "cloud_config.json")
TOKEN_DIR = os.path.join(APP_DIR, "cloud_tokens")
DEFAULT_CLIENT_PATH = os.path.join(APP_DIR, "google_client_secret.json")
SCOPES = "https://www.googleapis.com/auth/drive.file"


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
        return os.path.exists(self.token_path)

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

    def _ensure_folder(self, name="NamasteBuddhaBackups"):
        response = requests.get(
            "https://www.googleapis.com/drive/v3/files",
            headers=self._headers(),
            params={"q": f"name='{name}' and mimeType='application/vnd.google-apps.folder' and trashed=false",
                    "fields": "files(id,name)"},
            timeout=30,
        )
        response.raise_for_status()
        files = response.json().get("files", [])
        if files:
            return files[0]["id"]
        response = requests.post(
            "https://www.googleapis.com/drive/v3/files",
            headers={**self._headers(), "Content-Type": "application/json"},
            json={"name": name, "mimeType": "application/vnd.google-apps.folder"},
            timeout=30,
        )
        response.raise_for_status()
        return response.json()["id"]

    def upload(self, path):
        if not os.path.exists(path):
            raise RuntimeError("Backup file not found.")
        folder_id = self._ensure_folder()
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
        response = requests.get(
            f"https://www.googleapis.com/drive/v3/files/{file_id}",
            headers=self._headers(),
            params={"alt": "media"},
            timeout=120,
        )
        response.raise_for_status()
        with open(destination, "wb") as handle:
            handle.write(response.content)
        ok, message = validate_database(destination)
        if not ok:
            raise RuntimeError(f"Downloaded backup is invalid: {message}")
        return destination
