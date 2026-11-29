# Tractor Support Assistant

A support chatbot that answers tractor owners' questions from Mahindra operator manuals.
It finds the right section of the right model's manual, writes a grounded answer with page
citations, and streams it into a Next.js chat UI. Clicking a citation opens that manual page
next to the chat.

**Stack:** Next.js 15 + React 19 + TypeScript (UI) · FastAPI (API) · Tesseract OCR and a
vision LLM (ingestion) · BM25 + vector hybrid search · Claude or OpenAI (answers)

```
 Browser ──► Next.js :3000 ──/api/chat (stream)──► FastAPI :8000 ──► SupportBot
              │  /backend/* (proxy)                                     │
              └──────────────────────────────────────────────────────►  ├─ pick manual (model detection)
                                                                         ├─ hybrid search (BM25 + vectors, RRF)
 PDFs ──► ingest.py: text or OCR ──► section chunks ──► index           └─ LLM answer, [p. N] citations, streamed
```

## Run it in GitHub Codespaces

1. **Create a repo.** Push this folder to a new GitHub repository. Make it private if you
   commit the manual PDFs, since those are Mahindra's copyrighted documents.
   `.gitignore` already leaves out the PDFs and the generated `backend/data/` folder.
2. **Add your API key as a Codespaces secret.** Go to GitHub → Settings → Codespaces →
   Secrets → New secret, named `ANTHROPIC_API_KEY`, and give this repository access.
   (Or use `OPENAI_API_KEY` and also add `LLM_PROVIDER` = `openai`.)
   Without a key, the app runs in "excerpt mode" and shows manual excerpts instead of written answers.
3. **Open the codespace.** Go to Code → Codespaces → Create codespace on main. The first
   start takes about 3–5 minutes: it installs Tesseract, the Python packages and the npm packages.
4. **Add the manuals.** Drag your PDFs from your computer into `backend/manuals/` in the
   VS Code file explorer. Keep Mahindra's file names (`1626-Operator-Manual.pdf`,
   `Max-Series-Operator-Manual.pdf`, …), because `backend/config.py` matches manuals by file name.
5. **Build the index.**
   ```bash
   cd backend
   python ingest.py --workers 2
   python ingest.py --vision      # optional, recommended: re-reads table pages (~cents/page, needs a key)
   cd ..
   ```
   Scanned manuals take about 1–2 minutes each on a 2-core codespace. Results are cached
   in `backend/data/`.
6. **Start the app.**
   ```bash
   ./dev.sh
   ```
   Codespaces opens port 3000 in your browser. Port 8000 is the API, with interactive docs at `/docs`.

If you added the secret after the codespace was created, rebuild or restart the codespace
so the key is picked up. Run `echo ${ANTHROPIC_API_KEY:0:7}` to check that it's set.

## Run it on your own machine

Requires Python 3.10+, Node 20+ and Tesseract
(`brew install tesseract` / `sudo apt install tesseract-ocr` /
[Windows installer](https://github.com/UB-Mannheim/tesseract/wiki), then set `TESSERACT_CMD`).
```bash
pip install -r backend/requirements.txt
(cd frontend && npm install)
(cd backend && python ingest.py)
export ANTHROPIC_API_KEY=sk-ant-...
./dev.sh
```

## Project layout

```
.devcontainer/          Codespaces: Python 3.12 + Node 22 + Tesseract, ports 3000/8000
dev.sh                  starts API + UI together
backend/
  config.py             manual ↔ model mapping, aliases, synonyms, settings
  ingest.py             PDF → text/OCR (+ optional vision pass) → section chunks → index
  retrieval.py          BM25 + vectors (sentence-transformers or TF-IDF/LSA), rank fusion
  bot.py                model resolution, grounding prompt, refusals, streaming events
  llm.py                Anthropic / OpenAI over HTTPS, streaming, page transcription
  api.py                FastAPI: /api/chat, /api/chat/stream, /api/models, /api/page, /api/feedback
  eval/                 question set + hit@k / MRR / answer checks
frontend/
  app/page.tsx          chat UI: model picker, streaming, citations, page viewer, feedback
  app/api/chat/route.ts streams the answer through from FastAPI
  next.config.mjs       proxies /backend/* to FastAPI (no CORS, one public port)
  lib/                  NDJSON stream reader, safe markdown parsing (no innerHTML)
  components/           Answer, PageViewer
```

## How it works (talking points for interviews)

- **Scanned PDFs.** Pages without a text layer are rendered at 300 dpi and OCR'd. Each page
  gets a quality score, and low scorers (tables, spec sheets) can be re-transcribed by a vision LLM.
- **Section-aware chunking.** Chunks follow the manual's own headings, carry chapter context
  ("Troubleshooting › Engine System"), and keep DANGER/WARNING boxes with their procedure.
- **One model's manual per answer.** The model comes from the picker, the question or the
  conversation. Otherwise the bot asks. If a named model's manual isn't loaded, it says so
  instead of answering from another tractor's manual.
- **Hybrid retrieval.** BM25 handles exact tokens (part numbers, "10W-30"), vectors handle
  paraphrase, and Reciprocal Rank Fusion merges them. A synonym table maps owner phrasing to
  manual phrasing ("tiller" → "rotavator").
- **Grounded generation.** Temperature 0, answer only from the excerpts, cite pages, refuse
  and refer to the dealer when the manual doesn't cover it.
- **Streaming.** FastAPI emits NDJSON events (`meta` with sources, `delta` text chunks,
  `done`). A Next.js route handler passes the stream through unbuffered. A Stop button
  cancels both the browser and the backend request.
- **Feedback loop.** 👍/👎 on each answer is appended to `backend/data/feedback.jsonl`.
  The 👎 questions become your next evaluation set.

## Evaluation

```bash
cd backend
python eval/run_eval.py              # retrieval: hit@1/3/k, MRR
python eval/run_eval.py --answers    # + citation, fact and refusal checks (uses the LLM)
```

eMax 20S, 35 questions, TF-IDF/LSA + BM25: **hit@1 71%, hit@3 97%, hit@6 100%, MRR 0.84.**
These questions were written during development and the synonym list was partly tuned on
them. Before quoting numbers, have someone else write 30+ new questions per manual into
`eval/holdout.jsonl` and report `python eval/run_eval.py --file eval/holdout.jsonl`.

## Deploying (after Codespaces)

- **Frontend:** Vercel. Set `BACKEND_URL` to the API's public URL.
- **API:** Render, Railway or Fly.io, from the `backend/` folder:
  `uvicorn api:app --host 0.0.0.0 --port $PORT`.
  Ship `backend/data/`, the built index, with it, or run `ingest.py` in the build step.
- Before making it public, add a rate limit and keep the API key server-side only (it already is).
