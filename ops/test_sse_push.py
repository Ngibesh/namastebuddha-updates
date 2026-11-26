#!/usr/bin/env python3
"""Verify the authenticated SSE generator without creating production users."""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import server


class _FakeRequest:
    def __init__(self, max_polls: int = 6):
        self.polls = 0
        self.max_polls = max_polls

    async def is_disconnected(self):
        self.polls += 1
        return self.polls > self.max_polls


class SSEPushTests(unittest.TestCase):
    def test_stream_emits_ready_then_sync(self):
        original_signature = server._stream_signature
        calls = {"n": 0}

        def changing_signature():
            calls["n"] += 1
            return "0:0:0" if calls["n"] <= 2 else "1:1:1"

        server._stream_signature = changing_signature

        async def collect():
            response = await server.api_stream(
                _FakeRequest(),
                {"id": 1, "username": "sse-qa", "role": "admin", "permissions": {}},
            )
            self.assertEqual(response.media_type, "text/event-stream")
            self.assertEqual(response.headers["cache-control"], "no-cache, no-transform")
            events = []
            async for chunk in response.body_iterator:
                text = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
                for line in text.splitlines():
                    if line.startswith("event:"):
                        events.append(line.split(":", 1)[1].strip())
                if len(events) >= 2:
                    break
            return events

        try:
            events = asyncio.run(collect())
        finally:
            server._stream_signature = original_signature
        self.assertEqual(events[:2], ["ready", "sync"])

    def test_endpoint_requires_authentication(self):
        source = (ROOT / "server.py").read_text(encoding="utf-8")
        self.assertIn('@app.get("/api/stream")', source)
        self.assertIn('async def api_stream(request: Request, user=Depends(_current_user)):', source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
