"""Corrida semanal completa: Easy y Homecenter (Henkel y competencia), Excel de precios, informe y carga a la web.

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
    parser = argparse.ArgumentParser(description="Corrida semanal: Easy y Homecenter (captura, Excel de precios, informe y carga a la web).")
    parser.add_argument("--db", default=str(ROOT / "data" / "historial_homecenter.sqlite"), help="Base SQLite del historial de Homecenter.")
    parser.add_argument("--sin-competencia", action="store_true", help="Captura solo Henkel (en las dos tiendas).")
    parser.add_argument("--sin-informe", action="store_true", help="Sin informe comparativo de Homecenter.")
    parser.add_argument("--sin-web", action="store_true", help="No sube las corridas a la base de la web (Supabase).")
    parser.add_argument("--sin-easy", action="store_true", help="No captura Easy.")
    args = parser.parse_args()

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOGS_DIR / f"ejecucion_{run_id}.log"
    print(f"Corrida {run_id} | log: {log_path}")
    # La carga a la web solo corre si hay conexion configurada (.env o variable DATABASE_URL).
    upload = not args.sin_web and ((ROOT / ".env").exists() or bool(os.environ.get("DATABASE_URL")))
    easy = not args.sin_easy
    total = (2 if easy and upload else 1 if easy else 0) + (4 if upload else 3)
    step = iter(range(1, total + 1))
    label = lambda text: f"{next(step)}/{total} {text}"
    competition = ["--sin-competencia"] if args.sin_competencia else []
    homecenter_upload = ["scripts/cargar_supabase.py", "--tienda", "homecenter", "--db", args.db] + (["--sin-informe"] if args.sin_informe else [])
    easy_ok = True

    with open(log_path, "a", encoding="utf-8") as log:
        # Easy primero: tarda menos de un minuto y no depende de Homecenter.
        if easy:
            easy_ok = run_step(label("Easy: captura de precios (menos de 1 minuto)"),
                               ["scripts/scrape_easy.py", "--run-id", run_id, "--excel", *competition], log) == 0
            if upload:
                easy_ok = run_step(label("Easy: carga a la web (Supabase)"), ["scripts/cargar_supabase.py", "--tienda", "easy"], log) == 0 and easy_ok

        if run_step(label("Homecenter: captura de precios (25 a 40 minutos)"),
                    ["scripts/scrape_homecenter_henkel.py", "--run-id", run_id, "--db", args.db, *competition], log) != 0:
            print("La captura de Homecenter fallo; no se generan sus Excel. Revisar el log.")
            if upload:  # deja registrada la corrida fallida en la web
                run_step("Homecenter: registro de la corrida fallida en la web", homecenter_upload, log)
            sys.exit(1)
        export_ok = run_step(label("Homecenter: Excel de precios"), ["scripts/historial.py", "exportar", "--run-id", run_id, "--db", args.db], log) == 0
        report_ok = upload_ok = True
        if not args.sin_informe:
            report_ok = run_step(label("Homecenter: informe comparativo"), ["scripts/informe_semanal.py", "--db", args.db], log) == 0
        if upload:
            upload_ok = run_step(label("Homecenter: carga a la web (Supabase)"), homecenter_upload, log) == 0

    if easy:
        print(f"Easy: Excel en data/precios_easy/precios_easy_{run_id}.xlsx" if easy_ok else "Easy fallo; revisar el log (Homecenter no se ve afectado).")
    print(f"Homecenter: Excel en data/precios/precios_homecenter_{run_id}.xlsx" if export_ok else "El Excel de Homecenter fallo; revisar el log.")
    if not args.sin_informe:
        print("Informe: output/informes/" if report_ok else "El informe fallo; revisar el log.")
    if upload:
        print("Base de la web actualizada." if upload_ok else "La carga de Homecenter a la web fallo; repetir con scripts/cargar_supabase.py.")
    sys.exit(0 if export_ok and report_ok and upload_ok and easy_ok else 1)


if __name__ == "__main__":
    main()
