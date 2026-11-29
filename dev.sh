#!/usr/bin/env bash
# Start the API (port 8000) and the Next.js UI (port 3000) together. Ctrl+C stops both.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"

if [ ! -f "$ROOT/backend/data/chunks.jsonl" ]; then
  echo "No index yet. Put PDFs in backend/manuals/ and run:  cd backend && python ingest.py"
  exit 1
fi
if [ -z "${ANTHROPIC_API_KEY:-}" ] && [ -z "${OPENAI_API_KEY:-}" ]; then
  echo "Note: no ANTHROPIC_API_KEY / OPENAI_API_KEY set - running in excerpt mode."
fi

trap 'kill 0' EXIT INT TERM
(cd "$ROOT/backend" && uvicorn api:app --host 0.0.0.0 --port 8000 --reload) &
(cd "$ROOT/frontend" && npm run dev) &
wait
