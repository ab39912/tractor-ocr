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

# Clear leftovers from an earlier run (another terminal, or one paused with Ctrl+Z).
# uvicorn --reload and next dev each start a child process that holds the port, so match those too.
PATTERNS=("uvicorn api:app" "multiprocessing.spawn" "next-server" "next dev")
for pat in "${PATTERNS[@]}"; do
  pkill -CONT -f "$pat" 2>/dev/null || true   # wake processes paused with Ctrl+Z so they can exit
  pkill -TERM -f "$pat" 2>/dev/null || true
done
sleep 2
for pat in "${PATTERNS[@]}"; do
  pkill -KILL -f "$pat" 2>/dev/null || true   # anything still alive: force it
done
# the old processes can take a few seconds to shut down: wait up to ~10 s for both ports
for port in 8000 3000; do
  for i in $(seq 20); do
    python -c "import socket,sys; sys.exit(socket.socket().connect_ex(('127.0.0.1', $port)) != 0)" || break
    sleep 0.5
  done
  if python -c "import socket,sys; sys.exit(socket.socket().connect_ex(('127.0.0.1', $port)) != 0)"; then
    echo "Port $port is still in use. Close other terminals running the app, or restart the codespace."
    exit 1
  fi
done

trap 'kill 0' EXIT INT TERM
(cd "$ROOT/backend" && uvicorn api:app --host 0.0.0.0 --port 8000 --reload) &
(cd "$ROOT/frontend" && npm run dev) &
wait
