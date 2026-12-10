# Modelo de datos para la web

Esquema PostgreSQL para publicar en una web el historial de precios y promociones de Henkel y su competencia, y mostrar siempre lo más reciente. El DDL completo está en [`schema.sql`](schema.sql) y corre en PostgreSQL 15 o superior. Se validó en PostgreSQL 16 cargando las 4 capturas reales (29-oct al 17-nov-2026): las vistas reproducen sin diferencias las variaciones de precio, los descuentos y la tabla `competencia_segmentos` del informe de Python.

## Diagrama

```
retailer ─┬─< categoria (árbol: padre_id)
          ├─< segmento
          ├─< producto >── marca
          │      │    >── proveedor
          │      │    >── segmento / categoria
          └─< corrida ─< observacion >── producto        (PK: corrida_id + producto_id)
                 │            └─< promocion              (0..n por observación)
                 └── informe ─< informe_hallazgo
                         └─< novedad >── producto
```

## Decisiones de diseño

| Decisión | Por qué |
|---|---|
| **Catálogo separado de las observaciones** | Nombre, marca, segmento y contenido no cambiaron en 4 capturas. Van una vez en `producto`; cada captura guarda solo lo que cambia (precios, stock, promociones). |
| **`grupo` y `segmento_id` se repiten en `observacion`** | Henkel/competencia se decide por producto: Loctite llega por dos proveedores (Henkel Colombiana y SYH Importadores). Guardar la clasificación del momento permite reproducir cualquier informe pasado aunque cambie el proveedor o el segmento. |
| **Promociones en tabla hija** | Un producto puede tener a la vez precio internet, precio CMR, promo por cantidad y varios eventos ("Envío gratis \| Productos al por Mayor"). Con columnas fijas no cabe. |
| **Solo inserción** | El historial nunca se actualiza. Para corregir una corrida se borra (`ON DELETE CASCADE`) y se vuelve a cargar en una transacción. |
| **Lo derivable no se guarda** | El precio anterior y la variación salen de `v_observacion`. Los descuentos son columnas generadas (`GENERATED ALWAYS ... STORED`), así que siempre cuadran con los precios. |
| **`corrida.publicada`** | La web solo muestra corridas marcadas como publicadas. Una captura incompleta se puede revisar antes de mostrarla. |
| **El informe se guarda como lo genera Python** | Indicadores (`jsonb`), hallazgos y novedades quedan en tablas. La web los muestra sin reimplementar esa lógica y el texto no cambia si después se corrige un dato. |
| **`retailer`** | Hoy solo Homecenter. Permite sumar otras tiendas sin cambiar el modelo. |
| **Sin particiones ni vistas materializadas** | Son unas 430 observaciones por semana, unas 22.000 al año. Con los índices basta. Si se suman muchas tiendas, `v_observacion` se puede materializar y refrescar al cargar cada corrida. |

## Vistas para la web

| Vista | Para qué pantalla |
|---|---|
| `v_corrida` | Lista de capturas. Cada una trae `corrida_anterior_id` (la última corrida publicada de un día anterior) y `es_ultima`. |
| `v_precio_actual` | Página principal: todos los productos de la última captura con precios, descuento, promociones, stock y variación contra la captura anterior. |
| `v_observacion` | Historial de un producto (`WHERE producto_id = ... ORDER BY fecha`) y cualquier captura pasada comparada con su anterior. |
| `v_competencia_segmento` | Henkel vs competencia por segmento: productos, mediana del precio por unidad, brecha y % con descuento. Filtrar `es_ultima` para la vigente. |
| `v_producto_retirado` | Productos de la captura anterior que ya no aparecen en la última. |

Consultas típicas:

```sql
SET search_path TO precios;

-- Ofertas Henkel vigentes
SELECT marca, nombre, precio_normal, precio_venta, descuento_efectivo_pct, oferta_vigente_hasta, promociones
FROM v_precio_actual
WHERE grupo = 'Henkel' AND (en_oferta OR hay_promo_cantidad)
ORDER BY descuento_efectivo_pct DESC NULLS LAST;

-- Historial de precio de un producto
SELECT fecha, precio_normal, precio_venta, en_oferta, promociones
FROM v_observacion
WHERE id_externo = '409154'
ORDER BY fecha;

-- Brecha de precio por segmento en la última captura
SELECT segmento, productos_henkel, productos_competencia, unidad_medida, brecha_precio_unidad_pct
FROM v_competencia_segmento
WHERE es_ultima
ORDER BY productos_competencia DESC;
```

## De dónde sale cada dato (SQLite actual → modelo)

| SQLite (`capturas`, `corridas`) | Modelo |
|---|---|
| `marca` | `marca` (`slug` con la misma normalización del scraper; `es_henkel` si el slug está en la lista de marcas Henkel) |
| `proveedor` | `proveedor` (`es_henkel` si el nombre contiene "henkel") |
| `segmento` | `segmento` (`clave` = `segment_key()` del scraper) |
| `ruta_categoria`, `categoria` | `categoria` (un registro por nivel del breadcrumb) |
| `product_id`, `sku`, `nombre`, `contenido`, `url`, `atributos` | `producto` (`atributos` pasa de texto "clave: valor \| ..." a `jsonb`) |
| `corridas.*` | `corrida` (`fecha` = día de `inicio` en hora de Colombia) |
| precios, stock, disponibilidad, calificación, `grupo`, `origen`, `fuente_datos`, `observacion` | `observacion` |
| `descuento_pct`, `descuento_cmr_pct`, `precio_minimo` | columnas generadas de `observacion` |
| `promo_*`, `badge_descuento` (descuento internet / CMR) | `promocion` con `tipo` = `precio_internet` o `precio_cmr` |
| `promo_adicional`, `promo_adicional_tipo`, `promo_cantidad_*`, `precio_unitario_promo_cantidad` | `promocion` con `tipo` = `por_cantidad` (subtipo `lleva_x_paga_y`, `unidad_n_con_descuento`, `descuento_por_cantidad`), `por_monto_compra` u `otra` |
| `evento` (separado por " \| ") | una `promocion` con `tipo` = `evento` por cada evento |
| `*_anterior`, `variacion_*`, `fecha_captura_anterior`, `dia_semana`, `tiene_promocion`, `promo_descripcion`, `ahorro_valor`, `tipos_precio` | no se guardan; se calculan en las vistas o no los necesita la web |

## Base local (DuckDB)

Desde 2026-12-10 la web ya no lee Supabase: lee `data/web.duckdb`, una base DuckDB en el mismo equipo. Tiene el mismo modelo y las mismas vistas que `schema.sql`, adaptados a DuckDB en `schema_local.sql` (secuencias en vez de identidades, sin claves foráneas, columnas calculadas virtuales). Se validó contra la base de Supabase antes de retirarla: `v_corrida`, `v_observacion` y `v_competencia_segmento` coinciden fila por fila y columna por columna en los dos esquemas, y los informes, hallazgos y novedades tienen los mismos conteos.

**Archivos**
- `schema.sql`: el modelo original en PostgreSQL. Sirve de referencia y para volver a montar la web sobre un servidor PostgreSQL si algún día hace falta.
- `schema_local.sql`: el mismo modelo en DuckDB. Lo aplica solo `scripts/cargar_web.py`.

**Carga**
- `scripts/ejecutar_semanal.py` carga la corrida al final de cada captura semanal.
- `web/servir.py` también carga las corridas que falten al arrancar.
- A mano:

```bash
.venv/bin/python scripts/cargar_web.py                                     # carga las corridas que falten (Homecenter)
.venv/bin/python scripts/cargar_web.py --tienda easy                       # Easy
.venv/bin/python scripts/cargar_web.py --run-id 20261117_090001 --reemplazar
```

- Cada corrida entra en una transacción: si falla, no queda nada a medias y se puede repetir.
- Si se vuelve a ejecutar, no duplica nada.
- `data/web.duckdb` no se versiona y se puede borrar: la próxima carga la rehace completa desde los SQLite (menos de un minuto).

## Una base por tienda

Cada tienda tiene su propio esquema, con la misma estructura:

| Esquema | Tienda | Historial local |
|---|---|---|
| `precios` | Homecenter (Sodimac) | `data/historial_homecenter.sqlite` |
| `easy` | Easy | `data/historial_easy.sqlite` |

Para sumar una tienda se agrega a `TIENDAS` en `scripts/cargar_web.py`; el esquema se crea solo.

`producto.ean` guarda el código de barras cuando la tienda lo publica (Easy sí, Homecenter no).
