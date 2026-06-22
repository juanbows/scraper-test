#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_ID="$(date +%Y%m%d_%H%M%S)"
LOG_PATH="$ROOT_DIR/output/scraper.log"

mkdir -p "$ROOT_DIR/output/capturas"

if [[ -x "$ROOT_DIR/.venv/bin/python" ]]; then
  PYTHON_BIN="$ROOT_DIR/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="$(command -v python3)"
else
  echo "[$(date -Is)] ERROR: no se encontro python" >> "$LOG_PATH"
  exit 1
fi

{
  echo "[$(date -Is)] Inicio captura $RUN_ID"
  cd "$ROOT_DIR"
  "$PYTHON_BIN" scripts/scrape_pilot.py --target "${SCRAPER_TARGET:-999}" --run-id "$RUN_ID"
  echo "[$(date -Is)] Fin captura $RUN_ID"
} >> "$LOG_PATH" 2>&1
