"""Shared test setup. Tests run with no LLM key, so they cost nothing and need no network:
answers come from the extractive (no-LLM) path unless a test fakes the LLM."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
import tempfile  # noqa: E402

for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "RENDER", "ADMIN_USER", "ADMIN_PASSWORD"):
    os.environ.pop(key, None)
# the API's logs go to a throwaway SQLite file, never to a real database
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(prefix="tractchat-test-"), "test.db")

import config  # noqa: E402

if not config.CHUNKS_FILE.exists():
    pytest.exit("backend/data is missing: run scripts/fetch_data.py (or ingest.py) and retrieval.py first",
                returncode=2)


@pytest.fixture(scope="session")
def bot():
    from bot import SupportBot
    return SupportBot()


@pytest.fixture(scope="session")
def app_module():
    import api
    return api


class Response:
    def __init__(self, status, headers, body):
        self.status_code, self.headers, self.content = status, headers, body

    def json(self):
        return json.loads(self.content)

    def ndjson(self):
        return [json.loads(l) for l in self.content.decode().splitlines() if l.strip()]


def call(app, method: str, path: str, body=None, headers: dict | None = None) -> Response:
    """Send one request straight to the ASGI app (no server, no extra test client needed)."""
    raw = json.dumps(body).encode() if body is not None else b""
    path, _, query = path.partition("?")
    hdrs = [(b"content-type", b"application/json")] + [(k.lower().encode(), v.encode())
                                                       for k, v in (headers or {}).items()]
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
             "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": query.encode(),
             "headers": hdrs, "client": ("127.0.0.1", 5000), "server": ("test", 80), "root_path": ""}
    sent, out = False, {"status": None, "headers": {}, "body": b""}

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": raw, "more_body": False}
        await asyncio.sleep(3600)

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = msg["status"]
            out["headers"] = {k.decode(): v.decode() for k, v in msg.get("headers", [])}
        elif msg["type"] == "http.response.body":
            out["body"] += msg.get("body", b"")

    asyncio.run(app(scope, receive, send))
    return Response(out["status"], out["headers"], out["body"])


@pytest.fixture
def client(app_module):
    class C:
        def get(self, path, **kw):
            return call(app_module.app, "GET", path, **kw)

        def post(self, path, body=None, **kw):
            return call(app_module.app, "POST", path, body, **kw)

        def admin(self):
            """Headers for an admin request (local default login admin / admin)."""
            tok = self.post("/api/admin/login", {"username": "admin", "password": "admin"}).json()["token"]
            return {"Authorization": f"Bearer {tok}"}
    return C()
