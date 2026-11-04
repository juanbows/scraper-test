#!/usr/bin/env bash
# Corrida semanal automatica, pensada para cron cada 15 minutos.
#
# Corre scripts/ejecutar_lunes.py (captura Henkel + competencia, Excel de precios e informe comparativo)
# una sola vez por semana: la primera vez que el equipo este encendido desde el lunes a las 00:00.
# Si el lunes el equipo (o WSL) esta apagado, la corrida se hace apenas se encienda esa semana.
#
# No corre si:
#   - ya hay una corrida completa o con_errores desde el lunes de esta semana,
#   - ya van MAX_FALLIDAS corridas fallidas esta semana (revisar output/logs/),
#   - hay otra corrida en curso.

set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
DB="$ROOT/data/historial_homecenter.sqlite"
LOG_DIR="$ROOT/output/logs"
MAX_FALLIDAS=3

mkdir -p "$LOG_DIR"
exec >>"$LOG_DIR/cron.log" 2>&1

exec 9>"$ROOT/output/.corrida_semanal.lock"
flock -n 9 || exit 0

"$PY" -I - "$DB" "$MAX_FALLIDAS" <<'EOF'
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

db, max_failed = Path(sys.argv[1]), int(sys.argv[2])
now = datetime.now()
monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
if not db.exists():
    sys.exit(0)
conn = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)
states = [row[0] for row in conn.execute("SELECT estado FROM corridas WHERE inicio >= ?", (monday.isoformat(timespec="seconds"),))]
conn.close()
if any(state != "fallida" for state in states):
    sys.exit(1)  # ya hay captura esta semana
if states.count("fallida") >= max_failed:
    sys.exit(2)  # demasiados intentos fallidos esta semana
sys.exit(0)
EOF
check=$?
[ "$check" -eq 0 ] || exit 0

echo "[$(date '+%Y-%m-%d %H:%M:%S')] Inicia corrida semanal"
cd "$ROOT"
"$PY" scripts/ejecutar_lunes.py
rc=$?
echo "[$(date '+%Y-%m-%d %H:%M:%S')] Corrida semanal terminada con codigo $rc"
exit $rc
