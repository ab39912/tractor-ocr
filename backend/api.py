"""FastAPI backend for the tractor support assistant.

    uvicorn api:app --reload --port 8000        (docs at http://localhost:8000/docs)

Endpoints
  GET  /api/health                      status, LLM provider, loaded manuals
  GET  /api/models                      manuals available for the model picker
  POST /api/chat                        full answer as JSON
  POST /api/chat/stream                 answer streamed as NDJSON events (meta, delta..., done)
  GET  /api/page/{manual_id}/{page}.png manual page image for the viewer
  POST /api/feedback                    thumbs up/down, saved with the chat it rates

Admin (token from /api/admin/login, sent as "Authorization: Bearer <token>")
  POST /api/admin/login                 {username, password} -> {token, expires_at}
  GET  /api/admin/stats?days=30         totals, per day, per manual, outcomes, response times
  GET  /api/admin/chats                 logged chats, newest first (filters: rating, outcome, manual_id, q)
  GET  /api/admin/chats/{id}            one chat with its answer, sources and feedback
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

import config
import llm
from bot import LLM_DOWN_NOTE, SupportBot
from store import Store, visitor_hash

app = FastAPI(title="Tractor Support Assistant API", version="1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

bot = SupportBot()
store = Store()

# ---- per-visitor rate limit, so a public link can't use up the LLM quota -------------------
RATE_LIMIT = int(os.environ.get("RATE_LIMIT", "30"))            # questions ...
RATE_WINDOW = int(os.environ.get("RATE_WINDOW_SECONDS", "600"))  # ... per 10 minutes per visitor
_hits: dict[str, deque] = defaultdict(deque)
_hits_lock = threading.Lock()


def _client_ip(request: Request) -> str:
    # the Next.js server forwards the visitor's address; fall back to the direct peer
    for h in ("x-client-ip", "x-forwarded-for"):
        v = request.headers.get(h)
        if v:
            return v.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _rate_limited(request: Request, bucket: str = "chat", limit: int | None = None,
                  window: int | None = None, message: str | None = None) -> JSONResponse | None:
    limit = RATE_LIMIT if limit is None else limit
    window = RATE_WINDOW if window is None else window
    if limit <= 0:
        return None
    ip, now = _client_ip(request), time.time()
    with _hits_lock:
        q = _hits[f"{bucket}|{ip}"]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            wait = int(window - (now - q[0])) + 1
            return JSONResponse({"error": (message or "You've asked a lot of questions in a short time.") +
                                          f" Please try again in about {max(1, wait // 60)} min."},
                                status_code=429, headers={"Retry-After": str(wait)})
        q.append(now)
        if len(_hits) > 5000:                       # forget old visitors
            for k in [k for k, v in _hits.items() if not v or now - v[-1] > max(RATE_WINDOW, window)]:
                _hits.pop(k, None)
    return None


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    manual_id: str | None = None
    history: list[Turn] = []


class Feedback(BaseModel):
    chat_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    question: str = Field(max_length=2000)
    answer: str = Field(max_length=8000)
    manual_id: str | None = None
    rating: Literal["up", "down"]
    comment: str | None = Field(default=None, max_length=2000)


def _args(req: ChatRequest):
    manual_id = req.manual_id if req.manual_id in bot.retriever.manual_ids else None
    history = [t.model_dump() for t in req.history][-8:]
    return req.question.strip(), manual_id, history


@app.get("/api/health")
def health():
    return {"ok": True, "llm": llm.provider(), "manuals": bot.retriever.manual_ids,
            "vector_backend": bot.retriever.vectors.kind, "storage": store.kind}


@app.get("/api/models")
def models():
    loaded = set(bot.retriever.manual_ids)
    return {"llm": llm.provider(),
            "models": [{"manual_id": m["manual_id"], "label": m["label"], "category": m["category"]}
                       for m in config.MANUALS if m["manual_id"] in loaded]}


def _outcome(mode: str, answer: str) -> str:
    """How a chat ended, for the admin page."""
    if mode in ("clarify", "not_found", "missing_manual"):
        return mode
    if LLM_DOWN_NOTE.strip() in answer:
        return "fallback"                  # the LLM failed; manual lines were shown instead
    return "excerpt" if mode == "none" else "answer"


def _log(chat_id, request, question, manual_id, answer, mode, sources, t0, first_token=None, error=None,
         stopped=False):
    store.log_chat({
        "id": chat_id, "visitor": visitor_hash(_client_ip(request)), "manual_id": manual_id,
        "question": question, "answer": answer,
        "outcome": "error" if error else "stopped" if stopped else _outcome(mode, answer),
        "sources": [{"heading": s.get("heading"), "pages": s.get("pages"), "score": s.get("score")}
                    for s in sources or []],
        "n_sources": len(sources or []),
        "first_token_ms": int((first_token - t0) * 1000) if first_token else None,
        "total_ms": int((time.time() - t0) * 1000), "error": error,
    })


@app.post("/api/chat")
def chat(req: ChatRequest, request: Request):
    if (limited := _rate_limited(request)) is not None:
        return limited
    t0, chat_id = time.time(), uuid.uuid4().hex
    question, manual_id, history = _args(req)
    result = bot.answer(question, manual_id, history)
    result.pop("hits", None)
    for s in result.get("sources", []):
        s.pop("text", None)
    result["chat_id"] = chat_id
    _log(chat_id, request, question, result.get("manual_id"), result.get("answer", ""),
         result.get("mode", ""), result.get("sources"), t0)
    return result


@app.post("/api/chat/stream")
def chat_stream(req: ChatRequest, request: Request):
    if (limited := _rate_limited(request)) is not None:
        return limited
    args = _args(req)
    t0, chat_id = time.time(), uuid.uuid4().hex

    def events():
        meta, parts, first, error, finished = {}, [], None, None, False
        try:
            for ev in bot.answer_stream(*args):
                if ev["type"] == "meta":
                    meta = ev
                    ev = ev | {"chat_id": chat_id}
                elif ev["type"] == "delta":
                    parts.append(ev["text"])
                    first = first or time.time()
                elif ev["type"] == "done":
                    finished = True
                yield json.dumps(ev, ensure_ascii=False) + "\n"
        except Exception as e:           # log the failure, then let it surface as before
            error = f"{type(e).__name__}: {e}"[:500]
            raise
        finally:                         # runs on success, on error and when the visitor presses Stop
            _log(chat_id, request, args[0], meta.get("manual_id"), "".join(parts), meta.get("mode", ""),
                 meta.get("sources"), t0, first, error, stopped=not finished and not error)

    return StreamingResponse(events(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


HI_DPI = int(os.environ.get("HI_DPI", "300"))   # zoom images; ~250 keeps memory low on small servers
_pdf_paths: dict[str, Path] = {}
_render_lock = threading.Lock()


def _pdf_for(manual_id: str) -> Path | None:
    if not _pdf_paths:
        for pdf in sorted(config.MANUALS_DIR.glob("*.pdf")):
            m = config.manual_for_file(pdf.name)
            if m and m["manual_id"] not in _pdf_paths:
                _pdf_paths[m["manual_id"]] = pdf
    return _pdf_paths.get(manual_id)


_rotations: dict[str, dict[int, int]] | None = None


def _rotation(manual_id: str, page: int) -> int:
    """Pages printed sideways (found by ingest.py) are drawn upright for zooming too."""
    global _rotations
    if _rotations is None:
        _rotations = {}
        for f in config.PAGES_DIR.glob("*.json"):
            try:
                pages = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            _rotations[f.stem] = {p["page"]: p["rotation"] for p in pages if p.get("rotation")}
    return _rotations.get(manual_id, {}).get(page, 0)


def _image_file(folder: Path, page: int) -> Path | None:
    for ext in (".jpg", ".png"):                  # deployed data uses JPEG, local ingest writes PNG
        f = folder / f"{page}{ext}"
        if f.is_file():
            return f
    return None


def _send(path: Path) -> FileResponse:
    media = "image/jpeg" if path.suffix == ".jpg" else "image/png"
    return FileResponse(path, media_type=media, headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/page/{manual_id}/{page}.png")
def page_image(manual_id: str, page: int, hi: bool = False):
    """Page image for the viewer. ?hi=1 returns a sharper version for zooming, drawn from the
    PDF the first time it is asked for and kept in data/page_images_hi/."""
    if not re.fullmatch(r"[a-z0-9\-]+", manual_id) or page < 1:
        raise HTTPException(404)
    if hi:
        hi_dir = config.DATA_DIR / "page_images_hi" / manual_id
        found = _image_file(hi_dir, page)
        if found is None:
            pdf = _pdf_for(manual_id)
            if pdf is not None:
                import pypdfium2 as pdfium
                with _render_lock:
                    doc = pdfium.PdfDocument(str(pdf))
                    try:
                        if page <= len(doc):
                            hi_dir.mkdir(parents=True, exist_ok=True)
                            found = hi_dir / f"{page}.jpg"
                            img = doc[page - 1].render(scale=HI_DPI / 72).to_pil().convert("RGB")
                            if (rot := _rotation(manual_id, page)):
                                img = img.rotate(-rot, expand=True)
                            img.save(found, "JPEG", quality=85, optimize=True)
                            del img
                    finally:
                        doc.close()
        if found is not None:
            return _send(found)
    found = _image_file(config.IMAGES_DIR / manual_id, page)
    if found is None:
        raise HTTPException(404)
    return _send(found)


@app.post("/api/feedback")
def feedback(fb: Feedback):
    try:
        store.add_feedback(fb.chat_id, fb.manual_id, fb.question, fb.answer, fb.rating, fb.comment)
    except Exception as e:               # database down: keep the rating in a local file instead
        print(f"[store] feedback not saved to database: {e}", flush=True)
        row = fb.model_dump() | {"ts": datetime.now(timezone.utc).isoformat()}
        with open(config.DATA_DIR / "feedback.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"ok": True}


# ---- admin -------------------------------------------------------------------------------
# Credentials come from ADMIN_USER / ADMIN_PASSWORD. Locally they default to admin / admin.
# On Render (which sets RENDER=true) there is no default: without them the admin API is off.
def _admin_credentials() -> tuple[str, str] | None:
    user, pw = os.environ.get("ADMIN_USER"), os.environ.get("ADMIN_PASSWORD")
    if user and pw:
        return user, pw
    if os.environ.get("RENDER"):
        return None
    return "admin", "admin"


_TOKEN_KEY = (os.environ.get("ADMIN_SECRET") or secrets.token_hex(32)).encode()
TOKEN_HOURS = 12


def _sign(payload: str) -> str:
    return base64.urlsafe_b64encode(hmac.new(_TOKEN_KEY, payload.encode(), hashlib.sha256).digest()).decode().rstrip("=")


def _make_token(user: str) -> tuple[str, int]:
    exp = int(time.time()) + TOKEN_HOURS * 3600
    payload = f"{user}|{exp}"
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=") + "." + _sign(payload), exp


def require_admin(request: Request) -> str:
    if _admin_credentials() is None:
        raise HTTPException(503, "Admin is turned off: set ADMIN_USER and ADMIN_PASSWORD on the server.")
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.lower().startswith("bearer ") else ""
    try:
        body, sig = token.split(".")
        payload = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode()
        user, exp = payload.rsplit("|", 1)
        if hmac.compare_digest(sig, _sign(payload)) and int(exp) > time.time():
            return user
    except Exception:
        pass
    raise HTTPException(401, "Please sign in again.")


class Login(BaseModel):
    username: str = Field(max_length=200)
    password: str = Field(max_length=200)


@app.post("/api/admin/login")
def admin_login(body: Login, request: Request):
    creds = _admin_credentials()
    if creds is None:
        raise HTTPException(503, "Admin is turned off: set ADMIN_USER and ADMIN_PASSWORD on the server.")
    if (limited := _rate_limited(request, "login", limit=10, window=900,
                                 message="Too many sign-in attempts.")) is not None:
        return limited
    user_ok = hmac.compare_digest(body.username.encode(), creds[0].encode())
    pass_ok = hmac.compare_digest(body.password.encode(), creds[1].encode())
    if not (user_ok and pass_ok):
        raise HTTPException(401, "Wrong username or password.")
    token, exp = _make_token(body.username)
    return {"token": token, "expires_at": exp}


@app.get("/api/admin/stats")
def admin_stats(days: int = 30, _: str = Depends(require_admin)):
    return store.stats(max(1, min(days, 365)))


@app.get("/api/admin/chats")
def admin_chats(limit: int = 50, offset: int = 0, rating: str | None = None, outcome: str | None = None,
                manual_id: str | None = None, q: str | None = None, _: str = Depends(require_admin)):
    return store.list_chats(max(1, min(limit, 200)), max(0, offset), rating, outcome or None,
                            manual_id or None, (q or "").strip()[:200] or None)


@app.get("/api/admin/chats/{chat_id}")
def admin_chat(chat_id: str, _: str = Depends(require_admin)):
    chat = store.get_chat(chat_id)
    if chat is None:
        raise HTTPException(404)
    return chat
