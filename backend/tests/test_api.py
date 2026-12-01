"""HTTP endpoints, called in-process."""
import json

import pytest

pytest.importorskip("fastapi")


@pytest.fixture(autouse=True)
def _reset_rate_limit(app_module):
    app_module._hits.clear()
    yield
    app_module._hits.clear()


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and len(body["manuals"]) >= 15


def test_models_lists_labels(client):
    models = client.get("/api/models").json()["models"]
    assert {"manual_id", "label", "category"} <= set(models[0])


def test_chat_returns_answer_and_sources_without_full_text(client):
    r = client.post("/api/chat", {"question": "How do I check the battery?", "manual_id": "2645"})
    assert r.status_code == 200
    body = r.json()
    assert body["answer"] and body["sources"]
    assert all("text" not in s for s in body["sources"])


def test_chat_rejects_empty_question(client):
    assert client.post("/api/chat", {"question": ""}).status_code == 422


def test_unknown_manual_id_is_ignored_not_trusted(client):
    body = client.post("/api/chat", {"question": "how do I change the oil?", "manual_id": "../etc"}).json()
    assert body["mode"] == "clarify"


def test_stream_sends_meta_then_text_then_done(client):
    r = client.post("/api/chat/stream", {"question": "How do I engage 4WD?", "manual_id": "2638"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-ndjson")
    events = r.ndjson()
    assert events[0]["type"] == "meta" and events[-1]["type"] == "done"
    assert any(e["type"] == "delta" and e["text"] for e in events)


def test_rate_limit_per_visitor(client, app_module, monkeypatch):
    monkeypatch.setattr(app_module, "RATE_LIMIT", 2)
    q = {"question": "how do I change the oil?"}
    me, other = {"X-Client-IP": "1.1.1.1"}, {"X-Client-IP": "2.2.2.2"}
    assert client.post("/api/chat", q, headers=me).status_code == 200
    assert client.post("/api/chat", q, headers=me).status_code == 200
    r = client.post("/api/chat", q, headers=me)
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    assert client.post("/api/chat", q, headers=other).status_code == 200


def test_page_image(client):
    r = client.get("/api/page/2645/35.png")
    assert r.status_code == 200 and r.headers["content-type"] in ("image/jpeg", "image/png")
    assert client.get("/api/page/2645/99999.png").status_code == 404
    assert client.get("/api/page/BAD_ID/1.png").status_code == 404


def test_feedback_is_appended(client, app_module, monkeypatch, tmp_path):
    monkeypatch.setattr(app_module.config, "DATA_DIR", tmp_path)
    fb = {"question": "q", "answer": "a", "manual_id": "2645", "rating": "up"}
    assert client.post("/api/feedback", fb).json() == {"ok": True}
    row = json.loads((tmp_path / "feedback.jsonl").read_text().strip())
    assert row["rating"] == "up" and "ts" in row
    assert client.post("/api/feedback", fb | {"rating": "meh"}).status_code == 422
