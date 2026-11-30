"""Minimal LLM clients over plain HTTPS (no SDK needed).

Provider is chosen by env var LLM_PROVIDER (anthropic | openai | none), default from config.
Keys: ANTHROPIC_API_KEY or OPENAI_API_KEY.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

import config


class LLMError(RuntimeError):
    pass


def provider() -> str:
    p = os.environ.get("LLM_PROVIDER", config.LLM_PROVIDER).lower()
    if p == "anthropic" and not os.environ.get("ANTHROPIC_API_KEY"):
        return "none"
    if p == "openai" and not os.environ.get("OPENAI_API_KEY"):
        return "none"
    return p


def _post(url: str, headers: dict, body: dict, timeout: int = 60) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"User-Agent": "tractor-support-bot/1.0", **headers}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise LLMError(f"{e.code}: {e.read().decode(errors='replace')[:500]}") from e
    except urllib.error.URLError as e:
        raise LLMError(str(e)) from e


TRANSCRIBE_PROMPT = """This is a page from a tractor operator's manual. Transcribe ALL text on the page.
- Reproduce tables as Markdown tables, keeping every row, column header, value and unit.
- For maintenance schedules with tick marks per hour interval, write each item with its interval(s)
  in words, e.g. "Engine oil | Replace | first at 50 h, then every 200 h or 12 months".
- For diagrams, list each callout label, and one line describing what the diagram shows.
- Keep headings, DANGER/WARNING/CAUTION boxes and page references.
- Do not add information that is not on the page. Write [illegible] for unreadable values.
Output only the transcription."""


def transcribe_page(png_bytes: bytes, max_tokens: int = 3000) -> str:
    """Vision transcription of one page image (used for tables/diagrams OCR garbles)."""
    import base64
    b64 = base64.b64encode(png_bytes).decode()
    p = provider()
    if p == "anthropic":
        content = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64}},
                   {"type": "text", "text": TRANSCRIBE_PROMPT}]
        return chat("You transcribe technical documents exactly.", [{"role": "user", "content": content}], max_tokens)
    if p == "openai":
        content = [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                   {"type": "text", "text": TRANSCRIBE_PROMPT}]
        return chat("You transcribe technical documents exactly.", [{"role": "user", "content": content}], max_tokens)
    raise LLMError("Vision transcription needs ANTHROPIC_API_KEY or OPENAI_API_KEY")


def _open_stream(url: str, headers: dict, body: dict, timeout: int = 90):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"User-Agent": "tractor-support-bot/1.0", **headers}, method="POST")
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        raise LLMError(f"{e.code}: {e.read().decode(errors='replace')[:500]}") from e
    except urllib.error.URLError as e:
        raise LLMError(str(e)) from e


def iter_sse_data(lines):
    """Yield parsed JSON payloads from 'data: ...' lines of a server-sent-events stream."""
    for raw in lines:
        line = raw.decode("utf-8", errors="replace").strip() if isinstance(raw, bytes) else raw.strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if payload == "[DONE]":
            return
        try:
            yield json.loads(payload)
        except json.JSONDecodeError:
            continue


def anthropic_text_deltas(events):
    for ev in events:
        if ev.get("type") == "content_block_delta" and ev.get("delta", {}).get("type") == "text_delta":
            yield ev["delta"]["text"]
        elif ev.get("type") == "error":
            raise LLMError(str(ev.get("error")))


def openai_text_deltas(events):
    for ev in events:
        for ch in ev.get("choices", []):
            t = (ch.get("delta") or {}).get("content")
            if t:
                yield t


def chat_stream(system: str, messages: list[dict], max_tokens: int = 800):
    """Yield the answer text piece by piece as the model writes it."""
    p = provider()
    if p == "anthropic":
        resp = _open_stream(
            "https://api.anthropic.com/v1/messages",
            {"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01",
             "content-type": "application/json"},
            {"model": os.environ.get("ANTHROPIC_MODEL", config.ANTHROPIC_MODEL), "max_tokens": max_tokens,
             "temperature": 0, "system": system, "messages": messages, "stream": True},
        )
        with resp:
            yield from anthropic_text_deltas(iter_sse_data(resp))
        return
    if p == "openai":
        resp = _open_stream(
            os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/") + "/chat/completions",
            {"Authorization": f'Bearer {os.environ["OPENAI_API_KEY"]}', "content-type": "application/json"},
            {"model": os.environ.get("OPENAI_MODEL", config.OPENAI_MODEL), "max_tokens": max_tokens,
             "temperature": 0, "stream": True,
             "messages": [{"role": "system", "content": system}] + messages},
        )
        with resp:
            yield from openai_text_deltas(iter_sse_data(resp))
        return
    raise LLMError("No LLM provider configured")


def chat(system: str, messages: list[dict], max_tokens: int = 800) -> str:
    """messages: [{"role": "user"|"assistant", "content": str}, ...]"""
    p = provider()
    if p == "anthropic":
        data = _post(
            "https://api.anthropic.com/v1/messages",
            {"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01",
             "content-type": "application/json"},
            {"model": os.environ.get("ANTHROPIC_MODEL", config.ANTHROPIC_MODEL), "max_tokens": max_tokens,
             "temperature": 0, "system": system, "messages": messages},
        )
        return "".join(b.get("text", "") for b in data.get("content", []))
    if p == "openai":
        data = _post(
            os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/") + "/chat/completions",
            {"Authorization": f'Bearer {os.environ["OPENAI_API_KEY"]}', "content-type": "application/json"},
            {"model": os.environ.get("OPENAI_MODEL", config.OPENAI_MODEL), "max_tokens": max_tokens,
             "temperature": 0, "messages": [{"role": "system", "content": system}] + messages},
        )
        return data["choices"][0]["message"]["content"]
    raise LLMError("No LLM provider configured")
