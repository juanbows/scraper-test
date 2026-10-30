from __future__ import annotations

import argparse
import json
import math
import re
import time
import unicodedata
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

import historial


BASE_URL = "https://www.homecenter.com.co/homecenter-co"
BRAND_PAGE_URL = BASE_URL + "/brand/{slug}/?currentpage={page}"
PRODUCT_URL = BASE_URL + "/product/{product_id}/"
CATEGORY_URL = BASE_URL + "/category/{category_id}/{slug}/"
SEGMENT_URL = BASE_URL + "/category/{category_id}/{slug}/?f.product.attribute.Tipo={tipo}&currentpage={page}"
TIPO_FACET = "product.attribute.Tipo"
TIPO_FACET_RE = re.compile(r"f\.product\.attribute\.Tipo=([^&]+)")
HIDDEN_ATTRIBUTES = {"Características", "Disponible en"}

# Marcas Henkel con pagina de marca en Homecenter (sitemap soco-browse-page-brand-sitemap.xml).
DEFAULT_BRANDS = ("loctite", "pattex", "sista", "ceresit", "tangit")
MAX_LISTING_PAGES = 30
PAUSE_SECONDS = 1.0
COLOMBIA_TZ = timezone(timedelta(hours=-5))
WEEKDAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/125.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "es-CO,es;q=0.9,en;q=0.8",
}

NEXT_DATA_RE = re.compile(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.S)

SHIPPING_COLUMNS = {
    "homeDelivery": "disponible_domicilio",
    "pickupInStore": "disponible_retiro_tienda",
    "buyAtStore": "disponible_compra_tienda",
}

CAPTURE_COLUMNS = [
    "run_id",
    "fecha",
    "dia_semana",
    "fecha_captura",
    "retailer",
    "grupo",
    "marca",
    "proveedor",
    "segmento",
    "categoria",
    "ruta_categoria",
    "product_id",
    "sku",
    "nombre",
    "contenido",
    "url",
    "encontrado",
    "fuente_datos",
    "precio_normal",
    "precio_venta",
    "precio_cmr",
    "precio_minimo",
    "tiene_promocion",
    "promo_descripcion",
    "promo_tipo",
    "descuento_pct",
    "ahorro_valor",
    "descuento_cmr_pct",
    "badge_descuento",
    "promo_inicio",
    "promo_fin",
    "evento",
    "promo_adicional",
    "promo_adicional_tipo",
    "promo_cantidad_minima",
    "promo_cantidad_descuento_pct",
    "precio_unitario_promo_cantidad",
    "precio_unidad_medida",
    "unidad_medida",
    "tipos_precio",
    "fecha_captura_anterior",
    "precio_normal_anterior",
    "precio_venta_anterior",
    "variacion_precio_normal_pct",
    "variacion_precio_venta_pct",
    "stock_estado",
    *SHIPPING_COLUMNS.values(),
    "calificacion",
    "num_resenas",
    "atributos",
    "origen",
    "observacion",
]


ORDINALS = {"segund": 2, "tercer": 3, "cuart": 4, "quint": 5, "sext": 6}
TAKE_PAY_RE = re.compile(r"lleva\w*\s+(\d+)\D{0,20}?paga\w*\s+(\d+)")
X_FOR_Y_RE = re.compile(r"\b(\d+)\s*x\s*(\d+)\b")
NTH_UNIT_RE = re.compile(
    r"\b(\d+|segund|tercer|cuart|quint|sext)[a-z]*\s+(?:unidad\s+)?(?:[a-z]+\s+){0,3}?(?:al\s+(\d+)\s*%|a\s+mitad\s+de\s+precio)"
)
QUANTITY_PCT_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*%\D{0,40}?(\d+)\s*(?:unidades|unidad|und|uds)")
MIN_PURCHASE_RE = re.compile(r"compras?\s+(?:superiores|mayores)\s+a")


def strip_accents(value: str) -> str:
    value = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in value if not unicodedata.combining(ch))


def slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", strip_accents(value).strip().lower()).strip("-")


def segment_key(value: str | None) -> str:
    """Homecenter escribe el mismo Tipo con y sin tildes o en plural ("Adhesivos epóxico" / "adhesivos epoxicos")."""
    words = re.sub(r"[^a-z0-9 ]+", " ", strip_accents(value or "").lower()).split()
    return " ".join(word[:-1] if len(word) > 3 and word.endswith("s") else word for word in words)


def listing_tipo(item: dict[str, Any]) -> str | None:
    return next((h.get("value") for h in item.get("highlights") or [] if h.get("key") == "Tipo"), None)


def henkel_group(row: dict[str, Any], brand_slugs: set[str]) -> str:
    is_henkel = slugify(str(row.get("marca") or "")) in brand_slugs or "henkel" in str(row.get("proveedor") or "").lower()
    return "Henkel" if is_henkel else "Competencia"


def join_unique(*values: str | None) -> str | None:
    parts: list[str] = []
    for value in values:
        for part in str(value or "").split(" | "):
            if part.strip() and part.strip() not in parts:
                parts.append(part.strip())
    return " | ".join(parts) or None


def to_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def build_session() -> requests.Session:
    retry = Retry(
        total=3,
        backoff_factor=2,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
    )
    session = requests.Session()
    session.headers.update(HEADERS)
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def fetch_next_data(session: requests.Session, url: str) -> tuple[dict[str, Any], str]:
    response = session.get(url, timeout=20)
    response.raise_for_status()
    match = NEXT_DATA_RE.search(response.text)
    if not match:
        raise ValueError(f"La pagina no trae __NEXT_DATA__: {response.url}")
    return json.loads(match.group(1)), response.url


def parse_cop(value: Any) -> float | None:
    """Formato colombiano: punto de miles y coma decimal ("22.900", "4.180,00")."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    digits = re.sub(r"[^\d.,]", "", str(value))
    if not digits:
        return None
    try:
        return float(digits.replace(".", "").replace(",", "."))
    except ValueError:
        return None


def price_value(entry: dict[str, Any]) -> float | None:
    raw = entry.get("priceWithoutFormatting")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    return parse_cop(entry.get("price"))


def pct_off(normal: float | None, price: float | None) -> float | None:
    if not normal or price is None or price >= normal:
        return None
    return round((normal - price) / normal * 100, 2)


def price_fields(price_list: list[dict[str, Any]] | None) -> dict[str, Any]:
    by_type = {str(entry.get("type", "")).upper(): entry for entry in price_list or []}
    internet = price_value(by_type["INTERNET"]) if "INTERNET" in by_type else None
    normal = price_value(by_type["NORMAL"]) if "NORMAL" in by_type else None
    cmr = price_value(by_type["CMR"]) if "CMR" in by_type else None
    unit_entry = by_type.get("M2")

    venta = internet if internet is not None else normal
    descuento_pct = pct_off(normal, venta)
    descuento_cmr_pct = pct_off(normal, cmr)
    candidates = [price for price in (venta, cmr) if price is not None]

    if descuento_pct and descuento_cmr_pct:
        promo_tipo = "descuento_internet_y_cmr"
    elif descuento_pct:
        promo_tipo = "descuento_internet"
    elif descuento_cmr_pct:
        promo_tipo = "descuento_cmr"
    else:
        promo_tipo = "sin_descuento"

    return {
        "precio_venta": venta,
        "precio_normal": normal,
        "precio_cmr": cmr,
        "precio_minimo": min(candidates) if candidates else None,
        "descuento_pct": descuento_pct,
        "ahorro_valor": normal - venta if descuento_pct else None,
        "descuento_cmr_pct": descuento_cmr_pct,
        "precio_unidad_medida": price_value(unit_entry) if unit_entry else None,
        "unidad_medida": unit_entry.get("unit") if unit_entry else None,
        "tipos_precio": "|".join(by_type) or None,
        "promo_tipo": promo_tipo,
    }


def extra_promo_fields(text: str | None, precio_venta: float | None) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "promo_adicional": text.strip() if text and text.strip() else None,
        "promo_adicional_tipo": None,
        "promo_cantidad_minima": None,
        "promo_cantidad_descuento_pct": None,
        "precio_unitario_promo_cantidad": None,
    }
    if not fields["promo_adicional"]:
        return fields

    normalized = strip_accents(fields["promo_adicional"]).lower()
    quantity: int | None = None
    pct: float | None = None
    if match := TAKE_PAY_RE.search(normalized) or X_FOR_Y_RE.search(normalized):
        take, pay = int(match.group(1)), int(match.group(2))
        if take > pay > 0:
            fields["promo_adicional_tipo"] = "lleva_x_paga_y"
            quantity, pct = take, (take - pay) / take * 100
    if fields["promo_adicional_tipo"] is None and (match := NTH_UNIT_RE.search(normalized)):
        nth = ORDINALS.get(match.group(1)) or int(match.group(1))
        if nth > 1:
            fields["promo_adicional_tipo"] = "unidad_n_con_descuento"
            quantity, pct = nth, float(match.group(2) or 50) / nth
    if fields["promo_adicional_tipo"] is None and (match := QUANTITY_PCT_RE.search(normalized)):
        fields["promo_adicional_tipo"] = "descuento_por_cantidad"
        quantity, pct = int(match.group(2)), float(match.group(1).replace(",", "."))
    if fields["promo_adicional_tipo"] is None:
        fields["promo_adicional_tipo"] = "por_monto_compra" if MIN_PURCHASE_RE.search(normalized) else "otra"

    if quantity is not None and pct is not None:
        fields["promo_cantidad_minima"] = quantity
        fields["promo_cantidad_descuento_pct"] = round(pct, 2)
        if precio_venta:
            fields["precio_unitario_promo_cantidad"] = round(precio_venta * (1 - pct / 100), 2)
    return fields


def stock_fields(availability: list[dict[str, Any]] | None) -> dict[str, Any]:
    flags: dict[str, bool | None] = {col: None for col in SHIPPING_COLUMNS.values()}
    values: list[bool] = []
    for entry in availability or []:
        has_stock = bool(entry.get("hasStock"))
        values.append(has_stock)
        column = SHIPPING_COLUMNS.get(entry.get("shippingType"))
        if column:
            flags[column] = has_stock
    if not values:
        estado = "no_publicado"
    else:
        estado = "disponible" if any(values) else "agotado"
    return {"stock_estado": estado, **flags}


def to_local(value: Any) -> str | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return str(value)
    return moment.astimezone(COLOMBIA_TZ).strftime("%Y-%m-%d %H:%M")


def listing_fields(item: dict[str, Any]) -> dict[str, Any]:
    badges = {badge.get("type"): badge.get("value") for badge in item.get("badges") or []}
    events = [event.get("description") for event in item.get("events") or [] if event.get("description")]
    reviews = to_float(item.get("totalReviews"))
    prices = price_fields(item.get("prices"))
    return {
        "product_id": str(item.get("productId", "")),
        "sku": str(item.get("skuId") or item.get("productId", "")),
        "nombre": item.get("displayName"),
        "marca": item.get("brand"),
        "segmento": listing_tipo(item),
        **prices,
        "badge_descuento": badges.get("DISCOUNT"),
        "evento": join_unique(*events),
        **extra_promo_fields((item.get("multiPurposeIcon") or {}).get("description"), prices["precio_venta"]),
        **stock_fields(None),
        "calificacion": to_float(item.get("rating")),
        "num_resenas": int(reviews) if reviews is not None else None,
    }


def parse_product_page(data: dict[str, Any], final_url: str) -> dict[str, Any]:
    product = data["props"]["pageProps"]["productProps"]["result"]
    variants = product.get("variants") or []
    wanted_id = str(product.get("currentVariant") or product.get("primaryVariantId") or "")
    variant = next((v for v in variants if str(v.get("id")) == wanted_id), variants[0] if variants else {})
    badges = variant.get("badges") or {}
    expiration = badges.get("priceExpirationBadge") or {}

    breadcrumbs = list(product.get("breadcrumbs") or [])
    if breadcrumbs and breadcrumbs[-1].get("name") == product.get("name"):
        breadcrumbs = breadcrumbs[:-1]
    crumbs = [crumb.get("name", "") for crumb in breadcrumbs]
    # La competencia se busca un nivel arriba de la categoria del producto (p. ej. "Siliconas, Adhesivos y
    # Selladores" en vez de "Adhesivos") para incluir subcategorias hermanas del mismo segmento.
    search_category = None
    if breadcrumbs:
        parent = breadcrumbs[-2] if len(breadcrumbs) >= 2 and not breadcrumbs[-2].get("isRootCategory") else breadcrumbs[-1]
        search_category = (parent.get("categoryId"), parent.get("name"))
    prices = price_fields(variant.get("price"))

    attributes: dict[str, tuple[str | None, str]] = {}
    for attribute in (variant.get("attributes") or []) + (product.get("attributes") or []):
        name = attribute.get("name")
        values = [str(value).strip() for value in attribute.get("values") or [] if str(value).strip()]
        if name and values and name not in attributes:
            attributes[name] = (attribute.get("group"), ", ".join(values))
    visible = [
        f"{name}: {value}"
        for name, (group, value) in attributes.items()
        if group == "AttributesSortedMap" and name not in HIDDEN_ATTRIBUTES
    ]

    return {
        "product_id": str(product.get("id", "")),
        "sku": str(variant.get("id") or product.get("id", "")),
        "nombre": product.get("name"),
        "marca": product.get("brandName"),
        "proveedor": (attributes.get("provider_name") or (None, None))[1],
        "segmento": (attributes.get("Tipo") or (None, None))[1],
        "contenido": (attributes.get("Contenido") or (None, None))[1],
        "atributos": " | ".join(visible) or None,
        "categoria": crumbs[-1] if crumbs else None,
        "ruta_categoria": " > ".join(crumbs) or None,
        "_categoria_busqueda": search_category,
        "url": final_url,
        **prices,
        "badge_descuento": (badges.get("discountBadge") or {}).get("value"),
        "evento": (badges.get("eventBadge") or {}).get("name"),
        "promo_inicio": to_local(expiration.get("startDate")),
        "promo_fin": to_local(expiration.get("endDate")),
        **extra_promo_fields((badges.get("multiPurposeBadge") or {}).get("name"), prices["precio_venta"]),
        **stock_fields(variant.get("availability")),
    }


def crawl_listing(session: requests.Session, url_for_page: Callable[[int], str]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    page, total_pages = 1, 1
    while page <= min(total_pages, MAX_LISTING_PAGES):
        data, _ = fetch_next_data(session, url_for_page(page))
        search = data["props"]["pageProps"]["searchProps"]["searchData"]
        pagination = search.get("pagination") or {}
        per_page = int(pagination.get("perPage") or 40)
        total_pages = max(1, math.ceil(int(pagination.get("count") or 0) / per_page))
        results = search.get("results") or []
        items.extend(results)
        if not results:
            break
        page += 1
        time.sleep(PAUSE_SECONDS)
    return items


def discover_brand(session: requests.Session, slug: str, brand_slugs: set[str]) -> list[dict[str, Any]]:
    results = crawl_listing(session, lambda page: BRAND_PAGE_URL.format(slug=slug, page=page))
    # La pagina de marca intercala productos patrocinados de otras marcas.
    own = [item for item in results if slugify(str(item.get("brand", ""))) in brand_slugs]
    print(f"Marca {slug}: {len(own)} de {len(results)} resultados son Henkel", flush=True)
    return own


def discover_catalog(session: requests.Session, brand_slugs: list[str]) -> dict[str, dict[str, Any]]:
    catalog: dict[str, dict[str, Any]] = {}
    for slug in brand_slugs:
        try:
            items = discover_brand(session, slug, set(brand_slugs))
        except Exception as exc:
            print(f"ERROR leyendo pagina de marca {slug}: {type(exc).__name__}: {exc}", flush=True)
            continue
        for item in items:
            product_id = str(item.get("productId", ""))
            if product_id and product_id not in catalog:
                catalog[product_id] = {"origen": f"pagina_marca:{slug}", "listado": item}
    return catalog


def segment_targets(rows: list[dict[str, Any]]) -> dict[tuple[str, str], set[str]]:
    targets: dict[tuple[str, str], set[str]] = {}
    for row in rows:
        category, tipo = row.get("_categoria_busqueda"), row.get("segmento")
        if row.get("grupo") == "Henkel" and category and category[0] and tipo:
            targets.setdefault(category, set()).add(segment_key(tipo))
    return targets


def discover_competition(
    session: requests.Session, henkel_rows: list[dict[str, Any]], known_ids: set[str]
) -> dict[str, dict[str, Any]]:
    """Productos de otras marcas en la misma categoria y el mismo Tipo que algun producto Henkel."""
    catalog: dict[str, dict[str, Any]] = {}
    for (category_id, category_name), keys in segment_targets(henkel_rows).items():
        slug = slugify(category_name or "") or "categoria"
        try:
            data, _ = fetch_next_data(session, CATEGORY_URL.format(category_id=category_id, slug=slug))
            time.sleep(PAUSE_SECONDS)
            facets = data["props"]["pageProps"]["searchProps"]["searchData"].get("facets") or []
            tipo_values = next((facet.get("values") or [] for facet in facets if facet.get("name") == TIPO_FACET), [])
        except Exception as exc:
            print(f"ERROR leyendo categoria {category_name} ({category_id}): {type(exc).__name__}: {exc}", flush=True)
            continue
        for facet_value in tipo_values:
            match = TIPO_FACET_RE.search(facet_value.get("url") or "")
            if not match or segment_key(facet_value.get("label")) not in keys:
                continue
            try:
                results = crawl_listing(
                    session,
                    lambda page: SEGMENT_URL.format(category_id=category_id, slug=slug, tipo=match.group(1), page=page),
                )
            except Exception as exc:
                print(f"ERROR leyendo segmento {category_name} > {facet_value.get('label')}: {type(exc).__name__}: {exc}", flush=True)
                continue
            added = 0
            for item in results:
                product_id = str(item.get("productId", ""))
                tipo = listing_tipo(item)
                # Los listados filtrados tambien intercalan patrocinados de otros segmentos.
                if not product_id or product_id in known_ids or product_id in catalog or segment_key(tipo) not in keys:
                    continue
                catalog[product_id] = {"origen": f"segmento:{category_name} > {tipo}", "listado": item}
                added += 1
            print(f"Segmento {category_name} > {facet_value.get('label')}: {len(results)} resultados, {added} nuevos", flush=True)
    return catalog


def present(value: Any) -> bool:
    return value is not None and not (isinstance(value, float) and math.isnan(value))


def money_text(value: Any) -> str:
    return "$" + f"{float(value):,.0f}".replace(",", ".")


def pct_text(value: Any) -> str:
    return f"{float(value):.1f}".replace(".", ",") + "%"


def promo_summary(row: dict[str, Any]) -> tuple[bool, str | None]:
    """Descripcion legible de las promociones vigentes del producto en la captura."""
    parts: list[str] = []
    until = f" hasta el {str(row['promo_fin'])[:10]}" if present(row.get("promo_fin")) else ""
    normal = row.get("precio_normal")
    if present(row.get("descuento_pct")):
        parts.append(
            f"Precio internet {money_text(row['precio_venta'])} (antes {money_text(normal)}, -{pct_text(row['descuento_pct'])}){until}"
        )
    if present(row.get("descuento_cmr_pct")):
        parts.append(
            f"Precio con tarjeta CMR {money_text(row['precio_cmr'])} (antes {money_text(normal)}, -{pct_text(row['descuento_cmr_pct'])})"
            + ("" if parts else until)
        )
    if present(row.get("promo_adicional")):
        text = str(row["promo_adicional"])
        if present(row.get("precio_unitario_promo_cantidad")) and present(row.get("promo_cantidad_minima")):
            text += f" (cada unidad a {money_text(row['precio_unitario_promo_cantidad'])} llevando {int(row['promo_cantidad_minima'])})"
        parts.append(text)
    return bool(parts), " | ".join(parts) or None


def add_price_variation(current: pd.DataFrame, previous: pd.DataFrame) -> pd.DataFrame:
    """Precio de la captura anterior del mismo producto y su variacion porcentual."""
    current = current.copy()
    if previous.empty:
        return current
    before = previous[previous["encontrado"] == True].drop_duplicates("product_id").set_index("product_id")  # noqa: E712
    previous_moment = pd.to_datetime(before["fecha_captura"]).dt.strftime("%Y-%m-%dT%H:%M:%S")
    current["fecha_captura_anterior"] = current["product_id"].map(previous_moment)
    for column in ("precio_normal", "precio_venta"):
        old = current["product_id"].map(before[column])
        current[f"{column}_anterior"] = old
        current[f"variacion_{column}_pct"] = ((current[column] / old - 1) * 100).where(old > 0).round(2)
    return current


def scrape_products(
    session: requests.Session,
    catalog: dict[str, dict[str, Any]],
    run_id: str,
    brand_slugs: set[str],
    limit: int,
) -> list[dict[str, Any]]:
    entries = list(catalog.items())
    if limit:
        entries = entries[:limit]

    rows: list[dict[str, Any]] = []
    for index, (product_id, entry) in enumerate(entries, start=1):
        listing = entry.get("listado")
        url = PRODUCT_URL.format(product_id=product_id)
        now = datetime.now()
        base = {
            "run_id": run_id,
            "fecha": now.date().isoformat(),
            "dia_semana": WEEKDAYS[now.weekday()],
            "fecha_captura": now.isoformat(timespec="seconds"),
            "retailer": "Homecenter",
            "origen": entry["origen"],
        }
        try:
            data, final_url = fetch_next_data(session, url)
            if "/product/" not in final_url:
                raise LookupError(f"El SKU no resolvio a una ficha de producto: {final_url}")
            listed = listing_fields(listing) if listing else {}
            row = {
                **base,
                **listed,
                **parse_product_page(data, final_url),
                "encontrado": True,
                "fuente_datos": "ficha_producto",
                "observacion": None,
            }
            # La ficha solo trae un evento; el listado de marca puede traer varios.
            row["evento"] = join_unique(listed.get("evento"), row.get("evento"))
            if not row.get("promo_adicional") and listed.get("promo_adicional"):
                row.update(extra_promo_fields(listed["promo_adicional"], row.get("precio_venta")))
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            if listing:
                row = {
                    **base,
                    **listing_fields(listing),
                    "url": url,
                    "encontrado": True,
                    "fuente_datos": "listado_marca",
                    "observacion": f"Ficha no disponible, datos del listado de marca. {error}",
                }
            else:
                row = {
                    **base,
                    "product_id": product_id,
                    "sku": product_id,
                    "url": url,
                    "encontrado": False,
                    "fuente_datos": "no_disponible",
                    "stock_estado": "no_publicado",
                    "promo_tipo": "sin_descuento",
                    "observacion": error,
                }
        row["grupo"] = henkel_group(row, brand_slugs)
        row["tiene_promocion"], row["promo_descripcion"] = promo_summary(row)
        rows.append(row)
        print(
            f"[{index}/{len(entries)}] {row['grupo']} | {product_id} {row.get('marca')} | {row.get('segmento')} | venta={row.get('precio_venta')} "
            f"normal={row.get('precio_normal')} cmr={row.get('precio_cmr')} | {row.get('stock_estado')} | "
            f"{row.get('promo_adicional') or 'sin promo adicional'} | {row['fuente_datos']}",
            flush=True,
        )
        time.sleep(PAUSE_SECONDS)
    return rows


def build_summary(capture: pd.DataFrame) -> pd.DataFrame:
    found = capture[capture["encontrado"] == True]  # noqa: E712
    if found.empty:
        return pd.DataFrame()
    return (
        found.groupby(["grupo", "marca"], dropna=False)
        .agg(
            productos=("product_id", "count"),
            disponibles=("stock_estado", lambda values: (values == "disponible").sum()),
            agotados=("stock_estado", lambda values: (values == "agotado").sum()),
            con_descuento=("promo_tipo", lambda values: (values != "sin_descuento").sum()),
            descuento_promedio_pct=("descuento_pct", "mean"),
            con_precio_cmr=("precio_cmr", lambda values: values.notna().sum()),
            con_evento=("evento", lambda values: values.notna().sum()),
            con_promo_adicional=("promo_adicional", lambda values: values.notna().sum()),
            con_promo_cantidad=("promo_cantidad_minima", lambda values: values.notna().sum()),
        )
        .reset_index()
        .sort_values(["grupo", "productos"], ascending=[False, False])
    )


def capture(run_id: str, brands: list[str] | None = None, limit: int = 0, competition: bool = True) -> pd.DataFrame:
    brand_slugs = [slugify(brand) for brand in (brands or DEFAULT_BRANDS) if brand.strip()]
    session = build_session()
    catalog = discover_catalog(session, brand_slugs)
    if not catalog:
        raise RuntimeError("No se encontraron productos para capturar en las paginas de marca de Homecenter.")
    print(f"Productos Henkel a capturar: {len(catalog) if not limit else min(limit, len(catalog))}", flush=True)
    rows = scrape_products(session, catalog, run_id, set(brand_slugs), limit)
    if competition:
        competitors = discover_competition(session, rows, set(catalog))
        print(f"Productos de competencia a capturar: {len(competitors) if not limit else min(limit, len(competitors))}", flush=True)
        rows += scrape_products(session, competitors, run_id, set(brand_slugs), limit)
    return pd.DataFrame(rows).reindex(columns=CAPTURE_COLUMNS)


def last_run(captures: pd.DataFrame) -> pd.DataFrame:
    if captures.empty:
        return captures
    latest = captures.sort_values("fecha_captura")["run_id"].iloc[-1]
    return captures[captures["run_id"] == latest]


def main() -> None:
    parser = argparse.ArgumentParser(description="Captura precio, promocion y disponibilidad de productos Henkel y su competencia por segmento en Homecenter.")
    parser.add_argument("--marcas", default=",".join(DEFAULT_BRANDS), help="Slugs de marca Henkel separados por coma (paginas /brand/<slug>/).")
    parser.add_argument("--limite", type=int, default=0, help="Maximo de productos por grupo; 0 captura todos. Las capturas con limite no se guardan en la base.")
    parser.add_argument("--run-id", default=datetime.now().strftime("%Y%m%d_%H%M%S"), help="Identificador de la captura.")
    parser.add_argument("--db", default=str(historial.DB_PATH), help="Base SQLite donde se acumula el historial.")
    parser.add_argument("--sin-guardar", action="store_true", help="No guarda la captura en la base.")
    parser.add_argument("--sin-competencia", action="store_true", help="Captura solo los productos Henkel.")
    parser.add_argument(
        "--excel",
        nargs="?",
        const="",
        default=None,
        help="Ademas escribe el Excel de precios de la corrida. Sin ruta usa data/precios/precios_homecenter_<run-id>.xlsx.",
    )
    args = parser.parse_args()

    save = not args.sin_guardar and not args.limite
    started = datetime.now()
    try:
        capture_df = capture(args.run_id, args.marcas.split(","), args.limite, competition=not args.sin_competencia)
    except Exception as exc:
        if save:
            with closing(historial.connect(Path(args.db))) as conn:
                historial.register_run(conn, args.run_id, started, None, "fallida", f"{type(exc).__name__}: {exc}")
        raise
    with closing(historial.connect(Path(args.db))) as conn:
        previous_df = historial.load_run(conn)
        capture_df = add_price_variation(capture_df, previous_df)
        if save:
            historial.save_capture(conn, capture_df)
            failures = int((capture_df["encontrado"] != True).sum() + (capture_df["fuente_datos"] == "listado_marca").sum())  # noqa: E712
            historial.register_run(conn, args.run_id, started, capture_df, "con_errores" if failures else "completa")

    previous_run = str(previous_df["run_id"].iloc[0]) if not previous_df.empty else ""
    changed = int((capture_df["variacion_precio_venta_pct"].fillna(0).abs() > 0.005).sum()) if previous_run else 0
    print(f"Captura guardada en {args.db}" if save else "Captura NO guardada en la base (prueba con --limite o --sin-guardar).")
    print(f"Comparado contra la corrida: {previous_run or 'sin corrida anterior'} | productos con cambio de precio de venta: {changed}")
    if args.excel is not None:
        out_path = Path(args.excel) if args.excel else historial.PRICES_DIR / f"precios_homecenter_{args.run_id}.xlsx"
        print(f"Excel de precios: {historial.write_prices_excel(capture_df, out_path)}")
    summary_df = build_summary(capture_df)
    if not summary_df.empty:
        print(summary_df.to_string(index=False))


if __name__ == "__main__":
    main()
