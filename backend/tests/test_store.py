"""The chat log store, on SQLite always and on Postgres when TEST_DATABASE_URL is set (CI)."""
import os
import uuid

import pytest

from store import Store, visitor_hash

URLS = ["sqlite"] + ([os.environ["TEST_DATABASE_URL"]] if os.environ.get("TEST_DATABASE_URL") else [])


@pytest.fixture(params=URLS)
def store(request, tmp_path):
    if request.param == "sqlite":
        return Store("sqlite:///" + str(tmp_path / "t.db"))
    s = Store(request.param)
    s._run("DELETE FROM chats")
    s._run("DELETE FROM feedback")
    return s


def chat(store, **kw):
    row = {"id": uuid.uuid4().hex, "visitor": visitor_hash("1.2.3.4"), "manual_id": "2645",
           "question": "How do I check the battery?", "answer": "Check the indicator [p. 68]",
           "outcome": "answer", "sources": [{"heading": "Battery", "pages": [68], "score": 0.03}],
           "n_sources": 1, "total_ms": 1200} | kw
    store.log_chat(row)
    store.flush()
    return row["id"]


def test_chat_round_trip(store):
    cid = chat(store)
    got = store.get_chat(cid)
    assert got["question"] == "How do I check the battery?"
    assert got["sources"] == [{"heading": "Battery", "pages": [68], "score": 0.03}]
    assert got["ts"].endswith("Z")


def test_feedback_before_and_after_the_chat_is_written(store):
    early = uuid.uuid4().hex
    store.add_feedback(early, "2645", "q", "a", "down", "wrong page")
    chat(store, id=early)
    assert store.get_chat(early)["rating"] == "down"
    late = chat(store)
    store.add_feedback(late, "2645", "q", "a", "up", None)
    assert store.get_chat(late)["rating"] == "up"
    assert store.get_chat(late)["feedback"][0]["rating"] == "up"


def test_filters_and_search(store):
    chat(store, manual_id="2638", question="How do I engage 4WD?", outcome="not_found")
    b = chat(store, manual_id="2645", question="Battery charging?", outcome="fallback")
    store.add_feedback(b, "2645", "q", "a", "down", None)
    assert store.list_chats(manual_id="2638")["total"] == 1
    assert store.list_chats(outcome="fallback")["items"][0]["id"] == b
    assert store.list_chats(rating="down")["total"] == 1
    assert store.list_chats(search="4WD")["total"] == 1            # case-insensitive
    assert store.list_chats(search="100%")["total"] == 0            # LIKE wildcards are harmless
    page = store.list_chats(limit=1)
    assert page["total"] == 2 and len(page["items"]) == 1


def test_stats(store):
    for ms in (1000, 2000, 3000):
        chat(store, total_ms=ms)
    d = chat(store, outcome="not_found", visitor=visitor_hash("5.6.7.8"))
    store.add_feedback(d, "2645", "q", "a", "down", None)
    s = store.stats(days=7)
    assert s["chats"] == 4 and s["visitors"] == 2
    assert s["thumbs_down"] == 1 and s["helpful_rate"] == 0.0
    assert s["latency_ms"]["median"] == 2000
    assert s["outcomes"]["not_found"] == 1
    assert s["per_manual"][0] == {"manual_id": "2645", "chats": 4, "up": 0, "down": 1}
    assert len(s["per_day"]) == 7 and s["per_day"][-1]["chats"] == 4


def test_old_rows_are_purged(store):
    old = chat(store, ts="2020-01-01T00:00:00.000000Z")
    new = chat(store)
    assert store.purge(days=90) >= 1
    assert store.get_chat(old) is None and store.get_chat(new) is not None
