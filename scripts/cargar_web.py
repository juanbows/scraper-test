"""Carga las corridas del historial SQLite en la base local de la web (DuckDB, data/web.duckdb).

Uso (desde la carpeta del proyecto):
    python scripts/cargar_web.py                                   # carga las corridas que aún no están en la base
    python scripts/cargar_web.py --run-id 20261117_090001 --reemplazar
    python scripts/cargar_web.py --sin-informe                     # sin indicadores, hallazgos ni novedades
    python scripts/cargar_web.py --tienda easy                     # carga Easy en su esquema `easy`

La base se crea sola la primera vez (db/schema_local.sql). Se puede borrar data/web.duckdb en
cualquier momento: la próxima carga la rehace completa desde los SQLite del historial.
Hasta 2026-12-10 este script subía las corridas a Supabase (PostgreSQL, db/schema.sql).

Cada corrida se carga en una sola transacción: si algo falla, no queda nada a medias y se puede repetir.
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

import historial
from scrape_homecenter_henkel import COLOMBIA_TZ, DEFAULT_BRANDS, money_text, segment_key, slugify


ROOT = historial.ROOT
WEB_DB = ROOT / "data" / "web.duckdb"
SCHEMA_SQL = ROOT / "db" / "schema_local.sql"
# Cada tienda tiene su propio esquema en la base de la web y su historial SQLite local.
TIENDAS = {
    "homecenter": {
        "schema": "precios",
        "db": historial.DB_PATH,
        "retailer": ("homecenter", "Homecenter", "https://www.homecenter.com.co"),
        "informe": True,
    },
    "easy": {
        "schema": "easy",
        "db": ROOT / "data" / "historial_easy.sqlite",
        "retailer": ("easy", "Easy", "https://www.easy.com.co"),
        "informe": False,  # Easy todavia no tiene informe semanal
    },
}
QUANTITY_SUBTYPES = {"lleva_x_paga_y", "unidad_n_con_descuento", "descuento_por_cantidad"}
VALID_RUN_STATES = ("completa", "con_errores")


# ---------- utilidades ----------

def connect(path: Path = WEB_DB, read_only: bool = False) -> duckdb.DuckDBPyConnection:
    """Conexión a la base de la web. Al escribir, crea los esquemas y vistas que falten."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = duckdb.connect(str(path), read_only=read_only)
    conn.execute("SET TimeZone = 'America/Bogota'")
    if not read_only:
        ddl = SCHEMA_SQL.read_text(encoding="utf-8")
        for tienda in TIENDAS.values():
            conn.execute(ddl.replace("__S__", tienda["schema"]))
    return conn


def clean(value: Any) -> Any:
    """NaN/NaT -> None y tipos de numpy/pandas -> tipos de Python."""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if value is pd.NaT or (not isinstance(value, (str, bytes, list, dict)) and pd.isna(value)):
        return None
    if hasattr(value, "item"):
        return value.item()
    return value


def local_moment(value: Any) -> datetime | None:
    """Fechas del scraper (hora local de Colombia, sin zona) -> datetime con zona."""
    value = clean(value)
    if not value:
        return None
    moment = pd.Timestamp(value).to_pydatetime()
    return moment.replace(tzinfo=COLOMBIA_TZ) if moment.tzinfo is None else moment


def flag(value: Any) -> bool | None:
    value = clean(value)
    return None if value is None else bool(int(value))


def parse_attributes(text: Any) -> dict[str, str]:
    attributes: dict[str, str] = {}
    for part in str(clean(text) or "").split(" | "):
        key, sep, value = part.partition(": ")
        if sep and key.strip():
            attributes[key.strip()] = value.strip()
    return attributes


def _executemany(conn: duckdb.DuckDBPyConnection, query: str, rows: list[tuple]) -> None:
    if rows:
        conn.executemany(query, rows)


def id_map(conn: duckdb.DuckDBPyConnection, query: str, params: tuple) -> dict[Any, int]:
    # Las listas vacías no tienen tipo en DuckDB; sin claves no hay nada que buscar.
    if any(isinstance(p, list) and not p for p in params):
        return {}
    return {key: row_id for key, row_id in conn.execute(query, params).fetchall()}


# ---------- catálogo ----------

def upsert_catalog(conn: duckdb.DuckDBPyConnection, retailer_id: int, rows: pd.DataFrame, update_products: bool) -> dict[str, int]:
    found = rows[rows["encontrado"] == 1]

    brands = {slugify(name): name for name in found["marca"].dropna().unique()}
    _executemany(conn, 
        "INSERT INTO marca (nombre, slug, es_henkel) VALUES (?, ?, ?) ON CONFLICT (slug) DO NOTHING",
        [(name, slug, slug in DEFAULT_BRANDS) for slug, name in brands.items()],
    )
    providers = sorted(found["proveedor"].dropna().unique())
    _executemany(conn, 
        "INSERT INTO proveedor (nombre, es_henkel) VALUES (?, ?) ON CONFLICT (nombre) DO NOTHING",
        [(name, "henkel" in name.lower()) for name in providers],
    )
    segments: dict[str, Counter] = {}
    for name in found["segmento"].dropna():
        segments.setdefault(segment_key(name), Counter())[name] += 1
    _executemany(conn, 
        "INSERT INTO segmento (retailer_id, nombre, clave) VALUES (?, ?, ?) ON CONFLICT (retailer_id, clave) DO NOTHING",
        [(retailer_id, names.most_common(1)[0][0], key) for key, names in segments.items()],
    )

    brand_ids = id_map(conn, "SELECT slug, id FROM marca WHERE list_contains(?::VARCHAR[], slug)", (list(brands),))
    provider_ids = id_map(conn, "SELECT nombre, id FROM proveedor WHERE list_contains(?::VARCHAR[], nombre)", (providers,))
    segment_ids = id_map(conn, "SELECT clave, id FROM segmento WHERE retailer_id = ? AND list_contains(?::VARCHAR[], clave)", (retailer_id, list(segments)))

    # Árbol de categorías: un registro por nivel del breadcrumb, de la raíz hacia abajo.
    paths = {tuple(path.split(" > ")) for path in found["ruta_categoria"].dropna()}
    levels = sorted({parts[:depth] for parts in paths for depth in range(1, len(parts) + 1)}, key=len)
    category_ids: dict[str, int] = {}
    for depth in sorted({len(parts) for parts in levels}):
        batch = [parts for parts in levels if len(parts) == depth]
        _executemany(conn, 
            "INSERT INTO categoria (retailer_id, nombre, padre_id, ruta) VALUES (?, ?, ?, ?) ON CONFLICT (retailer_id, ruta) DO NOTHING",
            [(retailer_id, parts[-1], category_ids.get(" > ".join(parts[:-1])), " > ".join(parts)) for parts in batch],
        )
        category_ids |= id_map(
            conn, "SELECT ruta, id FROM categoria WHERE retailer_id = ? AND list_contains(?::VARCHAR[], ruta)", (retailer_id, [" > ".join(p) for p in batch])
        )

    on_conflict = (
        """DO UPDATE SET sku = EXCLUDED.sku, nombre = EXCLUDED.nombre, marca_id = EXCLUDED.marca_id,
                         proveedor_id = EXCLUDED.proveedor_id, segmento_id = EXCLUDED.segmento_id,
                         categoria_id = EXCLUDED.categoria_id, contenido = EXCLUDED.contenido, url = EXCLUDED.url,
                         atributos = EXCLUDED.atributos, ean = COALESCE(EXCLUDED.ean, producto.ean), actualizado_en = now()"""
        if update_products
        else "DO NOTHING"
    )
    products = []
    for row in found.drop_duplicates("product_id", keep="last").itertuples(index=False):
        products.append(
            (
                retailer_id,
                row.product_id,
                clean(row.sku),
                clean(row.nombre) or f"Producto {row.product_id}",
                brand_ids.get(slugify(row.marca)) if clean(row.marca) else None,
                provider_ids.get(row.proveedor) if clean(row.proveedor) else None,
                segment_ids.get(segment_key(row.segmento)) if clean(row.segmento) else None,
                category_ids.get(row.ruta_categoria) if clean(row.ruta_categoria) else None,
                clean(row.contenido),
                clean(row.url),
                json.dumps(parse_attributes(row.atributos)),
                clean(getattr(row, "ean", None)),
            )
        )
    # Productos sin ficha ni listado: solo se registran si no existen.
    missing = [
        (retailer_id, row.product_id, clean(row.sku), f"Producto {row.product_id}", clean(row.url))
        for row in rows[rows["encontrado"] != 1].drop_duplicates("product_id").itertuples(index=False)
    ]
    _executemany(conn, 
        f"""INSERT INTO producto (retailer_id, id_externo, sku, nombre, marca_id, proveedor_id, segmento_id, categoria_id,
                                  contenido, url, atributos, ean)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (retailer_id, id_externo) {on_conflict}""",
        products,
    )
    _executemany(conn, 
        """INSERT INTO producto (retailer_id, id_externo, sku, nombre, url) VALUES (?, ?, ?, ?, ?)
           ON CONFLICT (retailer_id, id_externo) DO NOTHING""",
        missing,
    )
    return {"segmentos": segment_ids} | {
        "productos": id_map(
            conn, "SELECT id_externo, id FROM producto WHERE retailer_id = ? AND list_contains(?::VARCHAR[], id_externo)", (retailer_id, list(rows["product_id"].unique()))
        )
    }


# ---------- hechos ----------

def promotions(row: Any) -> list[tuple]:
    """Una fila de `capturas` -> promociones (tipo, subtipo, descripcion, precio, pct, cantidad, precio_unitario, desde, hasta, badge)."""
    items: list[tuple] = []
    start, end, badge = local_moment(row.promo_inicio), local_moment(row.promo_fin), clean(row.badge_descuento)
    normal = clean(row.precio_normal)
    if clean(row.descuento_pct) is not None:
        items.append(("precio_internet", None, f"Precio internet {money_text(row.precio_venta)} (antes {money_text(normal)})",
                      clean(row.precio_venta), clean(row.descuento_pct), None, None, start, end, badge))
    if clean(row.descuento_cmr_pct) is not None:
        items.append(("precio_cmr", None, f"Precio con tarjeta CMR {money_text(row.precio_cmr)} (antes {money_text(normal)})",
                      clean(row.precio_cmr), clean(row.descuento_cmr_pct), None, None, start, end, badge))
    if clean(row.promo_adicional):
        kind = clean(row.promo_adicional_tipo) or "otra"
        quantity = clean(row.promo_cantidad_minima)
        items.append(("por_cantidad" if kind in QUANTITY_SUBTYPES else kind, kind if kind in QUANTITY_SUBTYPES else None,
                      row.promo_adicional, None, clean(row.promo_cantidad_descuento_pct),
                      int(quantity) if quantity is not None else None, clean(row.precio_unitario_promo_cantidad), None, None, None))
    for event in str(clean(row.evento) or "").split(" | "):
        if event.strip():
            items.append(("evento", None, event.strip(), None, None, None, None, None, None, None))
    return items


def insert_observations(conn: duckdb.DuckDBPyConnection, run_pk: int, rows: pd.DataFrame, ids: dict[str, dict]) -> tuple[int, int]:
    observations, promos = [], []
    for row in rows.drop_duplicates("product_id", keep="first").itertuples(index=False):
        product_pk = ids["productos"][row.product_id]
        observations.append(
            (
                run_pk, product_pk, local_moment(row.fecha_captura), row.grupo,
                ids["segmentos"].get(segment_key(row.segmento)) if clean(row.segmento) else None,
                clean(row.origen), bool(row.encontrado == 1), row.fuente_datos, clean(row.observacion),
                clean(row.precio_normal), clean(row.precio_venta), clean(row.precio_cmr), clean(row.precio_unidad_medida),
                clean(row.unidad_medida), clean(row.stock_estado) or "no_publicado",
                flag(row.disponible_domicilio), flag(row.disponible_retiro_tienda), flag(row.disponible_compra_tienda),
                clean(row.calificacion), int(row.num_resenas) if clean(row.num_resenas) is not None else None,
            )
        )
        promos.extend((run_pk, product_pk, *promo) for promo in promotions(row))
    _executemany(conn, 
        """INSERT INTO observacion (corrida_id, producto_id, capturado_en, grupo, segmento_id, origen, encontrado, fuente_datos,
                                    observacion, precio_normal, precio_venta, precio_cmr, precio_unidad, unidad_medida, stock_estado,
                                    disponible_domicilio, disponible_retiro_tienda, disponible_compra_tienda, calificacion, num_resenas)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        observations,
    )
    _executemany(conn, 
        """INSERT INTO promocion (corrida_id, producto_id, tipo, subtipo, descripcion, precio_promocional, descuento_pct,
                                  cantidad_minima, precio_unitario, vigente_desde, vigente_hasta, badge)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        promos,
    )
    return len(observations), len(promos)


# ---------- informe ----------

def insert_report(conn: duckdb.DuckDBPyConnection, sqlite_path: Path, run: dict[str, Any], run_pk: int, retailer_id: int) -> str:
    import informe_semanal  # se importa aquí: solo hace falta si se carga el informe

    day = date.fromisoformat(run["inicio"][:10])
    report = informe_semanal.build_report(sqlite_path, day)
    if report.detail.empty or str(report.detail["run_id"].iloc[0]) != run["run_id"]:
        return "sin informe (hay otra corrida más reciente ese mismo día)"

    previous_pk = conn.execute("SELECT corrida_anterior_id FROM v_corrida WHERE id = ?", (run_pk,)).fetchone()
    month_pk = conn.execute(
        """SELECT id FROM corrida
           WHERE retailer_id = ? AND publicada AND list_contains(?::VARCHAR[], estado)
             AND fecha BETWEEN ? AND ?
           ORDER BY inicio DESC LIMIT 1""",
        (retailer_id, list(VALID_RUN_STATES), day - timedelta(days=36), day - timedelta(days=28)),
    ).fetchone()
    kpi = report.kpi_table
    keys = ["indicador", "hoy", "anterior", "cambio", "hace_4_semanas", "cambio_4_semanas"]
    indicators = {
        "etiqueta_anterior": str(kpi.columns[2]),
        "filas": [{key: clean(value) for key, value in zip(keys, values)} for values in kpi.itertuples(index=False)],
    }
    report_pk = conn.execute(
        """INSERT INTO informe (corrida_id, corrida_anterior_id, corrida_4_semanas_id, asunto, subtitulo, indicadores)
           VALUES (?, ?, ?, ?, ?, ?) RETURNING id""",
        (run_pk, previous_pk[0] if previous_pk else None, month_pk[0] if month_pk else None, report.subject, report.subtitle, json.dumps(indicators)),
    ).fetchone()[0]

    findings = [("Alerta", text) for text in report.warnings] + list(report.insights)
    _executemany(conn, 
        "INSERT INTO informe_hallazgo (informe_id, orden, tema, texto) VALUES (?, ?, ?, ?)",
        [(report_pk, order, topic, text) for order, (topic, text) in enumerate(findings, start=1)],
    )

    novelties = pd.concat(
        [report.novelties_table.assign(grupo="Henkel"), report.competition_novelties.assign(grupo="Competencia")], ignore_index=True
    )
    product_ids = id_map(
        conn, "SELECT id_externo, id FROM producto WHERE retailer_id = ? AND list_contains(?::VARCHAR[], id_externo)",
        (retailer_id, [str(value) for value in novelties["product_id"].dropna().unique()]),
    )
    values, skipped = [], 0
    for item in novelties.itertuples(index=False):
        product_pk = product_ids.get(str(item.product_id))
        if product_pk is None:
            skipped += 1
            continue
        values.append((report_pk, product_pk, item.grupo, item.tipo, clean(item.antes), clean(item.ahora), clean(item.variacion_pct), clean(item.detalle) or None))
    _executemany(conn, 
        """INSERT INTO novedad (informe_id, producto_id, grupo, tipo, antes, ahora, variacion_pct, detalle)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        values,
    )
    note = f", {skipped} novedades sin producto en la base" if skipped else ""
    return f"informe: {len(findings)} hallazgos, {len(values)} novedades{note}"


# ---------- corrida ----------

def load_run(conn: duckdb.DuckDBPyConnection, sqlite_conn: sqlite3.Connection, sqlite_path: Path, run: dict[str, Any],
             replace: bool, with_report: bool, retailer: tuple[str, str, str]) -> str:
    conn.begin()
    try:
        summary = _load_run(conn, sqlite_conn, sqlite_path, run, replace, with_report, retailer)
    except BaseException:
        conn.rollback()
        raise
    conn.commit()
    return summary


def _load_run(conn: duckdb.DuckDBPyConnection, sqlite_conn: sqlite3.Connection, sqlite_path: Path, run: dict[str, Any],
              replace: bool, with_report: bool, retailer: tuple[str, str, str]) -> str:
    retailer_id = conn.execute(
        """INSERT INTO retailer (codigo, nombre, sitio_url) VALUES (?, ?, ?)
           ON CONFLICT (codigo) DO UPDATE SET nombre = EXCLUDED.nombre RETURNING id""",
        retailer,
    ).fetchone()[0]
    existing = conn.execute("SELECT id FROM corrida WHERE run_id = ?", (run["run_id"],)).fetchone()
    if existing and not replace:
        return "ya estaba en la base"

    rows = pd.read_sql_query(
        "SELECT * FROM capturas WHERE run_id = ?", sqlite_conn, params=(run["run_id"],), dtype={"product_id": str, "sku": str}
    )
    newest = conn.execute(
        "SELECT max(inicio) FROM corrida WHERE retailer_id = ? AND run_id <> ?", (retailer_id, run["run_id"])
    ).fetchone()[0]
    started = local_moment(run["inicio"])
    publish = run["estado"] in VALID_RUN_STATES and not rows.empty
    values = (
        retailer_id, started.date(), started, local_moment(run["fin"]), run["estado"],
        bool(run["productos_competencia"]), run["productos_henkel"], run["productos_competencia"],
        run["fichas_sin_datos"], run["fichas_desde_listado"], run["detalle"], publish, run["run_id"],
    )
    if existing:
        # Se conserva el id de la corrida: otros informes pueden apuntar a ella como captura anterior.
        run_pk = existing[0]
        # Sin claves foráneas en DuckDB: el borrado en cascada de PostgreSQL se hace en orden.
        informes = "SELECT id FROM informe WHERE corrida_id = ?"
        conn.execute(f"DELETE FROM novedad WHERE informe_id IN ({informes})", (run_pk,))
        conn.execute(f"DELETE FROM informe_hallazgo WHERE informe_id IN ({informes})", (run_pk,))
        conn.execute("DELETE FROM informe WHERE corrida_id = ?", (run_pk,))
        conn.execute("DELETE FROM promocion WHERE corrida_id = ?", (run_pk,))
        conn.execute("DELETE FROM observacion WHERE corrida_id = ?", (run_pk,))
        conn.execute(
            """UPDATE corrida SET retailer_id = ?, fecha = ?, inicio = ?, fin = ?, estado = ?, incluye_competencia = ?,
                                  productos_henkel = ?, productos_competencia = ?, fichas_sin_datos = ?,
                                  fichas_desde_listado = ?, detalle = ?, publicada = ?
               WHERE run_id = ?""",
            values,
        )
    else:
        run_pk = conn.execute(
            """INSERT INTO corrida (retailer_id, fecha, inicio, fin, estado, incluye_competencia, productos_henkel,
                                    productos_competencia, fichas_sin_datos, fichas_desde_listado, detalle, publicada, run_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id""",
            values,
        ).fetchone()[0]
    if rows.empty:
        return f"corrida {run['estado']} sin productos"

    ids = upsert_catalog(conn, retailer_id, rows, update_products=newest is None or started >= newest)
    observations, promos = insert_observations(conn, run_pk, rows, ids)
    summary = f"{observations} observaciones, {promos} promociones"
    if with_report and publish:
        summary += "; " + insert_report(conn, sqlite_path, run, run_pk, retailer_id)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Carga las corridas del historial SQLite en la base local de la web (data/web.duckdb).")
    parser.add_argument("--tienda", choices=sorted(TIENDAS), default="homecenter", help="Tienda a cargar (cada una tiene su esquema).")
    parser.add_argument("--db", default=None, help="Base SQLite del historial. Por defecto, la de la tienda.")
    parser.add_argument("--run-id", default=None, help="Solo esta corrida. Por defecto, todas las que falten en la base.")
    parser.add_argument("--reemplazar", action="store_true", help="Si la corrida ya está en la base, la borra y la vuelve a cargar.")
    parser.add_argument("--sin-informe", action="store_true", help="No carga indicadores, hallazgos ni novedades del informe.")
    args = parser.parse_args()

    tienda = TIENDAS[args.tienda]
    sqlite_path = Path(args.db) if args.db else tienda["db"]
    if not sqlite_path.exists():
        raise SystemExit(f"No existe {sqlite_path}: todavía no hay capturas de {args.tienda}.")
    with_report = tienda["informe"] and not args.sin_informe
    with closing(sqlite3.connect(sqlite_path)) as sqlite_conn, closing(connect()) as conn:
        conn.execute(f"SET search_path = '{tienda['schema']}'")
        sqlite_conn.row_factory = sqlite3.Row
        query = "SELECT * FROM corridas" + (" WHERE run_id = ?" if args.run_id else "") + " ORDER BY inicio"
        runs = [dict(row) for row in sqlite_conn.execute(query, (args.run_id,) if args.run_id else ())]
        if args.run_id and not runs:
            raise SystemExit(f"La corrida {args.run_id} no está en {sqlite_path}.")
        loaded = {row[0] for row in conn.execute("SELECT run_id FROM corrida").fetchall()}
        pending = runs if args.reemplazar else [run for run in runs if run["run_id"] not in loaded]
        if not pending:
            print("La base web ya tiene todas las corridas.")
            return
        sqlite_conn.row_factory = None
        for run in pending:
            print(f"Corrida {run['run_id']} ({run['estado']}): ", end="", flush=True)
            print(load_run(conn, sqlite_conn, sqlite_path, run, args.reemplazar, with_report, tienda["retailer"]), flush=True)


if __name__ == "__main__":
    sys.exit(main())
