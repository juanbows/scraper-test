"""Base SQLite con el historial de capturas y exportacion del Excel de precios.

Uso:
    python scripts/historial.py corridas                    # lista las corridas guardadas
    python scripts/historial.py exportar                    # Excel de precios de la ultima corrida
    python scripts/historial.py exportar --run-id 20261029_165833
"""

from __future__ import annotations

import argparse
import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "historial_homecenter.sqlite"
PRICES_DIR = ROOT / "data" / "precios"

BOOL_COLUMNS = ("encontrado", "tiene_promocion", "disponible_domicilio", "disponible_retiro_tienda", "disponible_compra_tienda")
NUMERIC_PREFIXES = ("precio", "descuento", "ahorro", "promo_cantidad", "variacion", "calificacion", "num_resenas")
INTEGER_COLUMNS = ("num_resenas", "promo_cantidad_minima")
CAPTURE_KEY = ("run_id", "product_id")
CAPTURE_INDEXES = {
    "idx_capturas_fecha": ("fecha_captura",),
    "idx_capturas_producto": ("product_id", "fecha_captura"),
    "idx_capturas_segmento": ("grupo", "segmento"),
}

# Orden de columnas del Excel de precios: primero lo que se usa para comparar, despues el detalle tecnico.
PRICE_SHEET_COLUMNS = [
    "fecha",
    "dia_semana",
    "grupo",
    "marca",
    "segmento",
    "nombre",
    "contenido",
    "precio_normal",
    "precio_venta",
    "precio_cmr",
    "tiene_promocion",
    "promo_descripcion",
    "descuento_pct",
    "ahorro_valor",
    "promo_inicio",
    "promo_fin",
    "promo_adicional",
    "precio_unitario_promo_cantidad",
    "precio_unidad_medida",
    "unidad_medida",
    "precio_normal_anterior",
    "precio_venta_anterior",
    "variacion_precio_normal_pct",
    "variacion_precio_venta_pct",
    "fecha_captura_anterior",
    "stock_estado",
    "url",
    "proveedor",
    "categoria",
    "product_id",
]
HEADER_FILL = "1C5CAB"


def is_numeric_column(column: str) -> bool:
    return column.startswith(NUMERIC_PREFIXES)


def column_type(column: str) -> str:
    if column in BOOL_COLUMNS or column in INTEGER_COLUMNS:
        return "INTEGER"
    if is_numeric_column(column):
        return "REAL"
    return "TEXT"


def connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS corridas (
            run_id TEXT PRIMARY KEY,
            inicio TEXT NOT NULL,
            fin TEXT,
            duracion_segundos REAL,
            productos_henkel INTEGER,
            productos_competencia INTEGER,
            fichas_sin_datos INTEGER,
            fichas_desde_listado INTEGER,
            estado TEXT NOT NULL,
            detalle TEXT
        )
        """
    )
    conn.commit()
    return conn


def table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')]


def ensure_capture_table(conn: sqlite3.Connection, columns: list[str]) -> None:
    existing = table_columns(conn, "capturas")
    if existing:
        # Columnas nuevas del scraper se agregan sin perder el historial ya guardado.
        for column in columns:
            if column not in existing:
                conn.execute(f'ALTER TABLE capturas ADD COLUMN "{column}" {column_type(column)}')
    else:
        definitions = [
            f'"{column}" {column_type(column)}{" NOT NULL" if column in CAPTURE_KEY else ""}' for column in columns
        ]
        keys = ", ".join(f'"{column}"' for column in CAPTURE_KEY)
        conn.execute(f"CREATE TABLE capturas ({', '.join(definitions)}, PRIMARY KEY ({keys}))")
    present = set(table_columns(conn, "capturas"))
    for name, index_columns in CAPTURE_INDEXES.items():
        if set(index_columns) <= present:
            conn.execute(f'CREATE INDEX IF NOT EXISTS {name} ON capturas ({", ".join(index_columns)})')


def save_capture(conn: sqlite3.Connection, capture: pd.DataFrame) -> None:
    if capture.empty:
        return
    ensure_capture_table(conn, list(capture.columns))
    capture = capture.drop_duplicates(list(CAPTURE_KEY), keep="first")
    capture.to_sql("capturas", conn, if_exists="append", index=False)
    conn.commit()


def register_run(
    conn: sqlite3.Connection,
    run_id: str,
    started: datetime,
    capture: pd.DataFrame | None,
    status: str,
    detail: str | None = None,
) -> None:
    finished = datetime.now()
    counts = {"Henkel": None, "Competencia": None}
    missing = from_listing = None
    if capture is not None and not capture.empty:
        found = capture[capture["encontrado"] == True]  # noqa: E712
        counts = {group: int((found["grupo"] == group).sum()) for group in counts}
        missing = int((capture["encontrado"] != True).sum())  # noqa: E712
        from_listing = int((capture["fuente_datos"] == "listado_marca").sum())
    conn.execute(
        """
        INSERT OR REPLACE INTO corridas (run_id, inicio, fin, duracion_segundos, productos_henkel, productos_competencia,
                                         fichas_sin_datos, fichas_desde_listado, estado, detalle)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            started.isoformat(timespec="seconds"),
            finished.isoformat(timespec="seconds"),
            round((finished - started).total_seconds(), 1),
            counts["Henkel"],
            counts["Competencia"],
            missing,
            from_listing,
            status,
            detail,
        ),
    )
    conn.commit()


def normalize_types(df: pd.DataFrame) -> pd.DataFrame:
    for column in df.columns:
        if is_numeric_column(column):
            df[column] = pd.to_numeric(df[column], errors="coerce")
    for column in BOOL_COLUMNS:
        if column in df.columns:
            df[column] = df[column].map(lambda value: None if pd.isna(value) else bool(int(value)))
    df["fecha_captura"] = pd.to_datetime(df["fecha_captura"])
    return df


def load_captures(conn: sqlite3.Connection, since: date | None = None) -> pd.DataFrame:
    if not table_columns(conn, "capturas"):
        return pd.DataFrame()
    query = "SELECT * FROM capturas"
    params: tuple = ()
    if since is not None:
        query += " WHERE fecha_captura >= ?"
        params = (since.isoformat(),)
    return normalize_types(pd.read_sql_query(query, conn, params=params, dtype={"product_id": str, "sku": str}))


def latest_run_id(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT run_id FROM corridas WHERE estado != 'fallida' ORDER BY inicio DESC LIMIT 1").fetchone()
    if row is None and table_columns(conn, "capturas"):
        row = conn.execute("SELECT MAX(run_id) FROM capturas").fetchone()
    return row[0] if row and row[0] else None


def load_run(conn: sqlite3.Connection, run_id: str | None = None) -> pd.DataFrame:
    run_id = run_id or latest_run_id(conn)
    if not run_id or not table_columns(conn, "capturas"):
        return pd.DataFrame()
    df = pd.read_sql_query("SELECT * FROM capturas WHERE run_id = ?", conn, params=(run_id,), dtype={"product_id": str, "sku": str})
    return normalize_types(df) if not df.empty else df


def write_prices_excel(capture: pd.DataFrame, path: Path) -> Path:
    data = capture.copy()
    data["fecha_captura"] = pd.to_datetime(data["fecha_captura"]).dt.strftime("%Y-%m-%d %H:%M")
    first = [column for column in PRICE_SHEET_COLUMNS if column in data.columns]
    data = data[first + [column for column in data.columns if column not in first]]
    data = data.sort_values(["grupo", "segmento", "marca", "nombre"], ascending=[False, True, True, True], na_position="last")
    summary = (
        data[data["encontrado"] == True]  # noqa: E712
        .groupby(["grupo", "marca"], dropna=False)
        .agg(
            productos=("product_id", "count"),
            con_promocion=("tiene_promocion", "sum"),
            descuento_promedio_pct=("descuento_pct", "mean"),
            con_promo_cantidad=("promo_cantidad_minima", lambda values: values.notna().sum()),
            agotados=("stock_estado", lambda values: (values == "agotado").sum()),
        )
        .reset_index()
        .sort_values(["grupo", "productos"], ascending=[False, False])
    )

    path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        data.to_excel(writer, index=False, sheet_name="precios")
        summary.to_excel(writer, index=False, sheet_name="resumen_marcas")
        for sheet in writer.sheets.values():
            sheet.freeze_panes = "A2"
            sheet.auto_filter.ref = sheet.dimensions
            for col_index, cell in enumerate(sheet[1], start=1):
                header = str(cell.value)
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor=HEADER_FILL)
                cell.alignment = Alignment(wrap_text=True, vertical="center")
                if header.startswith(("precio", "ahorro")):
                    fmt = '"$"#,##0'
                elif header.endswith("_pct"):
                    fmt = '0.0"%"'
                else:
                    fmt = None
                width = {"nombre": 55, "promo_descripcion": 70, "url": 45, "atributos": 60}.get(header, max(12, min(len(header) + 2, 30)))
                sheet.column_dimensions[get_column_letter(col_index)].width = width
                if fmt:
                    for row in range(2, sheet.max_row + 1):
                        sheet.cell(row=row, column=col_index).number_format = fmt
            sheet.row_dimensions[1].height = 32
    return path


def export_run(conn: sqlite3.Connection, run_id: str | None = None, path: Path | None = None) -> Path:
    capture = load_run(conn, run_id)
    if capture.empty:
        raise RuntimeError("No hay capturas guardadas para exportar.")
    run_id = str(capture["run_id"].iloc[0])
    return write_prices_excel(capture, path or PRICES_DIR / f"precios_homecenter_{run_id}.xlsx")


def main() -> None:
    parser = argparse.ArgumentParser(description="Consulta la base de historial y exporta el Excel de precios.")
    parser.add_argument("accion", choices=("corridas", "exportar"))
    parser.add_argument("--db", default=str(DB_PATH), help="Base SQLite del historial.")
    parser.add_argument("--run-id", default=None, help="Corrida a exportar. Por defecto la ultima.")
    parser.add_argument("--salida", default=None, help="Ruta del Excel. Por defecto data/precios/precios_homecenter_<run-id>.xlsx.")
    args = parser.parse_args()

    with closing(connect(Path(args.db))) as conn:
        if args.accion == "corridas":
            runs = pd.read_sql_query("SELECT * FROM corridas ORDER BY inicio", conn)
            print(runs.to_string(index=False) if not runs.empty else "No hay corridas registradas.")
        else:
            path = export_run(conn, args.run_id, Path(args.salida) if args.salida else None)
            print(f"Excel de precios: {path}")


if __name__ == "__main__":
    main()
