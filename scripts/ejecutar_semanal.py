"""Corrida semanal completa: captura Henkel y competencia, exporta el Excel de precios y genera el informe.

Uso (desde la carpeta del proyecto):
    python scripts/ejecutar_semanal.py
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import TextIO


SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent
LOGS_DIR = ROOT / "output" / "logs"


def run_step(name: str, arguments: list[str], log: TextIO) -> int:
    log.write(f"\n[{datetime.now():%Y-%m-%d %H:%M:%S}] {name}\n")
    log.flush()
    print(f"{name}...", flush=True)
    # Windows usa cp1252 por defecto en la consola; los nombres de producto traen tildes y simbolos.
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    process = subprocess.run([sys.executable, *arguments], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, env=env)
    status = "OK" if process.returncode == 0 else f"ERROR (codigo {process.returncode})"
    log.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {name}: {status}\n")
    log.flush()
    print(f"  {status}", flush=True)
    return process.returncode


def main() -> None:
    parser = argparse.ArgumentParser(description="Captura semanal de precios en Homecenter + Excel de precios + informe comparativo.")
    parser.add_argument("--db", default=str(ROOT / "data" / "historial_homecenter.sqlite"), help="Base SQLite del historial.")
    parser.add_argument("--sin-competencia", action="store_true", help="Captura solo Henkel.")
    parser.add_argument("--sin-informe", action="store_true", help="Solo captura y Excel de precios, sin informe comparativo.")
    parser.add_argument("--sin-web", action="store_true", help="No sube la corrida a la base de la web (Supabase).")
    args = parser.parse_args()

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOGS_DIR / f"ejecucion_{run_id}.log"
    print(f"Corrida {run_id} | log: {log_path}")
    # La carga a la web solo corre si hay conexion configurada (.env o variable DATABASE_URL).
    upload = not args.sin_web and ((ROOT / ".env").exists() or bool(os.environ.get("DATABASE_URL")))
    total = 4 if upload else 3
    upload_args = ["scripts/cargar_supabase.py", "--db", args.db] + (["--sin-informe"] if args.sin_informe else [])

    with open(log_path, "a", encoding="utf-8") as log:
        capture_args = ["scripts/scrape_homecenter_henkel.py", "--run-id", run_id, "--db", args.db]
        if args.sin_competencia:
            capture_args.append("--sin-competencia")
        if run_step(f"1/{total} Captura de precios (25 a 40 minutos)", capture_args, log) != 0:
            print("La captura fallo; no se generan los Excel. Revisar el log.")
            if upload:  # deja registrada la corrida fallida en la web
                run_step(f"{total}/{total} Registro de la corrida fallida en la web", upload_args, log)
            sys.exit(1)
        export_ok = run_step(f"2/{total} Excel de precios", ["scripts/historial.py", "exportar", "--run-id", run_id, "--db", args.db], log) == 0
        report_ok = upload_ok = True
        if not args.sin_informe:
            report_ok = run_step(f"3/{total} Informe comparativo", ["scripts/informe_semanal.py", "--db", args.db], log) == 0
        if upload:
            upload_ok = run_step(f"4/{total} Carga a la base de la web (Supabase)", upload_args, log) == 0

    print(f"Excel de precios: data/precios/precios_homecenter_{run_id}.xlsx" if export_ok else "El Excel de precios fallo; revisar el log.")
    if not args.sin_informe:
        print("Informe: output/informes/" if report_ok else "El informe fallo; revisar el log.")
    if upload:
        print("Base de la web actualizada." if upload_ok else "La carga a la web fallo; revisar el log y repetir con scripts/cargar_supabase.py.")
    sys.exit(0 if export_ok and report_ok and upload_ok else 1)


if __name__ == "__main__":
    main()
