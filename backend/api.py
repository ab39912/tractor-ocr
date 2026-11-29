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
import re
import threading
from datetime import datetime, timezone
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

import config
import llm
from bot import SupportBot

app = FastAPI(title="Tractor Support Assistant API", version="1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

bot = SupportBot()
_feedback_lock = threading.Lock()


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
def chat(req: ChatRequest):
    result = bot.answer(*_args(req))
    result.pop("hits", None)
    for s in result.get("sources", []):
        s.pop("text", None)
    return result


@app.post("/api/chat/stream")
def chat_stream(req: ChatRequest):
    args = _args(req)

    def events():
        for ev in bot.answer_stream(*args):
            yield json.dumps(ev, ensure_ascii=False) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/page/{manual_id}/{page}.png")
def page_image(manual_id: str, page: int):
    if not re.fullmatch(r"[a-z0-9\-]+", manual_id):
        raise HTTPException(404)
    path = config.IMAGES_DIR / manual_id / f"{page}.png"
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@app.post("/api/feedback")
def feedback(fb: Feedback):
    row = fb.model_dump() | {"ts": datetime.now(timezone.utc).isoformat()}
    with _feedback_lock, open(config.DATA_DIR / "feedback.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"ok": True}
