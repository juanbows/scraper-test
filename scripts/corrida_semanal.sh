#!/usr/bin/env bash
# Corrida semanal automatica. La programa cron los martes a las 9:00 a. m.:
#   0 9 * * 2 "/ruta/al/proyecto/scripts/corrida_semanal.sh"
#
# Corre scripts/ejecutar_semanal.py (captura Henkel + competencia, Excel de precios e informe comparativo).
# No corre si ese mismo dia ya hay una corrida completa o con_errores, o si hay otra corrida en curso.
# Toda la salida queda en output/logs/cron.log.

set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
DB="$ROOT/data/historial_homecenter.sqlite"
LOG_DIR="$ROOT/output/logs"

mkdir -p "$LOG_DIR"
exec >>"$LOG_DIR/cron.log" 2>&1

exec 9>"$ROOT/output/.corrida_semanal.lock"
if ! flock -n 9; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] Ya hay una corrida en curso; no se inicia otra"
    exit 0
fi

if "$PY" -I - "$DB" <<'EOF'
import sqlite3
import sys
from datetime import date
from pathlib import Path

db = Path(sys.argv[1])
if not db.exists():
    sys.exit(1)
conn = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)
done = conn.execute(
    "SELECT COUNT(*) FROM corridas WHERE estado != 'fallida' AND inicio >= ?", (date.today().isoformat(),)
).fetchone()[0]
conn.close()
sys.exit(0 if done else 1)
EOF
then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] Ya hay una captura de hoy; no se repite"
    exit 0
fi

echo "[$(date '+%Y-%m-%d %H:%M:%S')] Inicia corrida semanal"
cd "$ROOT"
"$PY" scripts/ejecutar_semanal.py
rc=$?
echo "[$(date '+%Y-%m-%d %H:%M:%S')] Corrida semanal terminada con codigo $rc"
exit $rc
