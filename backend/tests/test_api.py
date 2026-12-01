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


def test_stream_gives_a_chat_id_and_the_chat_is_logged(client, app_module):
    events = client.post("/api/chat/stream", {"question": "How do I engage 4WD?", "manual_id": "2638"},
                         headers={"X-Client-IP": "9.9.9.9"}).ndjson()
    chat_id = events[0]["chat_id"]
    assert len(chat_id) == 32
    app_module.store.flush()
    chat = app_module.store.get_chat(chat_id)
    assert chat["question"] == "How do I engage 4WD?" and chat["manual_id"] == "2638"
    assert chat["outcome"] == "excerpt" and chat["answer"] and chat["sources"]
    assert chat["visitor"] != "9.9.9.9" and len(chat["visitor"]) == 12      # IP is hashed


def test_feedback_attaches_to_its_chat(client, app_module):
    body = client.post("/api/chat", {"question": "How do I check the battery?", "manual_id": "2645"}).json()
    app_module.store.flush()
    fb = {"chat_id": body["chat_id"], "question": "q", "answer": "a", "manual_id": "2645", "rating": "down"}
    assert client.post("/api/feedback", fb).json() == {"ok": True}
    assert app_module.store.get_chat(body["chat_id"])["rating"] == "down"
    assert client.post("/api/feedback", fb | {"rating": "meh"}).status_code == 422
    assert client.post("/api/feedback", fb | {"chat_id": "'; drop table chats;--"}).status_code == 422


def test_clarify_is_logged_as_clarify(client, app_module):
    body = client.post("/api/chat", {"question": "how do I change the oil?"}).json()
    app_module.store.flush()
    assert app_module.store.get_chat(body["chat_id"])["outcome"] == "clarify"


# ---- admin -------------------------------------------------------------------------------
def test_admin_needs_a_token(client):
    assert client.get("/api/admin/stats").status_code == 401
    assert client.get("/api/admin/stats", headers={"Authorization": "Bearer nonsense"}).status_code == 401


def test_admin_login_rejects_wrong_password(client):
    r = client.post("/api/admin/login", {"username": "admin", "password": "nope"})
    assert r.status_code == 401


def test_admin_login_is_rate_limited(client):
    for _ in range(10):
        client.post("/api/admin/login", {"username": "admin", "password": "nope"})
    assert client.post("/api/admin/login", {"username": "admin", "password": "admin"}).status_code == 429


def test_admin_stats_and_chat_list(client, app_module):
    client.post("/api/chat", {"question": "How do I check the battery?", "manual_id": "2645"})
    app_module.store.flush()
    h = client.admin()
    stats = client.get("/api/admin/stats?days=7", headers=h).json()
    assert stats["chats"] >= 1 and len(stats["per_day"]) == 7 and stats["storage"] == "sqlite"
    items = client.get("/api/admin/chats?manual_id=2645&q=battery", headers=h).json()
    assert items["total"] >= 1 and items["items"][0]["manual_id"] == "2645"
    one = client.get(f"/api/admin/chats/{items['items'][0]['id']}", headers=h).json()
    assert one["answer"] and isinstance(one["sources"], list)
    assert client.get("/api/admin/chats/" + "0" * 32, headers=h).status_code == 404


def test_admin_is_off_on_render_without_credentials(client, monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    assert client.post("/api/admin/login", {"username": "admin", "password": "admin"}).status_code == 503
    monkeypatch.setenv("ADMIN_USER", "owner")
    monkeypatch.setenv("ADMIN_PASSWORD", "long-secret")
    assert client.post("/api/admin/login", {"username": "admin", "password": "admin"}).status_code == 401
    assert client.post("/api/admin/login", {"username": "owner", "password": "long-secret"}).status_code == 200
