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

## Supabase

Instalado en el proyecto `wpjxfiaimpdsyarsxzzu` (PostgreSQL 17, us-east-1), esquema `precios`, con el historial desde el 29-oct-2026.

**Archivos**
- `schema.sql`: tablas, índices y vistas.
- `supabase.sql`: roles, permisos y RLS. Se aplica después de `schema.sql` y se puede volver a correr.

**Permisos**

| Rol | Puede |
|---|---|
| `anon` (visitantes de la web, sin sesión) | Leer tablas y vistas. La web no pide inicio de sesión: quien tenga el enlace o la clave *publishable* puede leer todo el esquema. |
| `authenticated` | Leer tablas y vistas (no se usa hoy). |
| `cargador_precios` | Leer y escribir en `precios`, nada fuera de ese esquema. Lo usa `scripts/cargar_supabase.py`. |
| `service_role` | Todo (clave de servidor de Supabase; no va en el navegador). |

**Conexión del cargador**
- Va en el archivo `.env` de la raíz del proyecto, que no se versiona: `DATABASE_URL=postgresql://cargador_precios.<ref>:<clave>@aws-0-us-east-1.pooler.supabase.com:5432/postgres?sslmode=require`.
- Usa el pooler en modo sesión (IPv4), porque la conexión directa `db.<ref>.supabase.co` solo tiene IPv6.
- Para cambiar la clave: generar una nueva, ejecutar `ALTER ROLE cargador_precios PASSWORD '...'` en el SQL Editor y actualizar el `.env`.

**Carga**
- `scripts/ejecutar_semanal.py` sube la corrida al final de cada captura semanal (paso 4) si existe el `.env`.
- A mano:

```bash
.venv/bin/python scripts/cargar_supabase.py                                     # sube las corridas que falten
.venv/bin/python scripts/cargar_supabase.py --run-id 20261117_090001 --reemplazar
```

- Cada corrida entra en una transacción: si falla, no queda nada a medias y se puede repetir.
- Si se vuelve a ejecutar, no duplica nada.
- Al reemplazar una corrida se conserva su `id`, así que los informes que la usan como captura anterior siguen apuntando bien.

**Web** ([`web/`](../web/README.md))
- El esquema `precios` está expuesto en la Data API (*Project Settings → Data API → Exposed schemas*).
- La web no pide inicio de sesión: lee con el rol `anon`. El registro público de usuarios sigue desactivado.
- Desde el cliente: `supabase.schema('precios').from('v_precio_actual').select('*')`.

## Pendiente

1. **Archivos**: subir los Excel de precios e informe a Supabase Storage y guardar la URL en `corrida.excel_precios_url` e `informe.excel_url`.
2. **Proyecto de la empresa**: el proyecto de Supabase está en una cuenta personal. Antes del traspaso hay que moverlo a una organización de la empresa (*Organization Settings → Transfer project*).

## Una base por tienda

Cada tienda tiene su propio esquema en Supabase, con la misma estructura y los mismos permisos:

| Esquema | Tienda | Historial local |
|---|---|---|
| `precios` | Homecenter (Sodimac) | `data/historial_homecenter.sqlite` |
| `easy` | Easy | `data/historial_easy.sqlite` |

`db/generar_sql.py <esquema>` produce el SQL de `schema.sql` y `supabase.sql` para otro esquema, listo para pegar en el SQL Editor. Hay que agregar ese esquema en *Data API → Exposed schemas*.

`producto.ean` guarda el código de barras cuando la tienda lo publica (Easy sí, Homecenter no). A un esquema creado antes de existir esa columna se le agrega con `db/generar_sql.py <esquema> --migrar-ean`.

