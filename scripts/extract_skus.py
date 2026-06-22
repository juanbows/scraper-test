from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from pypdf import PdfReader


ROOT = Path(__file__).resolve().parents[1]
PDF_PATH = ROOT / "Lista con SKUs.pdf"
OUT_PATH = ROOT / "data" / "skus_extraidos.xlsx"

CATEGORIES = {
    "instantaneos": "Instantaneos",
    "instantáneos": "Instantaneos",
    "epoxicos": "Epoxicos",
    "epóxicos": "Epoxicos",
    "selladores": "Selladores",
    "montaje": "Montaje",
    "contacto": "Contacto",
    "pva": "PVA",
    "pvc": "PVC",
}

SKIP_PREFIXES = (
    "CONTROL DE VENTAS",
    "PDV",
    "Semana",
    "TOTAL",
    "Categoría",
    "Categoria",
    "CATEGORIA",
    "SKU",
    "INVENTARIO",
    "INV.",
    "ENTRADAS",
    "ROTACIÓN",
    "ROTACION",
    "VENTA TOTAL",
    "SEGUIMIENTO PLANOMETRIA",
    "NOMBRE PDV",
    "FECHA",
    "EMPRESA",
)


@dataclass
class Row:
    fuente: str
    retailer_base: str
    categoria: str | None
    sku: str
    marca: str
    producto: str
    grupo: str
    pagina_pdf: int


def clean_spaces(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def category_from_line(line: str) -> str | None:
    key = line.strip().lower()
    return CATEGORIES.get(key)


def strip_category_prefix(line: str) -> tuple[str | None, str]:
    for raw, canonical in CATEGORIES.items():
        pattern = rf"^{re.escape(raw)}\s+"
        if re.match(pattern, line, re.I):
            return canonical, re.sub(pattern, "", line, count=1, flags=re.I)
    return None, line


def should_skip(line: str) -> bool:
    if not line:
        return True
    return any(line.startswith(prefix) for prefix in SKIP_PREFIXES)


def extract_lines() -> list[tuple[int, str]]:
    reader = PdfReader(PDF_PATH)
    lines: list[tuple[int, str]] = []
    for page_number, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        for line in text.splitlines():
            cleaned = clean_spaces(line)
            if cleaned:
                lines.append((page_number, cleaned))
    return lines


def parse_planogram(lines: list[tuple[int, str]]) -> list[Row]:
    rows: list[Row] = []
    current_category: str | None = None
    product_re = re.compile(r"^(?P<marca>[A-Za-zÁÉÍÓÚÜÑáéíóúüñ&. ]+?)\s+(?P<sku>\d{3,8})\s+(?P<producto>.+)$")

    for page, line in lines:
        if page < 5:
            continue
        category = category_from_line(line)
        if category:
            current_category = category
            continue
        if should_skip(line):
            continue

        match = product_re.match(line)
        if match:
            marca = clean_spaces(match.group("marca"))
            producto = clean_spaces(match.group("producto"))
            grupo = "Henkel" if marca.lower() == "henkel" else "Competencia"
            rows.append(
                Row(
                    fuente="planometria",
                    retailer_base="Homecenter/Sodimac",
                    categoria=current_category,
                    sku=match.group("sku"),
                    marca=marca,
                    producto=producto,
                    grupo=grupo,
                    pagina_pdf=page,
                )
            )
        elif rows and not re.search(r"\d{3,8}", line):
            rows[-1].producto = clean_spaces(f"{rows[-1].producto} {line}")

    return rows


def parse_sodimac_competencia(lines: list[tuple[int, str]]) -> list[Row]:
    rows: list[Row] = []
    current_category: str | None = None
    known_brands = [
        "More Products",
        "Afix",
        "Tesa",
        "Topex",
        "Induferca",
        "Algreco",
        "Sika",
        "Soudal",
        "Pegaucho",
        "Preflex",
        "Durman",
        "Pavco",
    ]

    for page, line in lines:
        if page not in (1, 2):
            continue
        category = category_from_line(line)
        if category:
            current_category = category
            continue
        pref_category, remainder = strip_category_prefix(line)
        if pref_category:
            current_category = pref_category
            line = remainder
        if should_skip(line):
            continue

        match = re.match(r"^(?P<sku>\d{3,8})\s+(?P<body>.+)$", line)
        if not match:
            if rows and not re.search(r"\d{3,8}", line):
                rows[-1].producto = clean_spaces(f"{rows[-1].producto} {line}")
            continue

        body = match.group("body")
        brand = ""
        product = body
        for candidate in sorted(known_brands, key=len, reverse=True):
            if body.lower().startswith(candidate.lower() + " "):
                brand = candidate
                product = body[len(candidate) :].strip()
                break
        if not brand:
            parts = body.split(maxsplit=1)
            brand = parts[0]
            product = parts[1] if len(parts) > 1 else ""

        rows.append(
            Row(
                fuente="sodimac_competencia",
                retailer_base="Homecenter/Sodimac",
                categoria=current_category,
                sku=match.group("sku"),
                marca=brand,
                producto=clean_spaces(product),
                grupo="Competencia",
                pagina_pdf=page,
            )
        )

    return rows


def parse_sodimac_henkel(lines: list[tuple[int, str]]) -> list[Row]:
    rows: list[Row] = []
    current_category: str | None = None

    for page, line in lines:
        if page not in (3, 4):
            continue
        category = category_from_line(line)
        if category:
            current_category = category
            continue
        pref_category, remainder = strip_category_prefix(line)
        if pref_category:
            current_category = pref_category
            line = remainder
        if should_skip(line):
            continue

        match = re.match(r"^(?P<sku>\d{3,8})\s+(?P<producto>.+)$", line)
        if match:
            rows.append(
                Row(
                    fuente="sodimac_marca_propia",
                    retailer_base="Homecenter/Sodimac",
                    categoria=current_category,
                    sku=match.group("sku"),
                    marca="Henkel",
                    producto=clean_spaces(match.group("producto")),
                    grupo="Henkel",
                    pagina_pdf=page,
                )
            )
        elif rows and not re.search(r"\d{3,8}", line):
            rows[-1].producto = clean_spaces(f"{rows[-1].producto} {line}")

    return rows


def build_master(df: pd.DataFrame) -> pd.DataFrame:
    priority = {"planometria": 1, "sodimac_marca_propia": 2, "sodimac_competencia": 3}
    enriched = df.copy()
    enriched["_priority"] = enriched["fuente"].map(priority).fillna(9)
    enriched = enriched.sort_values(["sku", "_priority"])
    master = enriched.drop_duplicates("sku", keep="first").drop(columns=["_priority"])
    master.insert(0, "id_sku", range(1, len(master) + 1))
    master["url_homecenter"] = ""
    master["url_exito"] = ""
    master["estado_url_homecenter"] = "pendiente"
    master["estado_url_exito"] = "pendiente"
    return master.sort_values(["grupo", "categoria", "marca", "sku"]).reset_index(drop=True)


def main() -> None:
    lines = extract_lines()
    all_rows = [
        *parse_sodimac_competencia(lines),
        *parse_sodimac_henkel(lines),
        *parse_planogram(lines),
    ]
    if not all_rows:
        raise SystemExit("No se extrajeron SKUs del PDF.")

    raw_df = pd.DataFrame([row.__dict__ for row in all_rows])
    master_df = build_master(raw_df)
    raw_text_df = pd.DataFrame(lines, columns=["pagina_pdf", "linea"])

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(OUT_PATH, engine="openpyxl") as writer:
        master_df.to_excel(writer, index=False, sheet_name="maestra_skus")
        raw_df[raw_df["fuente"] == "planometria"].to_excel(writer, index=False, sheet_name="planometria")
        raw_df[raw_df["fuente"] == "sodimac_competencia"].to_excel(writer, index=False, sheet_name="sodimac_competencia")
        raw_df[raw_df["fuente"] == "sodimac_marca_propia"].to_excel(writer, index=False, sheet_name="sodimac_henkel")
        raw_text_df.to_excel(writer, index=False, sheet_name="texto_pdf")

    print(f"Archivo generado: {OUT_PATH}")
    print(f"Filas extraidas: {len(raw_df)}")
    print(f"SKUs unicos: {len(master_df)}")
    print(master_df.groupby(["grupo"]).size().to_string())


if __name__ == "__main__":
    main()
