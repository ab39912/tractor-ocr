"""Where chats and feedback are kept.

    DATABASE_URL=postgresql://user:pass@host/db?sslmode=require   -> Postgres (Neon in production)
    no DATABASE_URL                                               -> SQLite file data/tractchat.db

Chats are written by a background thread, so logging never slows an answer down, and a
database outage never breaks the chat: the row is dropped and the error printed.

Privacy: visitors are stored only as a salted hash of their IP address, and rows older than
LOG_RETENTION_DAYS (default 90) are deleted.
"""
from __future__ import annotations

import hashlib
import json
import os
import queue
import secrets
import sqlite3
import statistics
import threading
import time
from datetime import datetime, timedelta, timezone

import config

RETENTION_DAYS = int(os.environ.get("LOG_RETENTION_DAYS", "90"))
_SALT = os.environ.get("LOG_SALT") or secrets.token_hex(16)   # random: hashes can't be reversed by lookup

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY,
    ts TEXT NOT NULL,
    visitor TEXT,
    manual_id TEXT,
    question TEXT NOT NULL,
    answer TEXT,
    outcome TEXT NOT NULL,
    sources TEXT,
    n_sources INTEGER,
    first_token_ms INTEGER,
    total_ms INTEGER,
    error TEXT,
    rating TEXT
);
CREATE INDEX IF NOT EXISTS chats_ts ON chats (ts);
CREATE TABLE IF NOT EXISTS feedback (
    id {serial} PRIMARY KEY,
    ts TEXT NOT NULL,
    chat_id TEXT,
    manual_id TEXT,
    question TEXT,
    answer TEXT,
    rating TEXT NOT NULL,
    comment TEXT
);
CREATE INDEX IF NOT EXISTS feedback_chat ON feedback (chat_id);
"""

CHAT_COLUMNS = ("id", "ts", "visitor", "manual_id", "question", "answer", "outcome", "sources",
                "n_sources", "first_token_ms", "total_ms", "error", "rating")

# outcomes a chat can end with (shown as filters on the admin page)
OUTCOMES = ("answer", "excerpt", "fallback", "not_found", "clarify", "missing_manual", "stopped", "error")


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def visitor_hash(ip: str) -> str:
    return hashlib.sha256(f"{_SALT}|{ip}".encode()).hexdigest()[:12]


class Store:
    def __init__(self, url: str | None = None):
        url = url if url is not None else os.environ.get("DATABASE_URL", "")
        self.kind = "postgres" if url.startswith(("postgres://", "postgresql://")) else "sqlite"
        self._url = url
        self._lock = threading.Lock()
        self._conn = None
        if self.kind == "sqlite":
            self._path = url[len("sqlite:///"):] if url.startswith("sqlite:///") else str(config.DATA_DIR / "tractchat.db")
        self._q: queue.Queue = queue.Queue(maxsize=1000)
        self._writes = 0
        self._ready = False
        try:                              # a database that is down must not stop the server starting
            self._ensure()
        except Exception as e:
            print(f"[store] {self.kind} not reachable yet ({e}); will retry on first use", flush=True)
        threading.Thread(target=self._writer, name="chat-log-writer", daemon=True).start()

    # ---------------------------------------------------------------- connection
    def _connect(self):
        if self.kind == "postgres":
            import psycopg                                   # only needed in production
            return psycopg.connect(self._url, autocommit=True, connect_timeout=10)
        os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
        conn = sqlite3.connect(self._path, check_same_thread=False, isolation_level=None, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.kind == "postgres" else sql

    def _run(self, sql: str, params: tuple = (), fetch: bool = False):
        """Run one statement; reconnect once if the connection went away (Neon idles them out)."""
        with self._lock:
            for attempt in (1, 2):
                try:
                    if self._conn is None:
                        self._conn = self._connect()
                    cur = self._conn.execute(self._sql(sql), params)
                    if not fetch:
                        return cur.rowcount
                    cols = [d[0] for d in cur.description]
                    return [dict(zip(cols, r)) for r in cur.fetchall()]
                except Exception:
                    try:
                        if self._conn is not None:
                            self._conn.close()
                    except Exception:
                        pass
                    self._conn = None
                    if attempt == 2:
                        raise

    def _ensure(self):
        """Create the tables (once) and drop expired rows."""
        if self._ready:
            return
        serial = "BIGSERIAL" if self.kind == "postgres" else "INTEGER"
        for stmt in SCHEMA.format(serial=serial).split(";"):
            if stmt.strip():
                self._run(stmt)
        self._ready = True
        self.purge()

    # ---------------------------------------------------------------- writing
    def log_chat(self, row: dict) -> None:
        """Queue a chat for writing; never raises."""
        try:
            self._q.put_nowait(row)
        except queue.Full:
            print("[store] log queue full, dropping a chat row", flush=True)

    def _writer(self):
        while True:
            row = self._q.get()
            try:
                self._insert_chat(row)
            except Exception as e:
                print(f"[store] could not save chat: {e}", flush=True)
            finally:
                self._q.task_done()

    def flush(self, timeout: float = 5.0) -> None:
        """Wait until queued chats are written (tests, shutdown)."""
        end = time.time() + timeout
        while self._q.unfinished_tasks and time.time() < end:
            time.sleep(0.01)

    def _insert_chat(self, row: dict):
        self._ensure()
        r = {c: row.get(c) for c in CHAT_COLUMNS}
        r["ts"] = r["ts"] or now_iso()
        if isinstance(r["sources"], (list, dict)):
            r["sources"] = json.dumps(r["sources"], ensure_ascii=False)
        # feedback can arrive before the background write: pick it up here
        prior = self._run("SELECT rating FROM feedback WHERE chat_id = ? ORDER BY id DESC LIMIT 1",
                          (r["id"],), fetch=True)
        if prior:
            r["rating"] = prior[0]["rating"]
        cols = ", ".join(CHAT_COLUMNS)
        marks = ", ".join("?" for _ in CHAT_COLUMNS)
        self._run(f"INSERT INTO chats ({cols}) VALUES ({marks})", tuple(r[c] for c in CHAT_COLUMNS))
        self._writes += 1
        if self._writes % 500 == 0:
            self.purge()

    def add_feedback(self, chat_id: str | None, manual_id: str | None, question: str, answer: str,
                     rating: str, comment: str | None) -> None:
        self._ensure()
        self._run("INSERT INTO feedback (ts, chat_id, manual_id, question, answer, rating, comment) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?)", (now_iso(), chat_id, manual_id, question, answer, rating, comment))
        if chat_id:
            self._run("UPDATE chats SET rating = ? WHERE id = ?", (rating, chat_id))

    def purge(self, days: int | None = None) -> int:
        days = RETENTION_DAYS if days is None else days
        if days <= 0 or not self._ready:
            return 0
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
        n = self._run("DELETE FROM chats WHERE ts < ?", (cutoff,)) or 0
        self._run("DELETE FROM feedback WHERE ts < ?", (cutoff,))
        return n

    # ---------------------------------------------------------------- reading (admin)
    def stats(self, days: int = 30) -> dict:
        self._ensure()
        since = (datetime.now(timezone.utc) - timedelta(days=days - 1)).strftime("%Y-%m-%d")
        rows = self._run("SELECT substr(ts, 1, 10) AS day, manual_id, outcome, rating, visitor, total_ms "
                         "FROM chats WHERE ts >= ?", (since,), fetch=True)
        fb = self._run("SELECT rating, COUNT(*) AS n FROM feedback WHERE ts >= ? GROUP BY rating",
                       (since,), fetch=True)
        ratings = {r["rating"]: int(r["n"]) for r in fb}
        per_day = {}
        d = datetime.strptime(since, "%Y-%m-%d")
        for i in range(days):
            per_day[(d + timedelta(days=i)).strftime("%Y-%m-%d")] = {"chats": 0, "down": 0}
        per_manual, outcomes, times = {}, {o: 0 for o in OUTCOMES}, []
        for r in rows:
            day = per_day.setdefault(r["day"], {"chats": 0, "down": 0})
            day["chats"] += 1
            day["down"] += r["rating"] == "down"
            m = per_manual.setdefault(r["manual_id"] or "(none)", {"chats": 0, "up": 0, "down": 0})
            m["chats"] += 1
            if r["rating"] in ("up", "down"):
                m[r["rating"]] += 1
            outcomes[r["outcome"]] = outcomes.get(r["outcome"], 0) + 1
            if r["total_ms"] is not None and r["outcome"] in ("answer", "excerpt", "fallback"):
                times.append(int(r["total_ms"]))
        rated = ratings.get("up", 0) + ratings.get("down", 0)
        times.sort()
        return {
            "days": days, "storage": self.kind, "retention_days": RETENTION_DAYS,
            "chats": len(rows), "visitors": len({r["visitor"] for r in rows if r["visitor"]}),
            "thumbs_up": ratings.get("up", 0), "thumbs_down": ratings.get("down", 0),
            "helpful_rate": (ratings.get("up", 0) / rated) if rated else None,
            "outcomes": outcomes,
            "latency_ms": {"median": int(statistics.median(times)) if times else None,
                           "p95": times[min(len(times) - 1, int(len(times) * 0.95))] if times else None},
            "per_day": [{"day": k, **v} for k, v in sorted(per_day.items())],
            "per_manual": sorted(({"manual_id": k, **v} for k, v in per_manual.items()),
                                 key=lambda x: -x["chats"]),
        }

    def list_chats(self, limit: int = 50, offset: int = 0, rating: str | None = None,
                   outcome: str | None = None, manual_id: str | None = None, search: str | None = None) -> dict:
        self._ensure()
        where, params = [], []
        if rating in ("up", "down"):
            where.append("rating = ?"); params.append(rating)
        if outcome:
            where.append("outcome = ?"); params.append(outcome)
        if manual_id:
            where.append("manual_id = ?"); params.append(manual_id)
        if search:
            where.append("(LOWER(question) LIKE ? OR LOWER(answer) LIKE ?)")
            like = f"%{search.lower()}%"
            params += [like, like]
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        total = self._run(f"SELECT COUNT(*) AS n FROM chats{clause}", tuple(params), fetch=True)[0]["n"]
        rows = self._run("SELECT id, ts, manual_id, question, outcome, rating, total_ms, n_sources "
                         f"FROM chats{clause} ORDER BY ts DESC LIMIT ? OFFSET ?",
                         tuple(params) + (limit, offset), fetch=True)
        return {"total": int(total), "items": rows}

    def get_chat(self, chat_id: str) -> dict | None:
        self._ensure()
        rows = self._run("SELECT * FROM chats WHERE id = ?", (chat_id,), fetch=True)
        if not rows:
            return None
        chat = rows[0]
        chat["sources"] = json.loads(chat["sources"]) if chat.get("sources") else []
        chat["feedback"] = self._run("SELECT ts, rating, comment FROM feedback WHERE chat_id = ? ORDER BY id",
                                     (chat_id,), fetch=True)
        return chat
