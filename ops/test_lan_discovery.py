from __future__ import annotations

import json
import socket
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lan_discovery import MAGIC, DiscoveryResponder, discovery_payload, valid_http_url


class LanDiscoveryTests(unittest.TestCase):
    def test_payload_filters_invalid_and_duplicate_urls(self):
        payload = discovery_payload(lambda: [
            "http://192.168.1.20:8789/",
            "http://192.168.1.20:8789",
            "https://user:pass@example.com",
            "https://example.com/path?token=secret",
            "file:///tmp/erp",
        ])
        self.assertEqual(payload, {
            "service": "namaste-buddha",
            "version": 1,
            "urls": ["http://192.168.1.20:8789"],
        })
        self.assertNotIn("secret", json.dumps(payload))

    def test_url_validation_rejects_credentials_and_file_shares(self):
        self.assertEqual(valid_http_url("https://erp.example.com"), "https://erp.example.com")
        self.assertEqual(valid_http_url("https://onedrive.live.com/file"), "")
        self.assertEqual(valid_http_url("https://u:p@erp.example.com"), "")
        self.assertEqual(valid_http_url("http://127.0.0.1:8789/#x"), "")

    def test_udp_round_trip_and_unknown_request(self):
        responder = DiscoveryResponder(lambda: ["http://127.0.0.1:8789"], host="127.0.0.1", port=0)
        responder.start()
        try:
            address = responder.address
            self.assertIsNotNone(address)
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
                client.settimeout(1)
                client.sendto(MAGIC, address)
                data, _ = client.recvfrom(4096)
                self.assertEqual(json.loads(data)["urls"], ["http://127.0.0.1:8789"])
                client.sendto(b"wrong", address)
                client.settimeout(0.2)
                with self.assertRaises(socket.timeout):
                    client.recvfrom(4096)
        finally:
            responder.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
