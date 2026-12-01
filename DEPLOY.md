# Deploying TractChat (Render + Vercel)

```
Visitor ──► Vercel (Next.js, frontend/) ──► Render (FastAPI, backend/) ──► Groq (answers)
                                             └─ data package from a GitHub Release:
                                                page images (JPEG), chunks.jsonl, manual PDFs
```

The manuals and generated data are not in git (too big, and Mahindra's PDFs). They travel as one
file, `tractchat-data.tar` (~545 MB), attached to a GitHub Release. Render downloads it during
every deploy and rebuilds the search index from it.

Measured: the backend peaks at ~250 MB of memory, inside Render's free 512 MB.

---

## 1. Build and upload the data package (codespace)

```bash
cd /workspaces/tractor-ocr/backend
python ingest.py                 # make sure chunks reflect the latest (vision) pages
python scripts/pack_data.py      # -> dist/tractchat-data.tar
gh release create data-v1 dist/tractchat-data.tar --title "TractChat data" --notes "Deploy data"
```

If `gh` refuses (permissions), use the website instead: your repo → **Releases** → **Draft a new
release** → tag `data-v1` → attach `backend/dist/tractchat-data.tar` (download it from the
codespace first: right-click the file → Download) → **Publish**.

## 2. Backend on Render

1. **Private repo only:** create a token Render can use to download the release.
   GitHub → Settings → Developer settings → Fine-grained tokens → Generate:
   *Repository access:* only `tractor-ocr`; *Permissions:* **Contents: Read-only**. Copy it.
2. render.com → **New → Blueprint** → connect GitHub → pick the repo. Render reads `render.yaml`
   and asks for the secret values:
   - `DATA_REPO` = `yourname/tractor-ocr`
   - `GITHUB_TOKEN` = the token from step 1 (leave empty for a public repo)
   - `OPENAI_API_KEY` = your Groq key (`gsk_...`)
3. **Apply.** The first build takes ~5–10 minutes (installing packages, downloading 545 MB).
4. Check it: open `https://<your-service>.onrender.com/api/health` → `{"ok": true, "manuals": [...15...]}`.

## 3. Frontend on Vercel

1. vercel.com → **Add New → Project** → import the repo.
2. **Root Directory:** `frontend` (Framework: Next.js is detected).
3. **Environment Variables:** `BACKEND_URL` = `https://<your-service>.onrender.com` (no trailing slash).
   Set it *before* the first deploy: Next.js reads it at build time.
4. **Deploy.** Open the Vercel URL and ask a question.

## Updating

- **Code:** push to `main`; Render and Vercel redeploy automatically.
- **Data** (e.g. after more Gemini vision passes):
  ```bash
  cd backend && python ingest.py && python scripts/pack_data.py
  gh release upload data-v1 dist/tractchat-data.tar --clobber
  ```
  then Render → your service → **Manual Deploy → Clear build cache & deploy**.

## Free-plan behaviour (good to know before you share the link)

- **Render sleeps after ~15 minutes idle.** The first visit after that takes up to a minute; the
  page shows "Starting the answer service…" and retries by itself.
- **Disk is temporary:** 👍/👎 feedback (`data/feedback.jsonl`) and cached zoom images are lost on
  each restart or deploy. For lasting feedback, add a database later.
- **Rate limit:** 30 questions per visitor per 10 minutes (`RATE_LIMIT`, `RATE_WINDOW_SECONDS`).
  Groq's free tier has its own daily limit; if many people use the link, answers fall back to
  manual excerpts when it runs out.
- **Zoom images** are drawn at `HI_DPI=250` on Render (300 locally) to stay inside 512 MB.

## Troubleshooting

| Symptom | Check |
|---|---|
| Render build fails at "Downloading data package" | `DATA_REPO` spelling; release tag `data-v1`; asset name `tractchat-data.tar`; token has Contents: Read |
| `/api/health` works but the Vercel site says it can't reach the service | `BACKEND_URL` in Vercel (https, no trailing slash), then redeploy Vercel |
| Answers are raw manual lines | `OPENAI_API_KEY` / `LLM_PROVIDER` on Render; check Render logs for `[LLM error]` |
| Render restarts with "out of memory" | lower `HI_DPI` to 200 |

## Chat logs and the admin page

Every answer is saved (question, answer, manual, outcome, response time, sources) together with
any thumbs up/down. Visitors are stored only as a salted hash of their IP. Rows older than
`LOG_RETENTION_DAYS` (default 90) are deleted.

- **Locally** logs go to `backend/data/tractchat.db` (SQLite) and the admin page at
  http://localhost:3000/admin signs in with **admin / admin**.
- **On Render** set these in the service's Environment tab:

| Key | Value |
|---|---|
| `DATABASE_URL` | Neon connection string (neon.tech, free tier: New project, then Connect, then copy the `postgresql://...?sslmode=require` URL) |
| `ADMIN_USER`, `ADMIN_PASSWORD` | your admin login. Without both, the admin API is turned off on Render |
| `ADMIN_SECRET` | any long random string; keeps you signed in across restarts |

Without `DATABASE_URL` the logs go to a SQLite file on Render's disk, which is wiped on every
deploy; the admin page shows a warning when that is the case.
