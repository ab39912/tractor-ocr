# TractChat

**A support assistant that answers tractor owners' questions from Mahindra operator manuals, with the page each answer came from.**

[![CI](https://github.com/ab39912/tractor-ocr/actions/workflows/ci.yml/badge.svg)](https://github.com/ab39912/tractor-ocr/actions/workflows/ci.yml)

**Live demo:** [your-app.vercel.app](https://tractchat.vercel.app/)

Try it: [How do I engage 4WD on the 2638?](https://tractchat.vercel.app/?q=How+do+I+engage+4WD+on+the+2638) · [What does the oil pressure light mean on the 2645?](https://tractchat.vercel.app/?q=What+does+the+oil+pressure+light+mean+on+the+2645) · [How often do I change the engine oil on the 6075?](https://tractchat.vercel.app/?q=How+often+do+I+change+the+engine+oil+on+the+6075)

An owner picks their tractor (or names it in the question), asks something like *"the oil can light
came on, what do I do?"*, and gets a short answer written only from that model's manual, with page
citations. Clicking a citation opens the scanned manual page beside the chat, where it can be
zoomed. If the manual doesn't cover the question, TractChat says so instead of guessing.

## Highlights

- **15 scanned manuals, 1,789 pages.** The PDFs are image scans with no text layer, so every page
  is OCR'd with Tesseract, and tables (maintenance schedules, spec sheets) are re-read with a
  vision model.
- **Right manual, every time.** Specs differ between models, so answers come only from the
  matching manual. The model is detected from the question ("my 5155 won't start"), the picker,
  or earlier turns. If it can't tell, it asks instead of mixing manuals.
- **Grounded answers with citations.** Hybrid search (BM25 + vectors, fused with Reciprocal Rank
  Fusion) finds the passages, and the LLM is instructed to use only those passages and cite
  `[p. N]` for every fact, including warnings.
- **Measured, not guessed.** A 141-question held-out test set across 14 manuals, run in CI on
  every push. A change that lowers retrieval accuracy fails the build.
- **Built to run for free.** Next.js on Vercel, FastAPI on Render's free tier (the search index
  was slimmed from 574 MB to a 252 MB peak to fit in 512 MB), Groq for answers.
- **Operable.** Conversations and thumbs up/down are logged (Postgres in production) and
  reviewed on a password-protected admin page. Visitor IPs are stored only as salted hashes and
  logs are deleted after 90 days.

## How it works

```mermaid
flowchart LR
    subgraph Ingestion [Ingestion, offline]
        PDF[Scanned PDFs] --> OCR[Tesseract OCR<br/>rotation fix, quality score]
        OCR --> VIS[Vision model re-reads<br/>tables and low-quality pages]
        VIS --> CH[Section-aware chunks<br/>with page markers]
        CH --> IDX[(BM25 + TF-IDF/LSA index)]
    end
    subgraph Serving [Serving]
        U[Browser] --> FE[Next.js UI<br/>Vercel]
        FE -->|stream| API[FastAPI<br/>Render]
        API --> R[Pick manual, then<br/>hybrid search + RRF]
        R --> IDX
        R --> LLM[LLM answer with<br/>page citations]
        API --> DB[(Postgres logs<br/>+ feedback)]
    end
```

**1. Reading the manuals** (`backend/ingest.py`)
- Each page is rendered at 300 dpi and OCR'd. Pages printed sideways are detected with Tesseract's
  orientation check and turned upright.
- Every page gets a text-quality score. The worst pages and all table pages are sent to a vision
  model (Gemini), which transcribes grids such as maintenance schedules one item per line, with
  their hour intervals.
- Text is split by the manual's own headings into sections, then into windows of about 300 words
  with overlap. Page markers like `[p.35]` stay inside the text so the model can cite the exact page
  even when a section spans several.
- Repeated headers and footers are removed, and OCR noise is filtered out of headings.

**2. Finding the passages** (`backend/retrieval.py`)
- **BM25** catches exact tokens that matter in manuals: `SAE 10W-30`, `540 rpm`, part numbers.
- **TF-IDF + LSA vectors** catch paraphrases ("the light with the oil can" finds "engine oil
  pressure warning lamp").
- Both rankings are fused with **Reciprocal Rank Fusion**, searched only within the chosen manual.
  A small synonym table maps owner wording to manual wording ("oil change" also searches the
  service schedule).

**3. Answering** (`backend/bot.py`, `backend/llm.py`)
- The top 6 passages go to the LLM with rules: use only these excerpts, cite pages, include any
  relevant warning, give procedures as numbered steps, and say "I couldn't find that" rather
  than guess.
- Answers stream to the browser as they are written.
- If the LLM is down or out of quota, the user still gets the most relevant manual lines with
  their pages instead of an error.

## Evaluation

Retrieval is scored by whether a passage from the correct manual page appears in the results.
The correct pages were chosen by reading the manuals, not from TractChat's own output.

| Question set | Questions | Top 1 | Top 3 | Top 6 (sent to the LLM) | MRR |
|---|---|---|---|---|---|
| **Held-out** (14 manuals, never used for tuning) | 141 | 61% | 79% | 93% | 0.72 |
| Development (eMax 20S, used while tuning) | 35 | 83% | 100% | 100% | 0.91 |

The held-out set is the honest number. The development set was used to tune search, so it
overstates accuracy and is only there to catch regressions.

Where it misses: engine-starting procedures, troubleshooting tables and some maintenance-schedule
grids, which are the pages OCR reads worst. That is the target for the next round of work
(see Roadmap).

```bash
cd backend
python eval/run_eval.py --file eval/holdout.jsonl --by-manual   # per-manual breakdown
python eval/gate.py                                              # what CI runs
```

## Testing and CI

Every push and pull request runs `.github/workflows/ci.yml`:

- **Backend:** downloads the published data package, builds the index, runs the test suite
  (manual detection, refusals, the no-LLM fallback, every API endpoint, the rate limit, admin
  login, and log storage against a real Postgres), then the **retrieval quality gate**, which
  fails if top-3 or top-6 accuracy drops below the minimums in `backend/eval/thresholds.json`.
- **Frontend:** production build and strict TypeScript check.

Tests use no API keys, so CI costs nothing.

## Tech stack

| Layer | Tools |
|---|---|
| Frontend | Next.js 15, React 19, TypeScript, Motion |
| API | FastAPI, streaming NDJSON, per-visitor rate limiting |
| Ingestion | pypdfium2, Tesseract OCR, Gemini (vision transcription) |
| Search | BM25 and TF-IDF/LSA (scikit-learn), Reciprocal Rank Fusion |
| Answers | Any OpenAI-compatible API (deployed with Groq, `openai/gpt-oss-120b`) or Anthropic |
| Storage | Postgres (Neon) in production, SQLite locally |
| Hosting | Vercel (frontend), Render (API), GitHub Releases (data package) |
| CI | GitHub Actions: tests, retrieval quality gate, daily vision-transcription job |

## Repository layout

```
backend/
  api.py            FastAPI app: chat, streaming, page images, feedback, admin
  bot.py            picks the manual, retrieves, builds the prompt, answers
  retrieval.py      BM25 + vector index and hybrid search
  ingest.py         OCR, vision transcription, chunking
  llm.py            LLM and vision API calls (OpenAI-compatible or Anthropic)
  store.py          chat and feedback logs (Postgres or SQLite)
  config.py         manuals, model aliases, synonyms, settings
  eval/             question sets, run_eval.py, gate.py, thresholds.json
  tests/            pytest suite
  scripts/          pack/fetch the data package, vision progress
frontend/
  app/page.tsx      chat UI
  app/admin/        admin dashboard
  components/       answer renderer, manual page viewer
.github/workflows/  CI and the daily vision job
render.yaml         Render blueprint for the API
```

## Run it locally (GitHub Codespaces)

1. **Open a codespace** on this repo (Code, then Codespaces, then Create). Setup installs
   Tesseract, the Python packages and the npm packages.
2. **Add an LLM key as Codespaces secrets** (GitHub Settings, then Codespaces, then Secrets),
   for example Groq:

   | Secret | Value |
   |---|---|
   | `LLM_PROVIDER` | `openai` |
   | `OPENAI_API_KEY` | your Groq key |
   | `OPENAI_BASE_URL` | `https://api.groq.com/openai/v1` |
   | `OPENAI_MODEL` | `openai/gpt-oss-120b` |

   Without a key, TractChat runs in excerpt mode and shows manual lines instead of written answers.
3. **Get the data**, either way:
   - Download the published package: `cd backend && DATA_REPO=ab39912/tractor-ocr python scripts/fetch_data.py && python retrieval.py`
   - Or build it yourself: put the manual PDFs in `backend/manuals/` and run `python ingest.py --workers 2`
     (about 1 to 2 minutes per manual). `python ingest.py --vision` re-reads table pages
     and needs `VISION_API_KEY`.
4. **Start it:** `./dev.sh` from the repo root. The UI is on port 3000, the API on port 8000
   (interactive docs at `/docs`). Open port 3000 in a browser tab from the Ports panel.
5. **Admin page:** `/admin`, signing in with `admin` / `admin` locally.

## Deploy

The frontend goes on Vercel (root directory `frontend`, with `BACKEND_URL` set to the API's URL)
and the API on Render from `render.yaml`. The OCR output, index inputs and page images are packed
into a single file attached to a GitHub Release, which Render downloads at build time.
Step-by-step instructions, including the database and admin settings, are in [DEPLOY.md](DEPLOY.md).

## Limitations

- Accuracy depends on OCR. Dense tables and faint scans are the weakest pages, and the vision
  pass is still working through them.
- Search uses TF-IDF/LSA vectors rather than neural embeddings, to fit the free 512 MB server.
- Answers cover only what is in the 15 loaded manuals. Anything else gets a "couldn't find
  that, please contact your dealer" reply.
- The free Render instance sleeps when idle, so the first question after a quiet period waits
  up to a minute while it wakes. The UI says so while it waits.

## Roadmap

- Neural embeddings through a hosted API, plus a reranker, aimed at the held-out misses above.
- Answer-level evaluation: checking that cited pages actually support each answer.
- Turning thumbs-down conversations from the admin page into new test questions.

## Notes

The operator manuals are Mahindra's copyrighted documents. They are not stored in this
repository: the deployed app downloads its data package at build time. This is an independent
project and is not affiliated with or endorsed by Mahindra.