from __future__ import annotations

import argparse
import html
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.drawing.line import LineProperties
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

import historial
from scrape_homecenter_henkel import segment_key


REPORTS_DIR = historial.ROOT / "output" / "informes"
WEEK = timedelta(days=7)
TREND_WEEKS = 4
INCOMPLETE_CAPTURE_RATIO = 0.8
PERSISTENT_OFFER_SHARE = 0.6
# Funciona igual con capturas diarias o semanales: se exige un periodo cubierto, no un numero de dias capturados.
MIN_SPAN_FOR_PERSISTENCE = 14
MIN_CAPTURES_FOR_PERSISTENCE = 3
MIN_SPAN_FOR_NO_OFFERS = 21
MAIN_BRAND_COUNT = 3
OTHER_BRANDS = "Otras marcas"
TOTAL_LABEL = "Total Henkel"

MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
MONTHS_LONG = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
INSIGHT_TOPICS = ["Resumen", "Ofertas", "Precios", "Competencia", "Promociones por cantidad", "Portafolio y stock"]
WEEKDAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]

# Paleta categorica validada (dataviz): orden fijo, el color sigue a la marca.
SERIES_COLORS = ["2A78D6", "EB6834", "1BAF7A", "EDA100"]
BRAND_COLOR_ORDER = ["Loctite", "Pattex", "Sista"]
INK = "0B0B0B"
INK_SECONDARY = "52514E"
HAIRLINE = "E1E0D9"
HEADER_FILL = "1C5CAB"
OFFER_FILL = "CDE2FB"
WARNING_FILL = "FFF4D6"

NOVELTY_ORDER = [
    "Oferta nueva",
    "Oferta terminada",
    "Oferta modificada",
    "Oferta relámpago",
    "Subió precio normal",
    "Bajó precio normal",
    "Promo por cantidad nueva",
    "Promo por cantidad terminada",
    "Producto nuevo",
    "Producto retirado",
    "Agotado",
    "Repuesto",
    "Quiebre de stock temporal",
]


# ---------- formato ----------

def short_date(day: date | datetime | None) -> str:
    if day is None or pd.isna(day):
        return "-"
    return f"{day.day}-{MONTHS[day.month - 1]}"


def long_date(day: date) -> str:
    return f"{WEEKDAYS[day.weekday()]} {day.day} de {MONTHS_LONG[day.month - 1]} de {day.year}"


def money(value: Any) -> str:
    if value is None or pd.isna(value):
        return "-"
    return "$" + f"{value:,.0f}".replace(",", ".")


def pct(value: Any, decimals: int = 1) -> str:
    if value is None or pd.isna(value):
        return "-"
    return f"{value:.{decimals}f}".replace(".", ",") + "%"


def signed(value: Any, suffix: str = "", decimals: int = 0) -> str:
    if value is None or pd.isna(value):
        return "-"
    rounded = round(value, decimals)
    text = f"{abs(rounded):.{decimals}f}".replace(".", ",")
    sign = "+" if rounded > 0 else ("-" if rounded < 0 else "")
    return f"{sign}{text}{suffix}"


def short_name(name: Any, limit: int = 48) -> str:
    text = str(name or "")
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def plural(count: int, singular: str, plural_form: str) -> str:
    return f"{count} {singular if count == 1 else plural_form}"


def grouped(insights: list[tuple[str, str]]) -> list[tuple[str, list[str]]]:
    return [(topic, [text for item_topic, text in insights if item_topic == topic]) for topic in INSIGHT_TOPICS if any(t == topic for t, _ in insights)]


def name_list(names: list[str], limit: int = 3) -> str:
    shown = names[:limit]
    rest = len(names) - len(shown)
    return ", ".join(shown) + (f" y {rest} más" if rest > 0 else "")


# ---------- datos ----------

def prepare(captures: pd.DataFrame) -> pd.DataFrame:
    if captures.empty:
        return captures
    df = captures[captures["encontrado"] == True].copy()  # noqa: E712
    # Las capturas anteriores a la competencia no tienen columna grupo: eran solo Henkel.
    df["grupo"] = df["grupo"].fillna("Henkel") if "grupo" in df.columns else "Henkel"
    for column in ("segmento", "proveedor", "contenido", "promo_descripcion"):
        if column not in df.columns:
            df[column] = None
    df["fecha"] = df["fecha_captura"].dt.date
    df["en_oferta"] = df["promo_tipo"].fillna("sin_descuento") != "sin_descuento"
    df["descuento_efectivo"] = df["descuento_pct"].fillna(df["descuento_cmr_pct"])
    df["tiene_promo_cantidad"] = df["promo_cantidad_minima"].notna()
    df["agotado"] = df["stock_estado"] == "agotado"
    return df


def daily(df: pd.DataFrame) -> pd.DataFrame:
    return df.sort_values("fecha_captura").drop_duplicates(["product_id", "fecha"], keep="last")


@dataclass
class Snapshot:
    data: pd.DataFrame
    moment: datetime | None

    @property
    def empty(self) -> bool:
        return self.data.empty


def snapshot_at(df: pd.DataFrame, limit: datetime) -> Snapshot:
    runs = df.groupby("run_id")["fecha_captura"].min().sort_values()
    eligible = runs[runs <= limit]
    if eligible.empty:
        return Snapshot(df.iloc[0:0], None)
    run_id = eligible.index[-1]
    data = df[df["run_id"] == run_id].drop_duplicates("product_id", keep="last")
    return Snapshot(data, eligible.iloc[-1].to_pydatetime())


def previous_capture(df: pd.DataFrame, current: Snapshot) -> Snapshot:
    """Captura inmediatamente anterior a la actual, de un dia anterior (repetir la captura el mismo dia no cuenta)."""
    if current.empty:
        return Snapshot(df.iloc[0:0], None)
    starts = df.groupby("run_id")["fecha_captura"].min().sort_values()
    eligible = starts[starts.dt.date < current.moment.date()]
    if eligible.empty:
        return Snapshot(df.iloc[0:0], None)
    run_id = eligible.index[-1]
    data = df[df["run_id"] == run_id].drop_duplicates("product_id", keep="last")
    return Snapshot(data, eligible.iloc[-1].to_pydatetime())


def snapshot_of_run(df: pd.DataFrame, reference: Snapshot) -> Snapshot:
    if reference.empty:
        return Snapshot(df.iloc[0:0], None)
    run_id = reference.data["run_id"].iloc[0]
    return Snapshot(df[df["run_id"] == run_id].drop_duplicates("product_id", keep="last"), reference.moment)


def brand_groups(current: pd.DataFrame) -> dict[str, str]:
    counts = current.groupby("marca")["product_id"].nunique().sort_values(ascending=False)
    ordered = sorted(counts.index, key=lambda brand: (-counts[brand], brand))
    main = ordered[:MAIN_BRAND_COUNT]
    return {brand: (brand if brand in main else OTHER_BRANDS) for brand in ordered}


def kpis(snapshot: Snapshot) -> dict[str, float | None]:
    data = snapshot.data
    if data.empty:
        return {}
    offers = data[data["en_oferta"]]
    return {
        "Productos publicados": float(len(data)),
        "Productos con descuento": float(len(offers)),
        "% del portafolio con descuento": len(offers) / len(data) * 100,
        "Descuento promedio de las ofertas": offers["descuento_efectivo"].mean() if not offers.empty else None,
        "Descuento máximo": offers["descuento_efectivo"].max() if not offers.empty else None,
        "Productos con promo por cantidad": float(data["tiene_promo_cantidad"].sum()),
        "Productos agotados": float(data["agotado"].sum()),
    }


def normal_price_change(current: Snapshot, previous: Snapshot) -> tuple[float | None, int, int]:
    if current.empty or previous.empty:
        return None, 0, 0
    merged = current.data[["product_id", "precio_normal"]].merge(
        previous.data[["product_id", "precio_normal"]], on="product_id", suffixes=("_actual", "_anterior")
    ).dropna()
    merged = merged[merged["precio_normal_anterior"] > 0]
    if merged.empty:
        return None, 0, 0
    change = (merged["precio_normal_actual"] / merged["precio_normal_anterior"] - 1) * 100
    return change.mean(), int((change > 0.05).sum()), int((change < -0.05).sum())


@dataclass
class Novelty:
    tipo: str
    marca: str
    producto: str
    product_id: str
    antes: float | None = None
    ahora: float | None = None
    variacion_pct: float | None = None
    detalle: str = ""
    url: str | None = None


def build_novelties(current: Snapshot, previous: Snapshot, week_daily: pd.DataFrame) -> list[Novelty]:
    if current.empty or previous.empty:
        return []
    now = current.data.set_index("product_id")
    before = previous.data.set_index("product_id")
    items: list[Novelty] = []

    def add(tipo: str, row: pd.Series, **kwargs: Any) -> None:
        items.append(Novelty(tipo, row["marca"], row["nombre"], str(row.name), url=row.get("url"), **kwargs))

    for product_id in now.index.difference(before.index):
        row = now.loc[product_id]
        detail = f"En oferta {pct(row['descuento_efectivo'])}" if row["en_oferta"] else "Precio normal"
        add("Producto nuevo", row, ahora=row["precio_venta"], detalle=detail)
    for product_id in before.index.difference(now.index):
        row = before.loc[product_id]
        add("Producto retirado", row, antes=row["precio_venta"], detalle=f"Visto por última vez en la captura del {short_date(previous.moment)}")

    for product_id in now.index.intersection(before.index):
        a, b = now.loc[product_id], before.loc[product_id]
        if a["en_oferta"] and not b["en_oferta"]:
            until = f" hasta el {short_date(pd.to_datetime(a['promo_fin']))}" if pd.notna(a["promo_fin"]) else ""
            add("Oferta nueva", a, antes=b["precio_venta"], ahora=a["precio_venta"], variacion_pct=-a["descuento_efectivo"], detalle=f"Descuento {pct(a['descuento_efectivo'])}{until}")
        elif b["en_oferta"] and not a["en_oferta"]:
            add("Oferta terminada", a, antes=b["precio_venta"], ahora=a["precio_venta"], detalle=f"Tenía descuento de {pct(b['descuento_efectivo'])}")
        elif a["en_oferta"] and b["en_oferta"] and abs((a["descuento_efectivo"] or 0) - (b["descuento_efectivo"] or 0)) >= 1:
            add("Oferta modificada", a, antes=b["precio_venta"], ahora=a["precio_venta"], detalle=f"El descuento pasó de {pct(b['descuento_efectivo'])} a {pct(a['descuento_efectivo'])}")

        if pd.notna(a["precio_normal"]) and pd.notna(b["precio_normal"]) and a["precio_normal"] != b["precio_normal"]:
            change = (a["precio_normal"] / b["precio_normal"] - 1) * 100
            tipo = "Subió precio normal" if change > 0 else "Bajó precio normal"
            add(tipo, a, antes=b["precio_normal"], ahora=a["precio_normal"], variacion_pct=change, detalle="Precio de lista (sin descuento)")

        promo_a, promo_b = a["promo_adicional"], b["promo_adicional"]
        if pd.notna(promo_a) and (pd.isna(promo_b) or promo_a != promo_b):
            add("Promo por cantidad nueva", a, ahora=a["precio_unitario_promo_cantidad"], detalle=str(promo_a))
        elif pd.isna(promo_a) and pd.notna(promo_b):
            add("Promo por cantidad terminada", a, detalle=f"Tenía: {promo_b}")

        if a["agotado"] and not b["agotado"]:
            add("Agotado", a, detalle="Sin stock en ningún canal")
        elif b["agotado"] and not a["agotado"]:
            add("Repuesto", a, detalle="Vuelve a tener stock")

    in_offer_now = set(now.index[now["en_oferta"]])
    in_offer_before = set(before.index[before["en_oferta"]])
    out_now = set(now.index[now["agotado"]])
    out_before = set(before.index[before["agotado"]])
    for product_id, group in week_daily.groupby("product_id"):
        row = group.sort_values("fecha_captura").iloc[-1].copy()
        row.name = product_id
        offer_days = group[group["en_oferta"]]
        if not offer_days.empty and product_id not in in_offer_now | in_offer_before:
            add(
                "Oferta relámpago",
                row,
                antes=row["precio_normal"],
                ahora=offer_days["precio_venta"].min(),
                variacion_pct=-offer_days["descuento_efectivo"].max(),
                detalle=f"Descuento {pct(offer_days['descuento_efectivo'].max())} del {short_date(offer_days['fecha'].min())} al {short_date(offer_days['fecha'].max())}; no aparece en las capturas semanales",
            )
        out_days = group[group["agotado"]]
        if not out_days.empty and product_id not in out_now | out_before:
            add(
                "Quiebre de stock temporal",
                row,
                detalle=f"Agotado {plural(out_days['fecha'].nunique(), 'día', 'días')}, del {short_date(out_days['fecha'].min())} al {short_date(out_days['fecha'].max())}",
            )

    order = {tipo: index for index, tipo in enumerate(NOVELTY_ORDER)}
    return sorted(items, key=lambda item: (order.get(item.tipo, 99), item.marca, item.producto))


def weekly_trend(df: pd.DataFrame, as_of: datetime, groups: dict[str, str]) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    group_names = list(dict.fromkeys(groups.values())) + [TOTAL_LABEL]
    for weeks_back in range(TREND_WEEKS - 1, -1, -1):
        end = as_of - weeks_back * WEEK
        start = end - WEEK
        window = daily(df[(df["fecha_captura"] > start) & (df["fecha_captura"] <= end)])
        label = f"{short_date(start + timedelta(days=1))} a {short_date(end)}"
        if window.empty:
            continue
        window = window.assign(grupo=window["marca"].map(groups).fillna(OTHER_BRANDS))
        for group_name in group_names:
            part = window if group_name == TOTAL_LABEL else window[window["grupo"] == group_name]
            products = part["product_id"].nunique()
            offers = part[part["en_oferta"]]
            rows.append(
                {
                    "semana": label,
                    "grupo": group_name,
                    "dias_capturados": part["fecha"].nunique(),
                    "productos": products,
                    "productos_con_descuento": offers["product_id"].nunique(),
                    "pct_portafolio_con_descuento": offers["product_id"].nunique() / products * 100 if products else None,
                    "descuento_promedio_pct": offers["descuento_efectivo"].mean() if not offers.empty else None,
                    "productos_promo_cantidad": part.loc[part["tiene_promo_cantidad"], "product_id"].nunique(),
                    "productos_con_quiebre_stock": part.loc[part["agotado"], "product_id"].nunique(),
                }
            )
    return pd.DataFrame(rows)


def product_month_stats(month_daily: pd.DataFrame, current: Snapshot, month_ago: Snapshot) -> pd.DataFrame:
    if current.empty:
        return pd.DataFrame()
    base = month_ago.data.set_index("product_id")["precio_normal"] if not month_ago.empty else pd.Series(dtype=float)
    rows = []
    for product_id, row in current.data.set_index("product_id").iterrows():
        history = month_daily[month_daily["product_id"] == product_id]
        offer_days = history[history["en_oferta"]]
        normal_before = base.get(product_id)
        rows.append(
            {
                "marca": row["marca"],
                "producto": row["nombre"],
                "product_id": product_id,
                "precio_normal_hoy": row["precio_normal"],
                "precio_venta_hoy": row["precio_venta"],
                "precio_normal_hace_4_semanas": normal_before,
                "variacion_precio_normal_pct": (row["precio_normal"] / normal_before - 1) * 100 if normal_before else None,
                "precio_venta_minimo_4_sem": history["precio_venta"].min(),
                "precio_venta_maximo_4_sem": history["precio_venta"].max(),
                "dias_con_descuento": offer_days["fecha"].nunique(),
                "dias_capturados": history["fecha"].nunique(),
                "dias_cubiertos": (history["fecha"].max() - history["fecha"].min()).days + 1 if not history.empty else 0,
                "pct_dias_con_descuento": offer_days["fecha"].nunique() / history["fecha"].nunique() * 100 if not history.empty else None,
                "descuento_maximo_pct": offer_days["descuento_efectivo"].max() if not offer_days.empty else None,
                "ultimo_dia_con_descuento": offer_days["fecha"].max() if not offer_days.empty else None,
                "promo_adicional_hoy": row["promo_adicional"],
                "stock_hoy": row["stock_estado"],
            }
        )
    return pd.DataFrame(rows).sort_values(["marca", "producto"])


def price_history(month_daily: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    if month_daily.empty:
        return pd.DataFrame(), pd.DataFrame()
    keys = ["marca", "producto", "product_id"]
    data = month_daily.rename(columns={"nombre": "producto"})
    data = data.assign(producto=data.groupby("product_id")["producto"].transform("last"))
    prices = data.pivot_table(index=keys, columns="fecha", values="precio_venta", aggfunc="last")
    offers = data.pivot_table(index=keys, columns="fecha", values="en_oferta", aggfunc="last")
    prices.columns = [short_date(day) for day in prices.columns]
    offers.columns = prices.columns
    return prices.reset_index(), offers.reset_index()


# ---------- insights ----------

def competition_by_segment(snapshot_all: pd.DataFrame) -> pd.DataFrame:
    data = snapshot_all.dropna(subset=["segmento"])
    if data.empty or not (data["grupo"] == "Competencia").any():
        return pd.DataFrame()
    data = data.assign(clave=data["segmento"].map(segment_key))
    henkel_keys = set(data.loc[data["grupo"] == "Henkel", "clave"])
    rows = []
    for _, part in data[data["clave"].isin(henkel_keys)].groupby("clave"):
        henkel, rivals = part[part["grupo"] == "Henkel"], part[part["grupo"] == "Competencia"]
        units = part["unidad_medida"].dropna().mode()
        unit = units.iloc[0] if not units.empty else None

        def median_unit_price(frame: pd.DataFrame) -> float | None:
            values = frame.loc[frame["unidad_medida"] == unit, "precio_unidad_medida"].dropna()
            return float(values.median()) if not values.empty else None

        henkel_price, rival_price = median_unit_price(henkel), median_unit_price(rivals)
        rival_offers = rivals[rivals["en_oferta"]]
        rows.append(
            {
                "segmento": part["segmento"].mode().iloc[0],
                "productos_henkel": len(henkel),
                "productos_competencia": len(rivals),
                "marcas_competencia": ", ".join(f"{brand} ({count})" for brand, count in rivals["marca"].value_counts().head(4).items()),
                "unidad_medida": unit.lower() if isinstance(unit, str) else None,
                "precio_unidad_mediana_henkel": henkel_price,
                "precio_unidad_mediana_competencia": rival_price,
                "brecha_precio_unidad_pct": (henkel_price / rival_price - 1) * 100 if henkel_price and rival_price else None,
                "pct_con_descuento_henkel": henkel["en_oferta"].mean() * 100 if len(henkel) else None,
                "pct_con_descuento_competencia": rivals["en_oferta"].mean() * 100 if len(rivals) else None,
                "descuento_maximo_competencia_pct": rival_offers["descuento_efectivo"].max() if not rival_offers.empty else None,
                "promo_cantidad_competencia": int(rivals["tiene_promo_cantidad"].sum()),
            }
        )
    return pd.DataFrame(rows).sort_values(["productos_competencia", "segmento"], ascending=[False, True])


def build_competition_offers(rivals: Snapshot) -> pd.DataFrame:
    data = rivals.data
    if data.empty:
        return pd.DataFrame()
    active = data[data["en_oferta"] | data["tiene_promo_cantidad"]]
    table = active.rename(
        columns={"nombre": "producto", "descuento_efectivo": "descuento_pct_efectivo", "promo_fin": "vigente_hasta", "promo_adicional": "promo_por_cantidad"}
    )[
        [
            "marca",
            "proveedor",
            "producto",
            "segmento",
            "product_id",
            "precio_normal",
            "precio_venta",
            "precio_cmr",
            "descuento_pct_efectivo",
            "vigente_hasta",
            "promo_por_cantidad",
            "promo_descripcion",
            "precio_unidad_medida",
            "unidad_medida",
            "url",
        ]
    ].rename(columns={"descuento_pct_efectivo": "descuento_pct"})
    return table.sort_values(["descuento_pct", "marca"], ascending=[False, True], na_position="last")


def competition_insights(
    segments: pd.DataFrame, rivals: Snapshot, henkel: Snapshot, rival_novelties: list[Novelty]
) -> list[str]:
    if segments.empty or rivals.empty:
        return []
    lines = []
    rival_pct = rivals.data["en_oferta"].mean() * 100
    henkel_pct = henkel.data["en_oferta"].mean() * 100 if not henkel.empty else None
    brands = rivals.data["marca"].value_counts()
    lines.append(
        f"En los {len(segments)} segmentos donde está Henkel hay {len(rivals.data)} productos de la competencia de {len(brands)} marcas; "
        f"el {pct(rival_pct)} tiene descuento hoy, frente al {pct(henkel_pct)} de Henkel."
    )
    lines.append(f"Competidores con más productos en esos segmentos: {name_list([f'{brand} ({count})' for brand, count in brands.items()], 4)}.")

    gaps = segments[(segments["productos_competencia"] >= 2) & segments["brecha_precio_unidad_pct"].notna()]
    if not gaps.empty:
        high = gaps.sort_values("brecha_precio_unidad_pct", ascending=False).iloc[0]
        low = gaps.sort_values("brecha_precio_unidad_pct").iloc[0]
        unit = f"/{high['unidad_medida']}" if high["unidad_medida"] else ""
        if high["brecha_precio_unidad_pct"] > 0:
            lines.append(
                f"Mayor brecha de precio: en {high['segmento'].lower()}, la mediana de Henkel es {money(high['precio_unidad_mediana_henkel'])}{unit} "
                f"frente a {money(high['precio_unidad_mediana_competencia'])}{unit} de la competencia ({signed(high['brecha_precio_unidad_pct'], '%', 1)})."
            )
        if low["brecha_precio_unidad_pct"] < 0:
            unit = f"/{low['unidad_medida']}" if low["unidad_medida"] else ""
            lines.append(
                f"Segmento donde Henkel es más barato: {low['segmento'].lower()}, {money(low['precio_unidad_mediana_henkel'])}{unit} "
                f"frente a {money(low['precio_unidad_mediana_competencia'])}{unit} ({signed(low['brecha_precio_unidad_pct'], '%', 1)})."
            )

    offers = rivals.data[rivals.data["en_oferta"]].sort_values("descuento_efectivo", ascending=False)
    if not offers.empty:
        top = offers.iloc[0]
        lines.append(
            f"Mayor descuento de la competencia hoy: {short_name(top['nombre'], 45)} ({top['marca']}, {str(top['segmento']).lower()}), "
            f"{pct(top['descuento_efectivo'])} ({money(top['precio_normal'])} a {money(top['precio_venta'])})."
        )
    new_offers = [item for item in rival_novelties if item.tipo in ("Oferta nueva", "Oferta relámpago")]
    if new_offers:
        listed = [f"{short_name(item.producto, 35)} ({item.marca}, {signed(item.variacion_pct, '%', 1)})" for item in new_offers]
        lines.append(f"{plural(len(new_offers), 'oferta nueva', 'ofertas nuevas')} de la competencia esta semana: {name_list(listed)}.")
    price_moves = [item for item in rival_novelties if item.tipo in ("Subió precio normal", "Bajó precio normal")]
    if price_moves:
        listed = [f"{short_name(item.producto, 35)} ({item.marca}, {signed(item.variacion_pct, '%', 1)})" for item in price_moves]
        lines.append(f"La competencia cambió el precio normal de {plural(len(price_moves), 'producto', 'productos')}: {name_list(listed)}.")
    qty = rivals.data[rivals.data["tiene_promo_cantidad"]]
    if not qty.empty:
        lines.append(f"{plural(len(qty), 'producto', 'productos')} de la competencia con promoción por cantidad (ej. {short_name(qty.iloc[0]['nombre'], 35)} de {qty.iloc[0]['marca']}: \"{qty.iloc[0]['promo_adicional']}\").")
    return lines


def build_insights(
    current: Snapshot,
    previous: Snapshot,
    month_ago: Snapshot,
    novelties: list[Novelty],
    trend: pd.DataFrame,
    product_stats: pd.DataFrame,
    as_of: datetime,
) -> tuple[list[str], list[tuple[str, str]]]:
    warnings: list[str] = []
    insights: list[tuple[str, str]] = []

    def add(topic: str, text: str) -> None:
        insights.append((topic, text))
    by_type: dict[str, list[Novelty]] = {}
    for item in novelties:
        by_type.setdefault(item.tipo, []).append(item)

    if previous.empty:
        warnings.append("Primera semana con datos: todavía no hay una captura anterior para comparar.")
    elif len(current.data) < INCOMPLETE_CAPTURE_RATIO * len(previous.data):
        warnings.append(
            f"La captura de hoy trae {len(current.data)} productos frente a {len(previous.data)} la semana pasada. "
            "Puede estar incompleta: revisar antes de sacar conclusiones."
        )

    now, before = kpis(current), kpis(previous)
    if now:
        n_now = int(now["Productos con descuento"])
        text = f"Hoy hay {n_now} productos Henkel con descuento ({pct(now['% del portafolio con descuento'])} del portafolio de {int(now['Productos publicados'])})"
        if before:
            n_before = int(before["Productos con descuento"])
            comparison = "los mismos que" if n_now == n_before else ("más que" if n_now > n_before else "menos que")
            text += f", {comparison} {previous_label(current, previous, 'la')} ({n_before})"
        add("Resumen", text + ".")

    def describe(items: list[Novelty], with_discount: bool = True) -> list[str]:
        return [
            f"{short_name(item.producto, 50)} ({signed(item.variacion_pct, '%', 1) if with_discount and item.variacion_pct is not None else item.marca})"
            for item in items
        ]

    if by_type.get("Oferta nueva"):
        items = sorted(by_type["Oferta nueva"], key=lambda item: item.variacion_pct or 0)
        add("Ofertas", f"{plural(len(items), 'oferta nueva', 'ofertas nuevas')} esta semana: {name_list(describe(items))}.")
    if by_type.get("Oferta terminada"):
        items = by_type["Oferta terminada"]
        verb = "terminó" if len(items) == 1 else "terminaron"
        add("Ofertas", f"{plural(len(items), 'oferta', 'ofertas')} {verb}: {name_list([short_name(item.producto, 40) for item in items])}.")
    if by_type.get("Oferta relámpago"):
        items = by_type["Oferta relámpago"]
        details = [f"{short_name(item.producto, 40)} ({item.detalle.split(';')[0].lower()})" for item in items]
        add("Ofertas", f"Ofertas relámpago que no aparecen en las capturas semanales: {name_list(details)}.")

    if not current.empty:
        offers = current.data[current.data["en_oferta"]].sort_values("descuento_efectivo", ascending=False)
        if not offers.empty:
            top = offers.iloc[0]
            add("Ofertas", 
                f"Mayor descuento vigente: {short_name(top['nombre'], 45)}, {pct(top['descuento_efectivo'])} "
                f"({money(top['precio_normal'])} a {money(top['precio_venta'])})."
            )
            ends = pd.to_datetime(offers["promo_fin"], errors="coerce")
            soon = offers[(ends.notna()) & (ends <= as_of + WEEK)]
            if not soon.empty:
                listed = [f"{short_name(row.nombre, 40)} ({short_date(pd.to_datetime(row.promo_fin))})" for row in soon.itertuples()]
                verb = "vence" if len(soon) == 1 else "vencen"
                add("Ofertas", f"{plural(len(soon), 'oferta', 'ofertas')} {verb} en los próximos 7 días: {name_list(listed)}.")

    for tipo, verb in (("Subió precio normal", "Subió"), ("Bajó precio normal", "Bajó")):
        items = by_type.get(tipo) or []
        if items:
            average = sum(item.variacion_pct or 0 for item in items) / len(items)
            listed = [f"{short_name(item.producto, 40)} ({signed(item.variacion_pct, '%', 1)})" for item in items]
            add("Precios", f"{verb} el precio normal de {plural(len(items), 'producto', 'productos')}, en promedio {signed(average, '%', 1)}: {name_list(listed)}.")

    month_change, ups, downs = normal_price_change(current, month_ago)
    if month_change is not None:
        add("Precios", 
            f"Frente a hace 4 semanas, el precio normal de los mismos productos varió en promedio {signed(month_change, '%', 2)} "
            f"({ups} {'subió' if ups == 1 else 'subieron'}, {downs} {'bajó' if downs == 1 else 'bajaron'})."
        )

    if not product_stats.empty:
        persistent = product_stats[
            (product_stats["dias_cubiertos"] >= MIN_SPAN_FOR_PERSISTENCE)
            & (product_stats["dias_capturados"] >= MIN_CAPTURES_FOR_PERSISTENCE)
            & (product_stats["pct_dias_con_descuento"] >= PERSISTENT_OFFER_SHARE * 100)
        ]
        for row in persistent.itertuples():
            add(
                "Ofertas",
                f"{short_name(row.producto, 45)} tuvo descuento en {row.dias_con_descuento} de {row.dias_capturados} capturas "
                f"de las últimas {TREND_WEEKS} semanas: el descuento podría estar funcionando como precio habitual.",
            )

    if not current.empty:
        qty = current.data[current.data["tiene_promo_cantidad"]]
        if not qty.empty:
            text = f"{plural(len(qty), 'producto', 'productos')} con promoción por cantidad (ej. {short_name(qty.iloc[0]['nombre'], 40)}: \"{qty.iloc[0]['promo_adicional']}\")"
            new_qty = by_type.get("Promo por cantidad nueva") or []
            if new_qty:
                text += f"; nuevas esta semana: {name_list([short_name(item.producto, 40) for item in new_qty])}"
            add("Promociones por cantidad", text + ".")
        if by_type.get("Promo por cantidad terminada"):
            items = by_type["Promo por cantidad terminada"]
            verb = "Terminó" if len(items) == 1 else "Terminaron"
            add("Promociones por cantidad", f"{verb} {plural(len(items), 'promoción', 'promociones')} por cantidad: {name_list([short_name(item.producto, 40) for item in items])}.")

    if not product_stats.empty and product_stats["dias_cubiertos"].max() >= MIN_SPAN_FOR_NO_OFFERS:
        offer_days_by_brand = product_stats.groupby("marca")["dias_con_descuento"].sum()
        without = sorted(offer_days_by_brand[offer_days_by_brand == 0].index)
        if without:
            add("Ofertas", f"Sin ningún descuento directo en las últimas {TREND_WEEKS} semanas: {', '.join(without)}.")
    if not current.empty:
        by_brand = current.data.groupby("marca")["en_oferta"].agg(["sum", "count"])
        by_brand = by_brand[by_brand["sum"] > 0]
        if len(by_brand) > 0:
            leader = (by_brand["sum"] / by_brand["count"]).sort_values(ascending=False).index[0]
            share = by_brand.loc[leader, "sum"] / by_brand.loc[leader, "count"] * 100
            add("Resumen", 
                f"{leader} es la marca con más actividad promocional hoy: {int(by_brand.loc[leader, 'sum'])} de "
                f"{int(by_brand.loc[leader, 'count'])} productos con descuento ({pct(share)})."
            )

    for tipo, label in (("Producto nuevo", "Productos nuevos en la página"), ("Producto retirado", "Productos que ya no aparecen")):
        items = by_type.get(tipo) or []
        if items:
            add("Portafolio y stock", f"{label}: {name_list([short_name(item.producto, 45) for item in items])}.")
    stock_items = (by_type.get("Agotado") or []) + (by_type.get("Quiebre de stock temporal") or [])
    if stock_items:
        add("Portafolio y stock", f"Problemas de stock en la semana: {name_list([f'{short_name(item.producto, 40)} ({item.detalle.lower()})' for item in stock_items])}.")
    insights = [(topic, text.replace("….", "…")) for topic, text in insights]
    return warnings, insights


# ---------- salida Excel ----------

def number_format_for(column: str) -> str | None:
    lowered = column.lower()
    if "pct" in lowered or lowered.startswith("%"):
        return '0.0"%"'
    if lowered.startswith(("precio", "ahorro")) or lowered in ("antes", "ahora"):
        return '"$"#,##0'
    return None


def style_table(ws: Worksheet, header_row: int = 1, first_col: int = 1, widths: dict[str, int] | None = None) -> None:
    thin = Side(style="thin", color=HAIRLINE)
    for cell in ws[header_row][first_col - 1 :]:
        if cell.value is None:
            continue
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=HEADER_FILL)
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    ws.row_dimensions[header_row].height = 32
    for col_index, cell in enumerate(ws[header_row][first_col - 1 :], start=first_col):
        if cell.value is None:
            continue
        header = str(cell.value)
        fmt = number_format_for(header)
        letter = get_column_letter(col_index)
        values = [ws.cell(row=row, column=col_index).value for row in range(header_row + 1, ws.max_row + 1)]
        longest = max([len(str(value)) for value in values if value is not None] + [len(header) * 0.7, 8])
        ws.column_dimensions[letter].width = (widths or {}).get(header, min(max(longest + 2, 10), 60))
        for row in range(header_row + 1, ws.max_row + 1):
            target = ws.cell(row=row, column=col_index)
            target.border = Border(bottom=thin)
            if fmt and isinstance(target.value, (int, float)):
                target.number_format = fmt
    ws.freeze_panes = ws.cell(row=header_row + 1, column=first_col)
    if ws.max_row > header_row:
        ws.auto_filter.ref = f"{get_column_letter(first_col)}{header_row}:{get_column_letter(ws.max_column)}{ws.max_row}"


def write_summary_sheet(ws: Worksheet, report: Report) -> None:
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 44
    for letter in "BCDEF":
        ws.column_dimensions[letter].width = 17
    ws["A1"] = "Informe semanal Henkel en Homecenter"
    ws["A1"].font = Font(size=16, bold=True, color=INK)
    ws["A2"] = report.subtitle
    ws["A2"].font = Font(color=INK_SECONDARY)
    header_row = 4
    for col, value in enumerate(report.kpi_table.columns, start=1):
        ws.cell(row=header_row, column=col, value=value)
    for offset, values in enumerate(report.kpi_table.itertuples(index=False), start=1):
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=header_row + offset, column=col, value=None if pd.isna(value) else value)
            indicator = report.kpi_table.iloc[offset - 1, 0]
            if col > 1 and isinstance(cell.value, (int, float)):
                is_level = "%" in indicator or "Descuento" in indicator
                is_change = "Variación" in indicator
                if col in (4, 6):
                    cell.number_format = '+0.0" pp";-0.0" pp";0.0" pp"' if is_level else ('+0.0"%";-0.0"%";0.0"%"' if is_change else "+0;-0;0")
                else:
                    cell.number_format = '0.0"%"' if is_level or is_change else "0"
    thin = Side(style="thin", color=HAIRLINE)
    for col in range(1, len(report.kpi_table.columns) + 1):
        cell = ws.cell(row=header_row, column=col)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=HEADER_FILL)
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        for offset in range(1, len(report.kpi_table) + 1):
            ws.cell(row=header_row + offset, column=col).border = Border(bottom=thin)
    ws.row_dimensions[header_row].height = 32

    row = header_row + len(report.kpi_table) + 2
    sections = [("Alertas de calidad de datos", report.warnings)] + [
        (f"Lo más importante: {topic.lower()}", texts) for topic, texts in grouped(report.insights)
    ]
    for title, lines in sections:
        if not lines:
            continue
        ws.cell(row=row, column=1, value=title).font = Font(size=13, bold=True, color=INK)
        row += 1
        for line in lines:
            ws.cell(row=row, column=1, value=f"• {line}")
            ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=6)
            ws.cell(row=row, column=1).alignment = Alignment(wrap_text=True, vertical="top")
            ws.row_dimensions[row].height = 15 * max(1, len(line) // 150 + 1)
            row += 1
        row += 1
    ws.cell(row=row, column=1, value="Hojas: marcas · competencia_segmentos · competencia_ofertas · competencia_novedades · ofertas_vigentes · novedades_semana · tendencia_4_semanas · productos_4_semanas · historial_precios · detalle_hoy (Henkel y competencia, filtrable por grupo y segmento)").font = Font(color=INK_SECONDARY, italic=True)


def color_slot(group: str) -> int:
    if group in BRAND_COLOR_ORDER:
        return BRAND_COLOR_ORDER.index(group)
    return len(SERIES_COLORS) - 1


def style_chart(chart: LineChart | BarChart, title: str) -> None:
    chart.title = title
    chart.height, chart.width = 9.5, 20
    chart.legend.position = "r"
    chart.x_axis.delete = False
    chart.y_axis.delete = False
    chart.y_axis.majorGridlines.spPr = GraphicalProperties(ln=LineProperties(solidFill=HAIRLINE))
    chart.y_axis.spPr = GraphicalProperties(ln=LineProperties(noFill=True))
    chart.x_axis.spPr = GraphicalProperties(ln=LineProperties(solidFill="C3C2B7"))


def write_trend_sheet(ws: Worksheet, trend: pd.DataFrame) -> None:
    if trend.empty:
        return
    pivot = trend.pivot_table(index="semana", columns="grupo", values="pct_portafolio_con_descuento", aggfunc="first", sort=False)
    groups = sorted((column for column in dict.fromkeys(trend["grupo"]) if column != TOTAL_LABEL), key=lambda group: (color_slot(group), group))
    pivot = pivot.reindex(columns=groups).fillna(0)
    totals = trend[trend["grupo"] == TOTAL_LABEL].set_index("semana")

    start_col = len(trend.columns) + 2
    ws.cell(row=1, column=start_col, value="semana")
    for index, group in enumerate(groups, start=1):
        ws.cell(row=1, column=start_col + index, value=group)
    ws.cell(row=1, column=start_col + len(groups) + 1, value="Productos con descuento (total)")
    for row_index, (week, values) in enumerate(pivot.iterrows(), start=2):
        ws.cell(row=row_index, column=start_col, value=week)
        for index, group in enumerate(groups, start=1):
            cell = ws.cell(row=row_index, column=start_col + index, value=float(values[group]))
            cell.number_format = '0.0"%"'
        ws.cell(row=row_index, column=start_col + len(groups) + 1, value=int(totals.loc[week, "productos_con_descuento"]))
    for col in range(start_col, start_col + len(groups) + 2):
        header = ws.cell(row=1, column=col)
        header.font = Font(bold=True, color="FFFFFF")
        header.fill = PatternFill("solid", fgColor=HEADER_FILL)
        header.alignment = Alignment(wrap_text=True)
        ws.column_dimensions[get_column_letter(col)].width = 16

    n_weeks = len(pivot)
    categories = Reference(ws, min_col=start_col, min_row=2, max_row=1 + n_weeks)
    line = LineChart()
    for index, group in enumerate(groups, start=1):
        line.add_data(Reference(ws, min_col=start_col + index, min_row=1, max_row=1 + n_weeks), titles_from_data=True)
        series = line.series[-1]
        color = SERIES_COLORS[color_slot(group)]
        series.graphicalProperties.line.solidFill = color
        series.graphicalProperties.line.width = 22000
        series.marker.symbol = "circle"
        series.marker.size = 7
        series.marker.graphicalProperties.solidFill = color
        series.marker.graphicalProperties.line.solidFill = "FFFFFF"
        series.smooth = False
    line.set_categories(categories)
    style_chart(line, "% del portafolio con descuento, por marca y semana")
    line.y_axis.number_format = '0"%"'
    line.y_axis.scaling.min = 0
    ws.add_chart(line, f"{get_column_letter(start_col)}{n_weeks + 4}")

    bar = BarChart()
    bar.add_data(Reference(ws, min_col=start_col + len(groups) + 1, min_row=1, max_row=1 + n_weeks), titles_from_data=True)
    bar.series[0].graphicalProperties.solidFill = SERIES_COLORS[0]
    bar.series[0].graphicalProperties.line.noFill = True
    bar.gapWidth = 120
    bar.set_categories(categories)
    style_chart(bar, "Productos Henkel con descuento, por semana")
    bar.legend = None
    bar.y_axis.scaling.min = 0
    ws.add_chart(bar, f"{get_column_letter(start_col)}{n_weeks + 24}")


def shade_offers(ws: Worksheet, offers: pd.DataFrame, first_data_col: int) -> None:
    fill = PatternFill("solid", fgColor=OFFER_FILL)
    for row_offset, values in enumerate(offers.iloc[:, first_data_col - 1 :].itertuples(index=False), start=2):
        for col_offset, flag in enumerate(values, start=first_data_col):
            if flag is True or flag == 1:
                ws.cell(row=row_offset, column=col_offset).fill = fill
    legend_row = ws.max_row + 2
    ws.cell(row=legend_row, column=1, value="Celda azul = ese día el producto tenía descuento. Valores = precio de venta en COP.").font = Font(italic=True, color=INK_SECONDARY)
    ws.cell(row=legend_row, column=1).fill = fill


def write_excel(report: Report, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        pd.DataFrame().to_excel(writer, sheet_name="resumen", index=False)
        sheets = {
            "marcas": report.brand_table,
            "competencia_segmentos": report.competition_segments,
            "competencia_ofertas": report.competition_offers,
            "competencia_novedades": report.competition_novelties,
            "ofertas_vigentes": report.offers_table,
            "novedades_semana": report.novelties_table,
            "tendencia_4_semanas": report.trend,
            "productos_4_semanas": report.product_stats,
            "historial_precios": report.price_history,
            "detalle_hoy": report.detail,
        }
        for name, frame in sheets.items():
            frame.to_excel(writer, sheet_name=name, index=False)

        book = writer.book
        write_summary_sheet(book["resumen"], report)
        for name, frame in sheets.items():
            if not frame.empty:
                style_table(book[name], widths={"url": 45, "producto": 55})
        write_trend_sheet(book["tendencia_4_semanas"], report.trend)
        if not report.price_history.empty:
            shade_offers(book["historial_precios"], report.price_offers, 4)
            history_ws = book["historial_precios"]
            for col in range(4, history_ws.max_column + 1):
                history_ws.column_dimensions[get_column_letter(col)].width = 10
                for row in range(2, len(report.price_history) + 2):
                    history_ws.cell(row=row, column=col).number_format = '"$"#,##0'
        for name in sheets:
            book[name].sheet_view.zoomScale = 90


# ---------- salida HTML (cuerpo del correo) ----------

def html_table(headers: list[str], rows: list[list[str]], align_right: set[int] | None = None) -> str:
    align_right = align_right or set()
    head = "".join(
        f'<th style="text-align:{"right" if i in align_right else "left"};padding:6px 8px;background:#{HEADER_FILL};color:#ffffff;font-weight:600;font-size:12px;">{html.escape(h)}</th>'
        for i, h in enumerate(headers)
    )
    body = "".join(
        "<tr>"
        + "".join(
            f'<td style="text-align:{"right" if i in align_right else "left"};padding:6px 8px;border-bottom:1px solid #{HAIRLINE};font-size:13px;color:#{INK};{"white-space:nowrap;" if len(str(value)) <= 12 else ""}">{html.escape(str(value))}</td>'
            for i, value in enumerate(row)
        )
        + "</tr>"
        for row in rows
    )
    return f'<table cellpadding="0" cellspacing="0" style="border-collapse:collapse;width:100%;margin:6px 0 18px 0;"><tr>{head}</tr>{body}</table>'


def section_title(text: str) -> str:
    return f'<h2 style="font-size:16px;color:#{INK};margin:22px 0 6px 0;">{html.escape(text)}</h2>'


def build_html(report: Report) -> str:
    parts = [
        f'<div style="font-family:Segoe UI,Arial,sans-serif;max-width:760px;color:#{INK};">',
        f'<h1 style="font-size:20px;margin:0 0 2px 0;">Informe semanal Henkel en Homecenter</h1>',
        f'<p style="margin:0 0 14px 0;color:#{INK_SECONDARY};font-size:13px;">{html.escape(report.subtitle)}</p>',
    ]
    for warning in report.warnings:
        parts.append(f'<p style="background:#{WARNING_FILL};border-left:4px solid #FAB219;padding:8px 10px;font-size:13px;margin:0 0 8px 0;"><b>&#9888; Revisar:</b> {html.escape(warning)}</p>')

    kpi_rows = []
    for values in report.kpi_table.itertuples(index=False):
        indicator = values[0]
        is_pct = "%" in indicator or "Descuento" in indicator or "Variación" in indicator
        fmt_value = (lambda v: pct(v)) if is_pct else (lambda v: "-" if v is None or pd.isna(v) else f"{v:.0f}")
        fmt_delta = (lambda v: signed(v, " pp" if "%" in indicator or "Descuento" in indicator else "%", 1)) if is_pct else (lambda v: signed(v))
        kpi_rows.append([indicator, fmt_value(values[1]), fmt_value(values[2]), fmt_delta(values[3]), fmt_value(values[4]), fmt_delta(values[5])])
    parts.append(section_title("Indicadores"))
    parts.append(html_table(list(report.kpi_table.columns), kpi_rows, align_right={1, 2, 3, 4, 5}))

    parts.append(section_title("Lo más importante"))
    for topic, texts in grouped(report.insights):
        parts.append(f'<p style="margin:10px 0 2px 0;font-size:13px;font-weight:600;color:#{INK_SECONDARY};">{html.escape(topic)}</p>')
        parts.append('<ul style="margin:2px 0 8px 18px;padding:0;font-size:13px;line-height:1.5;">')
        parts.extend(f"<li style=\"margin-bottom:3px;\">{html.escape(text)}</li>" for text in texts)
        parts.append("</ul>")

    if not report.offers_table.empty:
        parts.append(section_title("Ofertas y promociones vigentes"))
        rows = [
            [
                row.marca,
                short_name(row.producto, 42),
                money(row.precio_normal),
                money(row.precio_venta),
                pct(row.descuento_pct) if pd.notna(row.descuento_pct) else "-",
                short_date(pd.to_datetime(row.vigente_hasta)) if pd.notna(row.vigente_hasta) else "-",
                row.promo_por_cantidad if pd.notna(row.promo_por_cantidad) else "",
            ]
            for row in report.offers_table.head(15).itertuples()
        ]
        parts.append(html_table(["Marca", "Producto", "Normal", "Venta", "Desc.", "Hasta", "Promo por cantidad"], rows, align_right={2, 3, 4}))

    if not report.novelties_table.empty:
        parts.append(section_title("Novedades frente a la semana pasada"))
        rows = [
            [
                row.tipo,
                short_name(row.producto, 40),
                money(row.antes),
                money(row.ahora),
                signed(row.variacion_pct, "%", 1) if pd.notna(row.variacion_pct) else "",
                row.detalle,
            ]
            for row in report.novelties_table.head(25).itertuples()
        ]
        parts.append(html_table(["Novedad", "Producto", "Antes", "Ahora", "Var.", "Detalle"], rows, align_right={2, 3, 4}))
        if len(report.novelties_table) > 25:
            parts.append(f'<p style="font-size:12px;color:#{INK_SECONDARY};">Y {len(report.novelties_table) - 25} novedades más en el Excel.</p>')

    if not report.competition_segments.empty:
        parts.append(section_title("Competencia por segmento"))
        rows = []
        for row in report.competition_segments.itertuples():
            unit = f"/{row.unidad_medida}" if isinstance(row.unidad_medida, str) else ""
            prices = (
                f"{money(row.precio_unidad_mediana_henkel)} vs {money(row.precio_unidad_mediana_competencia)}{unit}"
                if pd.notna(row.precio_unidad_mediana_henkel) and pd.notna(row.precio_unidad_mediana_competencia)
                else "-"
            )
            rows.append(
                [
                    row.segmento,
                    f"{row.productos_henkel} / {row.productos_competencia}",
                    prices,
                    signed(row.brecha_precio_unidad_pct, "%", 0) if pd.notna(row.brecha_precio_unidad_pct) else "-",
                    f"{pct(row.pct_con_descuento_henkel, 0)} / {pct(row.pct_con_descuento_competencia, 0)}",
                ]
            )
        parts.append(html_table(["Segmento", "Productos H / C", "Precio mediano por unidad H vs C", "Brecha", "Con descuento H / C"], rows, align_right={1, 2, 3, 4}))
        parts.append(f'<p style="font-size:12px;color:#{INK_SECONDARY};margin-top:-10px;">H = Henkel, C = competencia. Brecha positiva = Henkel más caro por unidad que la mediana de la competencia.</p>')
    if not report.competition_offers.empty:
        offers = report.competition_offers[report.competition_offers["descuento_pct"].notna()].head(10)
        if not offers.empty:
            parts.append(section_title("Ofertas vigentes de la competencia"))
            rows = [
                [row.marca, short_name(row.producto, 40), short_name(row.segmento, 28), money(row.precio_normal), money(row.precio_venta), pct(row.descuento_pct)]
                for row in offers.itertuples()
            ]
            parts.append(html_table(["Marca", "Producto", "Segmento", "Normal", "Venta", "Desc."], rows, align_right={3, 4, 5}))

    total = report.trend[report.trend["grupo"] == TOTAL_LABEL]
    if not total.empty:
        parts.append(section_title(f"Tendencia de las últimas {TREND_WEEKS} semanas (total Henkel)"))
        rows = [
            [row.semana, f"{row.productos_con_descuento}", pct(row.pct_portafolio_con_descuento), pct(row.descuento_promedio_pct), f"{row.productos_promo_cantidad}", f"{row.dias_capturados}"]
            for row in total.itertuples()
        ]
        parts.append(html_table(["Semana", "Con descuento", "% portafolio", "Desc. promedio", "Promo cantidad", "Días capturados"], rows, align_right={1, 2, 3, 4, 5}))

    parts.append(
        f'<p style="font-size:12px;color:#{INK_SECONDARY};margin-top:18px;">Detalle completo, gráficos e historial de precios en el Excel adjunto. '
        "Datos públicos de homecenter.com.co capturados automáticamente; los precios por cantidad se calculan a partir del texto de la promoción.</p></div>"
    )
    return "\n".join(parts)


# ---------- armado ----------

@dataclass
class Report:
    report_day: date
    subtitle: str
    kpi_table: pd.DataFrame
    warnings: list[str]
    insights: list[tuple[str, str]]
    brand_table: pd.DataFrame
    offers_table: pd.DataFrame
    novelties_table: pd.DataFrame
    trend: pd.DataFrame
    product_stats: pd.DataFrame
    price_history: pd.DataFrame
    price_offers: pd.DataFrame
    detail: pd.DataFrame
    competition_segments: pd.DataFrame = field(default_factory=pd.DataFrame)
    competition_offers: pd.DataFrame = field(default_factory=pd.DataFrame)
    competition_novelties: pd.DataFrame = field(default_factory=pd.DataFrame)
    paths: dict[str, Path] = field(default_factory=dict)

    @property
    def subject(self) -> str:
        return f"Informe semanal Henkel en Homecenter - {short_date(self.report_day)}-{self.report_day.year}"


def previous_label(current: Snapshot, previous: Snapshot, article: str = "") -> str:
    if previous.moment is None or current.moment is None:
        return "sin captura anterior"
    if (current.moment - previous.moment).days >= 6:
        return f"{article} semana pasada".strip()
    return f"{'en ' + article if article else ''} captura del {short_date(previous.moment)}".strip()


def build_kpi_table(current: Snapshot, previous: Snapshot, month_ago: Snapshot) -> pd.DataFrame:
    label = previous_label(current, previous)
    before_header = "Hace 1 semana" if label in ("semana pasada", "sin captura anterior") else f"Captura {short_date(previous.moment)}"
    now, before, month = kpis(current), kpis(previous), kpis(month_ago)
    rows = []
    for name in now:
        value_now, value_before, value_month = now.get(name), before.get(name), month.get(name)
        rows.append(
            {
                "Indicador": name,
                "Hoy": value_now,
                before_header: value_before,
                "Cambio semanal": value_now - value_before if value_now is not None and value_before is not None else None,
                "Hace 4 semanas": value_month,
                "Cambio 4 semanas": value_now - value_month if value_now is not None and value_month is not None else None,
            }
        )
    week_change, _, _ = normal_price_change(current, previous)
    month_change, _, _ = normal_price_change(current, month_ago)
    rows.append(
        {
            "Indicador": "Variación promedio del precio normal (mismos productos)",
            "Hoy": None,
            before_header: None,
            "Cambio semanal": week_change,
            "Hace 4 semanas": None,
            "Cambio 4 semanas": month_change,
        }
    )
    return pd.DataFrame(rows)


def build_brand_table(current: Snapshot, previous: Snapshot) -> pd.DataFrame:
    rows = []
    brands = sorted(set(current.data["marca"].dropna()) | set(previous.data["marca"].dropna()))
    for brand in brands:
        now = kpis(Snapshot(current.data[current.data["marca"] == brand], current.moment))
        before = kpis(Snapshot(previous.data[previous.data["marca"] == brand], previous.moment))
        rows.append(
            {
                "marca": brand,
                "productos": now.get("Productos publicados"),
                "productos_semana_pasada": before.get("Productos publicados"),
                "con_descuento": now.get("Productos con descuento"),
                "con_descuento_semana_pasada": before.get("Productos con descuento"),
                "pct_portafolio_con_descuento": now.get("% del portafolio con descuento"),
                "descuento_promedio_pct": now.get("Descuento promedio de las ofertas"),
                "con_promo_cantidad": now.get("Productos con promo por cantidad"),
                "agotados": now.get("Productos agotados"),
            }
        )
    return pd.DataFrame(rows)


def build_offers_table(current: Snapshot, product_stats: pd.DataFrame) -> pd.DataFrame:
    data = current.data
    if data.empty:
        return pd.DataFrame()
    active = data[data["en_oferta"] | data["tiene_promo_cantidad"]].copy()
    days = product_stats.set_index("product_id")["dias_con_descuento"] if not product_stats.empty else pd.Series(dtype=float)
    active["dias_con_descuento_4_sem"] = active["product_id"].map(days)
    table = active.rename(
        columns={
            "nombre": "producto",
            "descuento_efectivo": "descuento_pct_efectivo",
            "promo_fin": "vigente_hasta",
            "promo_adicional": "promo_por_cantidad",
        }
    )[
        [
            "marca",
            "producto",
            "product_id",
            "precio_normal",
            "precio_venta",
            "precio_cmr",
            "descuento_pct_efectivo",
            "ahorro_valor",
            "vigente_hasta",
            "promo_por_cantidad",
            "promo_descripcion",
            "precio_unitario_promo_cantidad",
            "dias_con_descuento_4_sem",
            "evento",
            "url",
        ]
    ]
    table = table.rename(columns={"descuento_pct_efectivo": "descuento_pct"})
    return table.sort_values(["descuento_pct", "marca"], ascending=[False, True], na_position="last")


def build_report(db_path: Path, report_day: date) -> Report:
    as_of = datetime.combine(report_day, time.max)
    with closing(historial.connect(db_path)) as conn:
        captures = historial.load_captures(conn, since=report_day - timedelta(days=7 * TREND_WEEKS + 8))
    df = prepare(captures)
    if df.empty:
        raise RuntimeError(f"La base {db_path} no tiene capturas para generar el informe.")
    all_df = df[df["fecha_captura"] <= as_of]
    df = all_df[all_df["grupo"] == "Henkel"]
    if df.empty:
        raise RuntimeError(f"La base {db_path} no tiene productos Henkel hasta el {report_day.isoformat()}.")

    current = snapshot_at(df, as_of)
    if current.empty:
        raise RuntimeError(f"No hay capturas hasta el {report_day.isoformat()}.")
    # Siempre contra la captura anterior, sin importar cuantos dias hayan pasado (p. ej. 29-oct -> 4-nov -> 9-nov -> 16-nov).
    previous = previous_capture(df, current)
    month_ago = snapshot_at(df, as_of - TREND_WEEKS * WEEK)

    # Capturas entre la anterior y la actual, para detectar ofertas o quiebres de stock que no se ven en ninguna de las dos.
    window_start = previous.moment if previous.moment else as_of - WEEK
    week_daily = daily(df[(df["fecha_captura"] >= window_start) & (df["fecha_captura"] <= as_of)])
    month_daily = daily(df[(df["fecha_captura"] > as_of - TREND_WEEKS * WEEK) & (df["fecha_captura"] <= as_of)])
    groups = brand_groups(current.data)

    novelties = build_novelties(current, previous, week_daily)
    trend = weekly_trend(df, as_of, groups)
    product_stats = product_month_stats(month_daily, current, month_ago)
    warnings, insights = build_insights(current, previous, month_ago, novelties, trend, product_stats, as_of)

    rival_df = all_df[all_df["grupo"] == "Competencia"]
    current_all = snapshot_of_run(all_df, current)
    rivals_now = Snapshot(current_all.data[current_all.data["grupo"] == "Competencia"], current.moment)
    rivals_before = snapshot_of_run(rival_df, previous)
    rival_week = daily(rival_df[(rival_df["fecha_captura"] >= window_start) & (rival_df["fecha_captura"] <= as_of)])
    rival_novelties = build_novelties(rivals_now, rivals_before, rival_week) if not rivals_before.empty else []
    segments = competition_by_segment(current_all.data)
    insights += [("Competencia", line) for line in competition_insights(segments, rivals_now, current, rival_novelties)]
    segment_of = rivals_now.data.set_index("product_id")["segmento"].to_dict() | rivals_before.data.set_index("product_id")["segmento"].to_dict()
    rival_novelty_table = pd.DataFrame([vars(item) for item in rival_novelties], columns=list(Novelty.__dataclass_fields__))
    rival_novelty_table.insert(3, "segmento", rival_novelty_table["product_id"].map(segment_of))
    prices, offers = price_history(month_daily)

    compared = f"comparado con la captura del {long_date(previous.moment.date())}" if previous.moment else "sin captura anterior para comparar"
    subtitle = f"Datos al {long_date(current.moment.date())}, {compared}."
    detail = current_all.data.drop(columns=["fecha", "en_oferta", "descuento_efectivo", "tiene_promo_cantidad", "agotado"])
    detail = detail.sort_values(["grupo", "segmento", "marca", "nombre"], ascending=[False, True, True, True], na_position="last")
    detail = detail.assign(fecha_captura=detail["fecha_captura"].dt.strftime("%Y-%m-%d %H:%M"))
    novelty_table = pd.DataFrame([vars(item) for item in novelties], columns=list(Novelty.__dataclass_fields__))

    return Report(
        report_day=report_day,
        subtitle=subtitle,
        kpi_table=build_kpi_table(current, previous, month_ago),
        warnings=warnings,
        insights=insights,
        brand_table=build_brand_table(current, previous),
        offers_table=build_offers_table(current, product_stats),
        novelties_table=novelty_table,
        trend=trend,
        product_stats=product_stats,
        price_history=prices,
        price_offers=offers,
        detail=detail,
        competition_segments=segments,
        competition_offers=build_competition_offers(rivals_now),
        competition_novelties=rival_novelty_table,
    )


def write_report(report: Report, out_dir: Path = REPORTS_DIR) -> Report:
    stem = f"informe_henkel_homecenter_{report.report_day.isoformat()}"
    excel_path = out_dir / f"{stem}.xlsx"
    html_path = out_dir / f"{stem}.html"
    write_excel(report, excel_path)
    html_path.write_text(build_html(report), encoding="utf-8")
    report.paths = {"excel": excel_path, "html": html_path}
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Genera el informe semanal (Excel + cuerpo HTML del correo) desde el historial.")
    parser.add_argument("--db", default=str(historial.DB_PATH), help="Base SQLite con el historial de capturas.")
    parser.add_argument("--fecha", default=None, help="Dia del informe (AAAA-MM-DD). Por defecto hoy.")
    parser.add_argument("--salida", default=str(REPORTS_DIR), help="Carpeta donde se guardan el Excel y el HTML.")
    args = parser.parse_args()

    report_day = date.fromisoformat(args.fecha) if args.fecha else date.today()
    report = write_report(build_report(Path(args.db), report_day), Path(args.salida))
    print(f"Asunto: {report.subject}")
    print(f"Excel: {report.paths['excel']}")
    print(f"Vista previa del correo: {report.paths['html']}")
    for line in report.warnings:
        print(f"! {line}")
    for topic, text in report.insights:
        print(f"- [{topic}] {text}")


if __name__ == "__main__":
    main()
