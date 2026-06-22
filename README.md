# Scraper competitivo Henkel

Scraper piloto para levantar informacion publica de fichas de producto en Homecenter y Exito. El objetivo es comparar productos Henkel contra competencia por precio, promocion vinculada a producto y disponibilidad/stock cuando el retailer lo publica.

El scraper no agrega productos al carrito y no infiere datos privados. Si una promocion o stock numerico no aparece publicado en la ficha, la salida queda como no publicada.

## Flujo

1. `scripts/extract_skus.py` extrae una maestra desde `Lista con SKUs.pdf` hacia `data/skus_extraidos.xlsx`.
2. `scripts/scrape_pilot.py` busca fichas publicas en Homecenter y Exito, captura precio, promocion y disponibilidad.
3. La salida se escribe en `output/piloto_scraper.xlsx`.

## Campos principales

- `precio_actual`: precio visible capturado desde schema.org o metadatos de producto.
- `precio_antes`: precio anterior/lista solo si esta publicado.
- `promo_tipo`: `sin_promo_publicada`, `descuento_directo`, `multicompra`, `combo`, `cupon`, `envio` o `promo_textual`.
- `promo_descripcion`: texto visible asociado a la promocion del producto.
- `stock_estado`: `disponible`, `agotado`, `preorden`, `publicado_sin_clasificar` o `no_publicado`.
- `stock_cantidad`: cantidad numerica solo si el retailer la publica.
- `fuente_precio`, `fuente_promocion`, `tipo_dato_stock`: trazabilidad del dato.
- `calidad_dato`: resumen para auditar si el dato vino de precio/promocion/stock publicado.

## Hojas analiticas

- `capturas_piloto`: datos crudos por producto, retailer y fecha.
- `resumen`: conteo de productos encontrados/no encontrados.
- `analisis_promos`: productos y descuentos por retailer, categoria, grupo y tipo de promocion.
- `analisis_stock`: disponibilidad y stock numerico publicado por retailer/categoria/grupo.
- `comparativo_grupo`: comparativo Henkel vs competencia.
- `brechas_precio`: diferencia de precio promedio Henkel contra competencia por retailer/categoria.
- `matches_homecenter` y `matches_exito`: URLs descubiertas para auditoria.

## Uso local

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python scripts/extract_skus.py
python scripts/scrape_pilot.py --target 10
```

Los archivos de entrada y salida quedan ignorados por Git para evitar subir informacion local o generada.

## Piloto 4 veces al dia

El wrapper `scripts/run_pilot.sh` genera un `run_id` automatico, escribe logs en `output/scraper.log` y guarda cada Excel en `output/capturas/captura_<run_id>.xlsx`.

```bash
chmod +x scripts/run_pilot.sh
SCRAPER_TARGET=999 scripts/run_pilot.sh
```

Para programarlo con cron:

```cron
0 8,12,16,20 * * * cd "/home/juanbows/EFICACIA SCRAPER PRECIOS" && SCRAPER_TARGET=999 scripts/run_pilot.sh
```

Cada Excel incluye:

- `cambios_vs_anterior`: productos con cambios frente a la captura previa disponible.
- `historial_resumen`: resumen por corrida y retailer.
- `capturas_piloto`: datos crudos de la corrida.

El piloto corre localmente en la maquina y no consume tokens. Solo consume tokens si se usa Codex/ChatGPT para modificar codigo, revisar salidas o analizar resultados.
