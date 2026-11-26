"""Credential-free UDP discovery for Namaste Buddha apps on the same LAN."""

from __future__ import annotations

import json
import socketserver
import threading
from collections.abc import Callable
from urllib.parse import urlsplit

MAGIC = b"NAMASTE_BUDDHA_DISCOVER_V1"
SERVICE = "namaste-buddha"
DEFAULT_PORT = 8788
FILE_SHARE_HOSTS = (
    "1drv.ms", "1drv.com", "onedrive.live.com", "onedrive.com",
    "sharepoint.com", "storage.live.com",
)


def valid_http_url(value: object) -> str:
    raw = str(value or "").strip().rstrip("/")
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return ""
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ""
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return ""
    hostname = parsed.hostname.lower().rstrip(".")
    if any(hostname == base or hostname.endswith("." + base) for base in FILE_SHARE_HOSTS):
        return ""
    return raw


def discovery_payload(url_provider: Callable[[], list[str]]) -> dict[str, object]:
    urls: list[str] = []
    for candidate in url_provider():
        url = valid_http_url(candidate)
        if url and url not in urls:
            urls.append(url)
    return {"service": SERVICE, "version": 1, "urls": urls}


class _DiscoveryHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        data, sock = self.request
        if data.strip() != MAGIC:
            return
        payload = self.server.payload_factory()  # type: ignore[attr-defined]
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        sock.sendto(body, self.client_address)


class _DiscoveryServer(socketserver.ThreadingUDPServer):
    allow_reuse_address = True
    daemon_threads = True


class DiscoveryResponder:
    def __init__(
        self,
        url_provider: Callable[[], list[str]],
        host: str = "0.0.0.0",
        port: int = DEFAULT_PORT,
    ) -> None:
        self.url_provider = url_provider
        self.host = host
        self.port = port
        self._server: _DiscoveryServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def address(self) -> tuple[str, int] | None:
        if not self._server:
            return None
        return self._server.server_address

    def start(self) -> None:
        if self._server:
            return
        server = _DiscoveryServer((self.host, self.port), _DiscoveryHandler)
        server.payload_factory = lambda: discovery_payload(self.url_provider)  # type: ignore[attr-defined]
        thread = threading.Thread(target=server.serve_forever, name="nb-lan-discovery", daemon=True)
        self._server = server
        self._thread = thread
        thread.start()

    def stop(self) -> None:
        server, thread = self._server, self._thread
        self._server = None
        self._thread = None
        if server:
            server.shutdown()
            server.server_close()
        if thread and thread is not threading.current_thread():
            thread.join(timeout=2)
