"""Captura semanal de precios en Easy (easy.com.co): productos Henkel y su competencia por categoría.

Easy está hecho en VTEX y publica una API de catálogo con datos estructurados (precio, precio de lista, existencias,
EAN, categoría y especificaciones), así que no hace falta abrir cada ficha.

Qué se captura:
    1. Productos Henkel: búsqueda por marca (Loctite, Pattex, Sista, Ceresit, Tangit), filtrando la marca exacta.
    2. Competencia: todos los productos de las categorías donde hay algún producto Henkel. Las categorías se recorren
       por su ruta (/products/search/<categoria>/<sub>/...), sin los filtros `fq` que prohíbe el robots.txt de Easy.

Cada corrida se guarda en data/historial_easy.sqlite con las mismas columnas que la captura de Homecenter (más `ean`).

Uso (desde la carpeta del proyecto):
    python scripts/scrape_easy.py                 # captura y guarda en la base
    python scripts/scrape_easy.py --excel         # además escribe data/precios_easy/precios_easy_<run-id>.xlsx
    python scripts/scrape_easy.py --limite 5      # prueba rápida; no guarda
"""

from __future__ import annotations

import argparse
import re
import time
import unicodedata
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

import historial
from scrape_homecenter_henkel import (
    CAPTURE_COLUMNS,
    DEFAULT_BRANDS,
    HEADERS,
    PAUSE_SECONDS,
    WEEKDAYS,
    add_price_variation,
    build_summary,
    extra_promo_fields,
    pct_off,
    promo_summary,
    slugify,
)


API = "https://www.easy.com.co/api/catalog_system/pub/products/search"
PAGE = 50                 # maximo de la API por pagina
MAX_OFFSET = 2500         # la API no pagina mas alla de este indice
DB_PATH = historial.ROOT / "data" / "historial_easy.sqlite"
PRICES_DIR = historial.ROOT / "data" / "precios_easy"
COLUMNS = CAPTURE_COLUMNS + ["ean"]
# Easy a veces publica un "precio de lista" apenas mayor que el de venta ($20.000 vs $19.900): no es una oferta real.
MIN_DESCUENTO_PCT = 1.0
# Categorias donde Easy clasifica algun producto Henkel pero que no son competencia (herramientas, molduras).
# Los productos Henkel que esten ahi si se capturan; solo no se usa la categoria para traer competencia.
EXCLUIR_DE_COMPETENCIA = {
    "herramientas/herramientas-electricas-e-inalambricas/pistolas-para-pintar",
    "puertas-y-ventanas/perfiles-y-molduras/esquineros",
}

# Contenido -> cantidad en la unidad base (ml, g, unidad, metro), para el precio por unidad de medida.
UNIT_FACTORS = {
    "ml": ("MILILITRO", 1), "cc": ("MILILITRO", 1), "cm3": ("MILILITRO", 1),
    "l": ("MILILITRO", 1000), "lt": ("MILILITRO", 1000), "lts": ("MILILITRO", 1000), "litro": ("MILILITRO", 1000), "litros": ("MILILITRO", 1000),
    "gal": ("MILILITRO", 3785.41), "galon": ("MILILITRO", 3785.41), "galones": ("MILILITRO", 3785.41),
    "g": ("GRAMO", 1), "gr": ("GRAMO", 1), "grs": ("GRAMO", 1), "gramo": ("GRAMO", 1), "gramos": ("GRAMO", 1),
    "kg": ("GRAMO", 1000), "kgs": ("GRAMO", 1000), "kilo": ("GRAMO", 1000), "kilos": ("GRAMO", 1000),
    "m": ("METRO", 1), "mt": ("METRO", 1), "mts": ("METRO", 1), "metro": ("METRO", 1), "metros": ("METRO", 1),
    "und": ("UNIDAD", 1), "unidad": ("UNIDAD", 1), "unidades": ("UNIDAD", 1), "un": ("UNIDAD", 1),
}
QUANTITY_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)(?:\s*/\s*(\d+))?\s*(" + "|".join(sorted(UNIT_FACTORS, key=len, reverse=True)) + r")\b"
)


def build_session() -> requests.Session:
    retry = Retry(total=3, backoff_factor=2, status_forcelist=(429, 500, 502, 503, 504), allowed_methods=frozenset({"GET"}))
    session = requests.Session()
    session.headers.update({**HEADERS, "Accept": "application/json"})
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def search(session: requests.Session, path: str = "", params: dict[str, str] | None = None, limit: int = 0) -> list[dict[str, Any]]:
    """Recorre todas las paginas de una busqueda de la API de catalogo."""
    items: list[dict[str, Any]] = []
    offset = 0
    while offset < MAX_OFFSET:
        response = session.get(f"{API}{path}", params={**(params or {}), "_from": offset, "_to": offset + PAGE - 1}, timeout=30)
        if response.status_code == 206 or response.ok:
            page = response.json()
        else:
            response.raise_for_status()
        items.extend(page)
        time.sleep(PAUSE_SECONDS)
        total = int((response.headers.get("resources") or "0/0").split("/")[-1] or 0)
        offset += PAGE
        if not page or offset >= total or (limit and len(items) >= limit):
            break
    return items


def category_path(categories: list[str]) -> str:
    """'/Pinturas/Adhesivos y Sellantes/Siliconas y Selladores/' -> 'pinturas/adhesivos-y-sellantes/siliconas-y-selladores'."""
    return "/".join(slugify(part) for part in categories[0].strip("/").split("/"))


def spec(product: dict[str, Any], name: str) -> str | None:
    values = product.get(name)
    return ", ".join(str(v) for v in values) if isinstance(values, list) and values else None


def unit_price(price: float | None, *texts: str | None) -> tuple[float | None, str | None]:
    """Precio por ml, g, unidad o metro a partir del contenido (o del nombre si el contenido no lo dice)."""
    if not price:
        return None, None
    for text in texts:
        if not text:
            continue
        # Sin tildes y en minusculas, conservando el punto o la coma decimal ("25.0 ml", "2,5 kg").
        normalized = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
        match = QUANTITY_RE.search(normalized)
        if match:
            amount = float(match.group(1).replace(",", "."))
            if match.group(2):
                amount /= float(match.group(2))
            unit, factor = UNIT_FACTORS[match.group(3)]
            quantity = amount * factor
            if quantity > 0:
                return round(price / quantity, 2), unit
    return None, None


def product_row(product: dict[str, Any], base: dict[str, Any], brand_slugs: set[str]) -> dict[str, Any]:
    item = product["items"][0]
    seller = next((s for s in item.get("sellers") or [] if s.get("sellerDefault")), (item.get("sellers") or [{}])[0])
    offer = seller.get("commertialOffer") or {}
    price = offer.get("Price") or None
    list_price = offer.get("ListPrice") or None
    normal = max(p for p in (price, list_price) if p) if (price or list_price) else None
    available = bool(offer.get("IsAvailable")) and (offer.get("AvailableQuantity") or 0) > 0
    categories = [c.strip("/").split("/") for c in product.get("categories") or []]
    path = categories[0] if categories else []
    contenido = spec(product, "Contenido")
    per_unit, unit = unit_price(price, contenido, product.get("productName"))
    descuento = pct_off(normal, price)
    if descuento is not None and descuento < MIN_DESCUENTO_PCT:
        descuento, normal = None, price
    teasers = [t.get("Name") or t.get("name") for t in (offer.get("Teasers") or []) + (offer.get("PromotionTeasers") or [])]
    teasers = [t for t in teasers if t]
    attributes = [f"{name}: {', '.join(map(str, product.get(name) or []))}" for name in product.get("allSpecifications") or []
                  if name not in ("Vendido por",) and product.get(name)]
    brand = (product.get("brand") or "").strip()
    is_henkel = slugify(brand) in brand_slugs or "henkel" in brand.lower()
    row = {
        **base,
        "retailer": "Easy",
        "grupo": "Henkel" if is_henkel else "Competencia",
        "marca": brand.title() if brand.isupper() else brand,
        "proveedor": seller.get("sellerName"),
        "segmento": path[-1] if path else None,
        "categoria": path[-1] if path else None,
        "ruta_categoria": " > ".join(path) or None,
        "product_id": str(product.get("productId")),
        "sku": str(item.get("itemId")),
        "ean": item.get("ean") or None,
        "nombre": product.get("productName"),
        "contenido": contenido,
        "url": product.get("link"),
        "encontrado": True,
        "fuente_datos": "ficha_producto",
        "precio_normal": normal,
        "precio_venta": price,
        "precio_cmr": None,
        "precio_minimo": price,
        "descuento_pct": descuento,
        "ahorro_valor": round(normal - price, 2) if descuento else None,
        "descuento_cmr_pct": None,
        "promo_tipo": "descuento_internet" if descuento else "sin_descuento",
        "precio_unidad_medida": per_unit,
        "unidad_medida": unit,
        "tipos_precio": "|".join(k for k, v in (("NORMAL", list_price), ("INTERNET", price)) if v),
        "stock_estado": "disponible" if available else "agotado",
        "atributos": " | ".join(attributes) or None,
        "observacion": None,
        **extra_promo_fields(" | ".join(teasers) or None, price),
    }
    row["tiene_promocion"], row["promo_descripcion"] = promo_summary(row)
    return row


def capture(run_id: str, brands: list[str] | None = None, limit: int = 0, competition: bool = True) -> pd.DataFrame:
    brand_slugs = {slugify(b) for b in (brands or DEFAULT_BRANDS)}
    session = build_session()
    products: dict[str, tuple[dict[str, Any], str]] = {}

    for brand in sorted(brand_slugs):
        found = [p for p in search(session, params={"ft": brand}, limit=limit) if slugify(p.get("brand") or "") == brand]
        print(f"Marca {brand}: {len(found)} productos", flush=True)
        for product in found[: limit or None]:
            products.setdefault(str(product["productId"]), (product, f"marca:{brand}"))

    if competition:
        paths = sorted({category_path(p["categories"]) for p, _ in products.values() if p.get("categories")} - EXCLUIR_DE_COMPETENCIA)
        for path in paths:
            try:
                found = search(session, path=f"/{path}", limit=limit)
            except requests.RequestException as exc:
                print(f"ERROR leyendo categoria {path}: {type(exc).__name__}: {exc}", flush=True)
                continue
            added = 0
            for product in found[: limit or None]:
                if str(product["productId"]) not in products:
                    products[str(product["productId"])] = (product, f"categoria:{path}")
                    added += 1
            print(f"Categoria {path}: {len(found)} productos, {added} nuevos", flush=True)

    now = datetime.now()
    base = {"run_id": run_id, "fecha": now.date().isoformat(), "dia_semana": WEEKDAYS[now.weekday()], "fecha_captura": now.isoformat(timespec="seconds")}
    rows = []
    for product, origin in products.values():
        if not product.get("items"):
            continue
        rows.append({**product_row(product, base, brand_slugs), "origen": origin})
    df = pd.DataFrame(rows).reindex(columns=COLUMNS)
    henkel = int((df["grupo"] == "Henkel").sum()) if not df.empty else 0
    print(f"Productos capturados: {len(df)} ({henkel} Henkel, {len(df) - henkel} competencia)", flush=True)
    return df


def main() -> None:
    parser = argparse.ArgumentParser(description="Captura precios de productos Henkel y su competencia en Easy (API de catálogo VTEX).")
    parser.add_argument("--marcas", default=",".join(DEFAULT_BRANDS), help="Marcas Henkel separadas por coma.")
    parser.add_argument("--limite", type=int, default=0, help="Máximo de productos por marca y por categoría; 0 = todos. Con límite no se guarda.")
    parser.add_argument("--run-id", default=datetime.now().strftime("%Y%m%d_%H%M%S"), help="Identificador de la captura.")
    parser.add_argument("--db", default=str(DB_PATH), help="Base SQLite del historial de Easy.")
    parser.add_argument("--sin-competencia", action="store_true", help="Captura solo los productos Henkel.")
    parser.add_argument("--excel", nargs="?", const="", default=None, help="Escribe el Excel de precios (por defecto en data/precios_easy/).")
    args = parser.parse_args()

    save = not args.limite
    started = datetime.now()
    try:
        df = capture(args.run_id, args.marcas.split(","), args.limite, competition=not args.sin_competencia)
        if df.empty:
            raise RuntimeError("La API de Easy no devolvió productos.")
    except Exception as exc:
        if save:
            with closing(historial.connect(Path(args.db))) as conn:
                historial.register_run(conn, args.run_id, started, None, "fallida", f"{type(exc).__name__}: {exc}")
        raise

    with closing(historial.connect(Path(args.db))) as conn:
        previous = historial.load_run(conn)
        df = add_price_variation(df, previous)
        if save:
            historial.save_capture(conn, df)
            historial.register_run(conn, args.run_id, started, df, "completa")
    print(f"Captura guardada en {args.db}" if save else "Captura NO guardada (prueba con --limite).")
    if args.excel is not None:
        out = Path(args.excel) if args.excel else PRICES_DIR / f"precios_easy_{args.run_id}.xlsx"
        print(f"Excel de precios: {historial.write_prices_excel(df, out)}")
    summary = build_summary(df)
    if not summary.empty:
        print(summary.to_string(index=False))


if __name__ == "__main__":
    main()
