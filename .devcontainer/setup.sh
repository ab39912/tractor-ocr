#!/usr/bin/env bash
# Runs once when the codespace is created.
set -euo pipefail
cd "$(dirname "$0")/.."

echo "==> Installing Tesseract OCR"
sudo apt-get update -qq
sudo apt-get install -y -qq tesseract-ocr > /dev/null

echo "==> Installing Python packages"
pip install --quiet --upgrade pip
pip install --quiet -r backend/requirements.txt

echo "==> Installing frontend packages"
(cd frontend && npm install --no-fund --no-audit)

chmod +x dev.sh
echo
echo "Setup done. Next:"
echo "  1. Drag your manual PDFs into backend/manuals/"
echo "  2. cd backend && python ingest.py"
echo "  3. ./dev.sh   (from the repo root)"
