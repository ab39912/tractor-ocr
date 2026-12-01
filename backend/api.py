"""FastAPI backend for the tractor support assistant.

    uvicorn api:app --reload --port 8000        (docs at http://localhost:8000/docs)

Endpoints
  GET  /api/health                      status, LLM provider, loaded manuals
  GET  /api/models                      manuals available for the model picker
  POST /api/chat                        full answer as JSON
  POST /api/chat/stream                 answer streamed as NDJSON events (meta, delta..., done)
  GET  /api/page/{manual_id}/{page}.png manual page image for the viewer
  POST /api/feedback                    thumbs up/down, appended to data/feedback.jsonl
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

import config
import llm
from bot import SupportBot

app = FastAPI(title="Tractor Support Assistant API", version="1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

bot = SupportBot()
_feedback_lock = threading.Lock()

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


def _rate_limited(request: Request) -> JSONResponse | None:
    if RATE_LIMIT <= 0:
        return None
    ip, now = _client_ip(request), time.time()
    with _hits_lock:
        q = _hits[ip]
        while q and now - q[0] > RATE_WINDOW:
            q.popleft()
        if len(q) >= RATE_LIMIT:
            wait = int(RATE_WINDOW - (now - q[0])) + 1
            return JSONResponse({"error": f"You've asked a lot of questions in a short time. "
                                          f"Please try again in about {max(1, wait // 60)} min."},
                                status_code=429, headers={"Retry-After": str(wait)})
        q.append(now)
        if len(_hits) > 5000:                       # forget old visitors
            for k in [k for k, v in _hits.items() if not v or now - v[-1] > RATE_WINDOW]:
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
            "vector_backend": bot.retriever.vectors.kind}


@app.get("/api/models")
def models():
    loaded = set(bot.retriever.manual_ids)
    return {"llm": llm.provider(),
            "models": [{"manual_id": m["manual_id"], "label": m["label"], "category": m["category"]}
                       for m in config.MANUALS if m["manual_id"] in loaded]}


@app.post("/api/chat")
def chat(req: ChatRequest, request: Request):
    if (limited := _rate_limited(request)) is not None:
        return limited
    result = bot.answer(*_args(req))
    result.pop("hits", None)
    for s in result.get("sources", []):
        s.pop("text", None)
    return result


@app.post("/api/chat/stream")
def chat_stream(req: ChatRequest, request: Request):
    if (limited := _rate_limited(request)) is not None:
        return limited
    args = _args(req)

    def events():
        for ev in bot.answer_stream(*args):
            yield json.dumps(ev, ensure_ascii=False) + "\n"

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
    row = fb.model_dump() | {"ts": datetime.now(timezone.utc).isoformat()}
    with _feedback_lock, open(config.DATA_DIR / "feedback.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"ok": True}
