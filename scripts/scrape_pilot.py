from __future__ import annotations

import argparse
import json
import re
import time
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import requests
from bs4 import BeautifulSoup


ROOT = Path(__file__).resolve().parents[1]
MASTER_PATH = ROOT / "data" / "skus_extraidos.xlsx"
OUT_PATH = ROOT / "output" / "piloto_scraper.xlsx"
CAPTURES_DIR = ROOT / "output" / "capturas"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/125.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "es-CO,es;q=0.9,en;q=0.8",
}

HOME_DIRECT_URL = "https://www.homecenter.com.co/homecenter-co/product/{sku}/{sku}/"
HOME_SITEMAPS = [
    f"https://www.homecenter.com.co/sodimac-catalyst-bu-prod-browse-sitemaps/soco-browse-product-sitemap{i}.xml"
    for i in range(1, 7)
]
EXITO_SITEMAP_INDEX = "https://www.exito.com/sitemap/sitemap.xml"


@dataclass
class ScrapeResult:
    run_id: str
    fecha_captura: str
    retailer: str
    sku_pdf: str
    marca_pdf: str
    producto_pdf: str
    grupo: str
    categoria: str
    url: str
    status_code: int | None
    encontrado: bool
    nombre_web: str | None
    marca_web: str | None
    sku_web: str | None
    precio: float | None
    precio_actual: float | None
    precio_antes: float | None
    moneda: str | None
    disponibilidad: str | None
    stock_publicado: str | None
    tipo_dato_stock: str
    stock_estado: str
    stock_cantidad: int | None
    descuento_texto: str | None
    promo_titulo: str | None
    promo_descripcion: str | None
    promo_tipo: str
    descuento_pct: float | None
    ahorro_valor: float | None
    fuente_precio: str
    fuente_promocion: str
    calidad_dato: str
    observacion: str | None


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "")
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = re.sub(r"[^a-zA-Z0-9]+", " ", value).lower()
    return re.sub(r"\s+", " ", value).strip()


def token_score(query: str, candidate: str) -> float:
    q_tokens = set(normalize(query).split())
    c_tokens = set(normalize(candidate).split())
    if not q_tokens or not c_tokens:
        return 0.0
    return len(q_tokens & c_tokens) / len(q_tokens)


GENERIC_TOKENS = {
    "para",
    "con",
    "por",
    "uso",
    "ml",
    "gm",
    "gr",
    "kg",
    "und",
    "x",
    "blanco",
    "negro",
    "gris",
    "transparente",
    "tradicional",
    "universal",
}


def significant_tokens(value: str) -> set[str]:
    tokens = set(normalize(value).split())
    return {token for token in tokens if len(token) >= 4 and token not in GENERIC_TOKENS}


def request(session: requests.Session, url: str, timeout: int = 12) -> requests.Response:
    return session.get(url, headers=HEADERS, timeout=timeout, allow_redirects=True)


def parse_json_ld(soup: BeautifulSoup) -> dict[str, Any]:
    products: list[dict[str, Any]] = []

    def collect_products(value: Any) -> None:
        if isinstance(value, list):
            for item in value:
                collect_products(item)
            return
        if not isinstance(value, dict):
            return
        item_type = value.get("@type")
        types = item_type if isinstance(item_type, list) else [item_type]
        if any(str(type_item).lower() == "product" for type_item in types):
            products.append(value)
        for key in ("@graph", "mainEntity", "itemListElement", "hasVariant"):
            if key in value:
                collect_products(value[key])

    for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = tag.string or tag.get_text()
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            continue
        collect_products(parsed)
    return products[0] if products else {}


def offer_from_product(product: dict[str, Any]) -> dict[str, Any]:
    offers = product.get("offers") or {}
    if isinstance(offers, list):
        return offers[0] if offers else {}
    return offers if isinstance(offers, dict) else {}


PROMO_KEYWORDS = (
    "ahorra",
    "descuento",
    "oferta",
    "promocion",
    "promoción",
    "antes",
    "lleva",
    "paga",
    "2x",
    "3x",
    "combo",
    "cupon",
    "cupón",
)
STOCK_KEYWORDS = (
    "stock",
    "disponible",
    "disponibles",
    "agotado",
    "sin inventario",
    "no disponible",
    "unidades",
)
EXCLUDED_SCOPE_KEYWORDS = (
    "carrito",
    "cart",
    "checkout",
    "login",
    "footer",
    "header",
    "newsletter",
    "recomendado",
    "tambien",
    "también",
)


def clean_text(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = re.sub(r"\s+", " ", value).strip()
    return cleaned or None


def parse_price(value: Any) -> float | None:
    if value is None:
        return None
    if hasattr(value, "get"):
        value = value.get("content")
    text = str(value)
    match = re.search(r"\$?\s*([\d.,]+)", text)
    if not match:
        return None
    raw = match.group(1)
    if "," in raw and "." in raw:
        raw = raw.replace(".", "").replace(",", ".")
    elif "." in raw:
        raw = raw.replace(".", "")
    elif "," in raw:
        raw = raw.replace(",", ".")
    try:
        return float(raw)
    except ValueError:
        return None


def availability_status(value: Any) -> str:
    normalized = normalize(str(value or ""))
    if not normalized:
        return "no_publicado"
    if "outofstock" in normalized or "agotado" in normalized or "sin inventario" in normalized:
        return "agotado"
    if "instock" in normalized or "disponible" in normalized:
        return "disponible"
    if "preorder" in normalized:
        return "preorden"
    return "publicado_sin_clasificar"


def discount_from_prices(price: float | None, list_price: float | None) -> tuple[float | None, float | None]:
    if not price or not list_price or list_price <= price:
        return None, None
    ahorro = list_price - price
    return round((ahorro / list_price) * 100, 2), round(ahorro, 2)


def classify_promo(text: str | None) -> str:
    normalized = normalize(text or "")
    if not normalized:
        return "sin_promo_publicada"
    if re.search(r"\b\d+\s*x\s*\d+\b", normalized) or "lleva" in normalized or "paga" in normalized:
        return "multicompra"
    if "combo" in normalized or "pack" in normalized:
        return "combo"
    if "cupon" in normalized:
        return "cupon"
    if "envio" in normalized:
        return "envio"
    if "descuento" in normalized or "ahorra" in normalized or "antes" in normalized or "%" in text:
        return "descuento_directo"
    return "promo_textual"


def attrs_text(tag: Any) -> str:
    attrs: list[str] = []
    for value in getattr(tag, "attrs", {}).values():
        if isinstance(value, list):
            attrs.extend(str(item) for item in value)
        else:
            attrs.append(str(value))
    return normalize(" ".join(attrs))


def is_excluded_scope(tag: Any) -> bool:
    attr_text = attrs_text(tag)
    text = normalize(tag.get_text(" ", strip=True)[:180]) if hasattr(tag, "get_text") else ""
    return any(keyword in attr_text or keyword in text for keyword in EXCLUDED_SCOPE_KEYWORDS)


def candidate_blocks(soup: BeautifulSoup, keywords: tuple[str, ...]) -> list[tuple[str, str]]:
    blocks: list[tuple[str, str]] = []
    for tag in soup.find_all(True):
        if is_excluded_scope(tag):
            continue
        attr_text = attrs_text(tag)
        tag_text = clean_text(tag.get_text(" ", strip=True))
        if not tag_text or len(tag_text) > 320:
            continue
        normalized = normalize(f"{attr_text} {tag_text}")
        if any(normalize(keyword) in normalized for keyword in keywords):
            blocks.append((tag_text, attr_text))
    return blocks


def extract_promotion(soup: BeautifulSoup, price: float | None) -> dict[str, Any]:
    promo_text: str | None = None
    source = "no_publicado"
    for text, attr_text in candidate_blocks(soup, PROMO_KEYWORDS):
        normalized = normalize(text)
        if "carrito" in normalized or "checkout" in normalized:
            continue
        if len(text) < 8:
            continue
        promo_text = text[:220]
        source = f"dom:{attr_text[:80]}" if attr_text else "dom:product_text"
        break

    precio_antes = None
    if promo_text:
        before_match = re.search(r"(?:antes|precio\s*antes|era)\s*\$?\s*([\d.,]+)", promo_text, flags=re.I)
        if before_match:
            precio_antes = parse_price(before_match.group(1))
    if precio_antes is None:
        meta_candidates = [
            soup.find("meta", attrs={"property": "product:price:regular_amount"}),
            soup.find("meta", attrs={"property": "og:price:standard_amount"}),
            soup.find("meta", attrs={"name": "price:regular"}),
        ]
        precio_antes = next((parse_price(item) for item in meta_candidates if parse_price(item) is not None), None)

    descuento_pct, ahorro_valor = discount_from_prices(price, precio_antes)
    if not promo_text and descuento_pct:
        promo_text = f"Precio anterior publicado: {precio_antes:.0f}. Descuento calculado desde precios publicados."
        source = "precio_actual_vs_precio_antes"

    return {
        "precio_antes": precio_antes,
        "descuento_texto": promo_text,
        "promo_titulo": promo_text,
        "promo_descripcion": promo_text,
        "promo_tipo": classify_promo(promo_text),
        "descuento_pct": descuento_pct,
        "ahorro_valor": ahorro_valor,
        "fuente_promocion": source,
    }


def extract_stock(soup: BeautifulSoup, availability: Any) -> dict[str, Any]:
    status = availability_status(availability)
    stock_text = None
    source = "schema_availability" if availability else "no_publicado"
    quantity = None

    for text, attr_text in candidate_blocks(soup, STOCK_KEYWORDS):
        normalized = normalize(text)
        if "carrito" in normalized or "checkout" in normalized:
            continue
        if any(term in normalized for term in ("agotado", "sin inventario", "no disponible")):
            status = "agotado"
            stock_text = text[:180]
            source = f"dom:{attr_text[:80]}" if attr_text else "dom:product_text"
            break
        explicit_qty = re.search(r"(\d+)\s*(?:unidades|und|uds|disponibles|en stock)", normalized)
        if explicit_qty:
            quantity = int(explicit_qty.group(1))
            status = "disponible"
            stock_text = text[:180]
            source = f"dom:{attr_text[:80]}" if attr_text else "dom:product_text"
            break
        if "disponible" in normalized and status == "no_publicado":
            status = "disponible"
            stock_text = text[:180]
            source = f"dom:{attr_text[:80]}" if attr_text else "dom:product_text"

    tipo = "cantidad_publicada" if quantity is not None else source
    return {
        "stock_publicado": stock_text,
        "tipo_dato_stock": tipo,
        "stock_estado": status,
        "stock_cantidad": quantity,
    }


def parse_product_page(html: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "lxml")
    product = parse_json_ld(soup)
    offer = offer_from_product(product)
    for noisy in soup(["script", "style", "noscript", "svg"]):
        noisy.decompose()

    brand = product.get("brand")
    if isinstance(brand, dict):
        brand_name = brand.get("name")
    else:
        brand_name = brand

    price = offer.get("price") or soup.find("meta", attrs={"property": "product:price:amount"})
    parsed_price = parse_price(price)
    availability = offer.get("availability")
    promo = extract_promotion(soup, parsed_price)
    stock = extract_stock(soup, availability)
    quality_parts = []
    quality_parts.append("precio_schema" if parsed_price is not None and offer.get("price") else "precio_meta_o_no_publicado")
    quality_parts.append("promo_publicada" if promo["promo_tipo"] != "sin_promo_publicada" else "promo_no_publicada")
    quality_parts.append(stock["stock_estado"])

    return {
        "nombre_web": product.get("name") or (soup.title.string.strip() if soup.title and soup.title.string else None),
        "marca_web": brand_name,
        "sku_web": product.get("sku") or product.get("productID") or product.get("gtin13"),
        "precio": parsed_price,
        "precio_actual": parsed_price,
        "moneda": offer.get("priceCurrency"),
        "disponibilidad": availability,
        "fuente_precio": "schema_org_offer" if offer.get("price") else "meta_product_price_or_no_publicado",
        "calidad_dato": "|".join(quality_parts),
        **promo,
        **stock,
    }


def result_from_error(row: pd.Series, retailer: str, url: str, status: int | None, observation: str, run_id: str) -> ScrapeResult:
    return ScrapeResult(
        run_id=run_id,
        fecha_captura=datetime.now().isoformat(timespec="seconds"),
        retailer=retailer,
        sku_pdf=str(row["sku"]),
        marca_pdf=str(row["marca"]),
        producto_pdf=str(row["producto"]),
        grupo=str(row["grupo"]),
        categoria=str(row["categoria"]),
        url=url,
        status_code=status,
        encontrado=False,
        nombre_web=None,
        marca_web=None,
        sku_web=None,
        precio=None,
        precio_actual=None,
        precio_antes=None,
        moneda=None,
        disponibilidad=None,
        stock_publicado=None,
        tipo_dato_stock="no_disponible",
        stock_estado="no_publicado",
        stock_cantidad=None,
        descuento_texto=None,
        promo_titulo=None,
        promo_descripcion=None,
        promo_tipo="sin_promo_publicada",
        descuento_pct=None,
        ahorro_valor=None,
        fuente_precio="no_disponible",
        fuente_promocion="no_disponible",
        calidad_dato="no_encontrado",
        observacion=observation,
    )


def get_homecenter_url_map(session: requests.Session, wanted_skus: set[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    product_re = re.compile(r"/product/(\d+)/")
    ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}

    for sitemap_url in HOME_SITEMAPS:
        try:
            response = request(session, sitemap_url, timeout=20)
            response.raise_for_status()
            root = ET.fromstring(response.text)
            for node in root.findall(".//sm:loc", ns):
                loc = node.text or ""
                match = product_re.search(loc)
                if match and match.group(1) in wanted_skus:
                    found[match.group(1)] = loc
        except Exception:
            continue
        if len(found) >= min(len(wanted_skus), 40):
            # More than enough candidates for a 10 SKU pilot.
            break
        time.sleep(0.5)
    return found


def scrape_homecenter(session: requests.Session, master: pd.DataFrame, target: int, run_id: str) -> tuple[list[ScrapeResult], pd.DataFrame]:
    results: list[ScrapeResult] = []
    successes = 0
    wanted_skus = set(master["sku"].astype(str))
    url_map = get_homecenter_url_map(session, wanted_skus)
    discovery_df = pd.DataFrame(
        [{"sku_pdf": sku, "url_homecenter": url} for sku, url in sorted(url_map.items())]
    )

    sitemap_rows = master[master["sku"].astype(str).isin(url_map.keys())]
    fallback_rows = master[~master["sku"].astype(str).isin(url_map.keys())]
    ordered_master = pd.concat([sitemap_rows, fallback_rows], ignore_index=True)

    for _, row in ordered_master.iterrows():
        sku = str(row["sku"])
        url = url_map.get(sku) or HOME_DIRECT_URL.format(sku=sku)
        if sku not in url_map and successes >= target:
            continue
        try:
            response = request(session, url)
            final_url = response.url
            ok = response.status_code == 200 and "/product/" in final_url and "/no-search-result" not in final_url
            if not ok:
                results.append(result_from_error(row, "Homecenter", final_url, response.status_code, "SKU no resolvio a ficha publica", run_id))
                continue
            parsed = parse_product_page(response.text)
            results.append(
                ScrapeResult(
                    run_id=run_id,
                    fecha_captura=datetime.now().isoformat(timespec="seconds"),
                    retailer="Homecenter",
                    sku_pdf=sku,
                    marca_pdf=str(row["marca"]),
                    producto_pdf=str(row["producto"]),
                    grupo=str(row["grupo"]),
                    categoria=str(row["categoria"]),
                    url=final_url,
                    status_code=response.status_code,
                    encontrado=True,
                    observacion=None,
                    **parsed,
                )
            )
            successes += 1
            if successes >= target:
                break
        except requests.RequestException as exc:
            results.append(result_from_error(row, "Homecenter", url, None, f"Error de red: {exc}", run_id))
        time.sleep(0.8)

    return results, discovery_df


def get_exito_sitemap_urls(session: requests.Session) -> list[str]:
    index = request(session, EXITO_SITEMAP_INDEX)
    index.raise_for_status()
    ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    root = ET.fromstring(index.text)
    sitemap_urls = [node.text for node in root.findall(".//sm:loc", ns) if node.text]
    return [url for url in sitemap_urls if "/product-" in url]


def get_exito_product_urls(session: requests.Session, master: pd.DataFrame, limit_sitemaps: int = 25, max_urls: int = 4000) -> list[str]:
    urls: list[str] = []
    ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    wanted_terms: set[str] = set(master["sku"].astype(str))
    for _, row in master.iterrows():
        wanted_terms |= significant_tokens(f"{row['marca']} {row['producto']}")
    wanted_terms = {term for term in wanted_terms if len(term) >= 4}

    for sitemap_url in get_exito_sitemap_urls(session)[:limit_sitemaps]:
        try:
            response = request(session, sitemap_url)
            response.raise_for_status()
            root = ET.fromstring(response.text)
            for node in root.findall(".//sm:loc", ns):
                if not node.text or not node.text.rstrip("/").endswith("/p"):
                    continue
                normalized_url = normalize(node.text)
                if any(term in normalized_url for term in wanted_terms):
                    urls.append(node.text)
        except Exception:
            continue
        print(f"Exito sitemap leído: {sitemap_url} | candidatos acumulados: {len(urls)}", flush=True)
        if len(urls) >= max_urls:
            break
        time.sleep(0.5)
    return sorted(set(urls))


def discover_exito_matches(master: pd.DataFrame, urls: list[str], target: int) -> list[tuple[pd.Series, str, float]]:
    matches: list[tuple[pd.Series, str, float]] = []
    used_urls: set[str] = set()
    used_skus: set[str] = set()
    normalized_candidates = [(url, normalize(url), set(normalize(url).split())) for url in urls]

    for _, row in master.iterrows():
        query = f"{row['marca']} {row['producto']} {row['sku']}"
        q_tokens = significant_tokens(query)
        if not q_tokens:
            continue
        best_url = ""
        best_score = 0.0
        for url, normalized_url, url_tokens in normalized_candidates:
            if url in used_urls:
                continue
            if str(row["sku"]) in normalized_url:
                score = 1.0
            elif not (q_tokens & url_tokens):
                continue
            else:
                score = len(q_tokens & url_tokens) / len(q_tokens)
            if score > best_score:
                best_url = url
                best_score = score
        if best_url and best_score >= 0.35:
            matches.append((row, best_url, best_score))
            used_urls.add(best_url)
            used_skus.add(str(row["sku"]))
            print(f"Exito match: {row['sku']} -> {best_url} ({best_score:.2f})", flush=True)
        if len(matches) >= target:
            break

    return matches


def scrape_exito(session: requests.Session, master: pd.DataFrame, target: int, run_id: str) -> tuple[list[ScrapeResult], pd.DataFrame]:
    product_urls = get_exito_product_urls(session, master)
    matches = discover_exito_matches(master, product_urls, target)
    discovery_df = pd.DataFrame(
        [{"sku_pdf": row["sku"], "marca_pdf": row["marca"], "producto_pdf": row["producto"], "url_exito": url, "score": score} for row, url, score in matches]
    )

    results: list[ScrapeResult] = []
    for row, url, score in matches:
        try:
            response = request(session, url)
            ok = response.status_code == 200
            if not ok:
                results.append(result_from_error(row, "Exito", response.url, response.status_code, "URL descubierta no respondio 200", run_id))
                continue
            parsed = parse_product_page(response.text)
            results.append(
                ScrapeResult(
                    run_id=run_id,
                    fecha_captura=datetime.now().isoformat(timespec="seconds"),
                    retailer="Exito",
                    sku_pdf=str(row["sku"]),
                    marca_pdf=str(row["marca"]),
                    producto_pdf=str(row["producto"]),
                    grupo=str(row["grupo"]),
                    categoria=str(row["categoria"]),
                    url=response.url,
                    status_code=response.status_code,
                    encontrado=True,
                    observacion=f"match_sitemap_score={score:.2f}",
                    **parsed,
                )
            )
        except requests.RequestException as exc:
            results.append(result_from_error(row, "Exito", url, None, f"Error de red: {exc}", run_id))
        time.sleep(0.8)

    return results, discovery_df


def build_analysis_sheets(result_df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    if result_df.empty:
        return {
            "analisis_promos": pd.DataFrame(),
            "analisis_stock": pd.DataFrame(),
            "comparativo_grupo": pd.DataFrame(),
            "brechas_precio": pd.DataFrame(),
        }

    found = result_df[result_df["encontrado"] == True].copy()  # noqa: E712
    if found.empty:
        return {
            "analisis_promos": pd.DataFrame(),
            "analisis_stock": pd.DataFrame(),
            "comparativo_grupo": pd.DataFrame(),
            "brechas_precio": pd.DataFrame(),
        }

    found["tiene_promo"] = found["promo_tipo"].fillna("sin_promo_publicada") != "sin_promo_publicada"
    found["tiene_stock_cantidad"] = found["stock_cantidad"].notna()

    promo_summary = (
        found.groupby(["retailer", "categoria", "grupo", "promo_tipo"], dropna=False)
        .agg(
            productos=("sku_pdf", "count"),
            precio_promedio=("precio_actual", "mean"),
            descuento_promedio_pct=("descuento_pct", "mean"),
            ahorro_promedio=("ahorro_valor", "mean"),
        )
        .reset_index()
        .sort_values(["retailer", "categoria", "grupo", "productos"], ascending=[True, True, True, False])
    )

    stock_summary = (
        found.groupby(["retailer", "categoria", "grupo", "stock_estado"], dropna=False)
        .agg(
            productos=("sku_pdf", "count"),
            con_stock_numerico=("tiene_stock_cantidad", "sum"),
            stock_promedio_publicado=("stock_cantidad", "mean"),
        )
        .reset_index()
        .sort_values(["retailer", "categoria", "grupo", "productos"], ascending=[True, True, True, False])
    )

    group_comparison = (
        found.groupby(["retailer", "categoria", "grupo"], dropna=False)
        .agg(
            productos=("sku_pdf", "count"),
            precio_promedio=("precio_actual", "mean"),
            productos_con_promo=("tiene_promo", "sum"),
            descuento_promedio_pct=("descuento_pct", "mean"),
            disponibles=("stock_estado", lambda values: (values == "disponible").sum()),
            agotados=("stock_estado", lambda values: (values == "agotado").sum()),
        )
        .reset_index()
        .sort_values(["retailer", "categoria", "grupo"])
    )

    price_gap = group_comparison.pivot_table(
        index=["retailer", "categoria"],
        columns="grupo",
        values="precio_promedio",
        aggfunc="first",
    ).reset_index()
    if {"Henkel", "Competencia"}.issubset(price_gap.columns):
        price_gap["brecha_henkel_vs_competencia"] = price_gap["Henkel"] - price_gap["Competencia"]
        price_gap["brecha_pct"] = (price_gap["brecha_henkel_vs_competencia"] / price_gap["Competencia"]) * 100

    return {
        "analisis_promos": promo_summary,
        "analisis_stock": stock_summary,
        "comparativo_grupo": group_comparison,
        "brechas_precio": price_gap,
    }


def output_path_for_run(run_id: str, out: str | None) -> Path:
    if out:
        return Path(out)
    return CAPTURES_DIR / f"captura_{run_id}.xlsx"


def load_previous_captures(history_dir: Path, current_out: Path) -> pd.DataFrame:
    frames: list[pd.DataFrame] = []
    if not history_dir.exists():
        return pd.DataFrame()

    for path in sorted(history_dir.glob("captura_*.xlsx")):
        if path.resolve() == current_out.resolve() or path.name.startswith("~$"):
            continue
        try:
            frame = pd.read_excel(path, sheet_name="capturas_piloto", dtype={"sku_pdf": str})
        except Exception as exc:
            print(f"No se pudo leer historial {path}: {exc}", flush=True)
            continue
        frame["archivo_captura"] = path.name
        frames.append(frame)

    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def build_change_tracking(result_df: pd.DataFrame, history_df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    empty = {
        "cambios_vs_anterior": pd.DataFrame(),
        "historial_resumen": pd.DataFrame(),
    }
    if result_df.empty:
        return empty

    current = result_df[result_df["encontrado"] == True].copy()  # noqa: E712
    if history_df.empty or current.empty:
        summary = (
            current.groupby(["run_id", "retailer"], dropna=False)
            .agg(
                productos=("sku_pdf", "count"),
                precio_promedio=("precio_actual", "mean"),
                promos_publicadas=("promo_tipo", lambda values: (values.fillna("sin_promo_publicada") != "sin_promo_publicada").sum()),
                disponibles=("stock_estado", lambda values: (values == "disponible").sum()),
                agotados=("stock_estado", lambda values: (values == "agotado").sum()),
            )
            .reset_index()
            if not current.empty
            else pd.DataFrame()
        )
        return {"cambios_vs_anterior": pd.DataFrame(), "historial_resumen": summary}

    history = history_df[history_df["encontrado"] == True].copy()  # noqa: E712
    if history.empty:
        return empty

    sort_cols = [col for col in ("fecha_captura", "run_id", "archivo_captura") if col in history.columns]
    if sort_cols:
        history = history.sort_values(sort_cols)

    key_cols = ["retailer", "sku_pdf"]
    last_history = history.drop_duplicates(key_cols, keep="last")
    compare_cols = [
        "retailer",
        "sku_pdf",
        "marca_pdf",
        "producto_pdf",
        "grupo",
        "categoria",
        "precio_actual",
        "precio_antes",
        "promo_tipo",
        "promo_descripcion",
        "stock_estado",
        "stock_cantidad",
        "url",
        "run_id",
        "fecha_captura",
    ]
    available_compare_cols = [col for col in compare_cols if col in current.columns and col in last_history.columns]
    merged = current[available_compare_cols].merge(
        last_history[available_compare_cols],
        on=key_cols,
        how="left",
        suffixes=("_actual", "_anterior"),
    )

    def changed(row: pd.Series, base: str) -> bool:
        actual = row.get(f"{base}_actual")
        previous = row.get(f"{base}_anterior")
        if pd.isna(previous) and pd.isna(actual):
            return False
        if pd.isna(previous) != pd.isna(actual):
            return True
        return actual != previous

    for col in ("precio_actual", "precio_antes", "promo_tipo", "promo_descripcion", "stock_estado", "stock_cantidad"):
        if f"{col}_actual" in merged.columns and f"{col}_anterior" in merged.columns:
            merged[f"cambio_{col}"] = merged.apply(lambda row, base=col: changed(row, base), axis=1)

    change_cols = [col for col in merged.columns if col.startswith("cambio_")]
    if change_cols:
        merged["tuvo_cambios"] = merged[change_cols].any(axis=1)
        changes = merged[merged["tuvo_cambios"]].copy()
    else:
        changes = pd.DataFrame()

    combined_history = pd.concat([history, current], ignore_index=True, sort=False)
    summary = (
        combined_history.groupby(["run_id", "retailer"], dropna=False)
        .agg(
            productos=("sku_pdf", "count"),
            precio_promedio=("precio_actual", "mean"),
            promos_publicadas=("promo_tipo", lambda values: (values.fillna("sin_promo_publicada") != "sin_promo_publicada").sum()),
            disponibles=("stock_estado", lambda values: (values == "disponible").sum()),
            agotados=("stock_estado", lambda values: (values == "agotado").sum()),
        )
        .reset_index()
        .sort_values(["run_id", "retailer"])
    )

    return {
        "cambios_vs_anterior": changes,
        "historial_resumen": summary,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", type=int, default=10, help="Productos exitosos a buscar por retailer.")
    parser.add_argument("--run-id", default=datetime.now().strftime("%Y%m%d_%H%M%S"), help="Identificador de la captura.")
    parser.add_argument("--out", default=None, help="Ruta del Excel de salida. Si se omite, usa output/capturas/captura_<run-id>.xlsx.")
    parser.add_argument("--history-dir", default=str(CAPTURES_DIR), help="Carpeta donde se guardan y comparan capturas historicas.")
    args = parser.parse_args()

    master = pd.read_excel(MASTER_PATH, sheet_name="maestra_skus", dtype=str).fillna("")
    # Intercalar Henkel y competencia para que la prueba no quede sesgada.
    master = master.sort_values(["grupo", "categoria", "marca", "producto"]).reset_index(drop=True)

    session = requests.Session()
    homecenter_results, homecenter_discovery = scrape_homecenter(session, master, args.target, args.run_id)
    exito_results, exito_discovery = scrape_exito(session, master, args.target, args.run_id)

    result_df = pd.DataFrame([asdict(result) for result in [*homecenter_results, *exito_results]])
    summary_df = (
        result_df.groupby(["retailer", "encontrado"], dropna=False)
        .size()
        .reset_index(name="conteo")
        .sort_values(["retailer", "encontrado"])
    )
    analysis_sheets = build_analysis_sheets(result_df)

    out_path = output_path_for_run(args.run_id, args.out)
    history_dir = Path(args.history_dir)
    history_df = load_previous_captures(history_dir, out_path)
    change_sheets = build_change_tracking(result_df, history_df)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
        result_df.to_excel(writer, index=False, sheet_name="capturas_piloto")
        summary_df.to_excel(writer, index=False, sheet_name="resumen")
        for sheet_name, sheet_df in analysis_sheets.items():
            sheet_df.to_excel(writer, index=False, sheet_name=sheet_name)
        for sheet_name, sheet_df in change_sheets.items():
            sheet_df.to_excel(writer, index=False, sheet_name=sheet_name)
        homecenter_discovery.to_excel(writer, index=False, sheet_name="matches_homecenter")
        exito_discovery.to_excel(writer, index=False, sheet_name="matches_exito")
        master.to_excel(writer, index=False, sheet_name="maestra_usada")

    print(f"Archivo generado: {out_path}")
    print(summary_df.to_string(index=False))


if __name__ == "__main__":
    main()
