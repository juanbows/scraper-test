# Precios y promociones Henkel vs competencia en Homecenter

Captura cada semana los precios y promociones publicados en homecenter.com.co para todos los productos Henkel (Loctite, Pattex, Sista, Ceresit, Tangit) y para la competencia de los mismos segmentos. Guarda cada captura en una base SQLite, exporta un Excel de precios y genera un Excel comparativo contra la captura anterior y las últimas 4 semanas.

La corrida es **semanal, los martes**. El repositorio incluye la primera captura (jueves 29 de octubre de 2026, 422 productos: 70 Henkel y 352 de competencia) y las siguientes.

## Contenido

```
scripts/
  ejecutar_semanal.py            Corrida semanal completa: captura + Excel de precios + informe
  corrida_semanal.sh             Lanzador para cron: corre ejecutar_semanal.py una vez por semana (martes)
  scrape_homecenter_henkel.py    Captura de precios y promociones -> base SQLite
  historial.py                   Base de datos y exportación del Excel de precios
  informe_semanal.py             Excel comparativo (y vista previa HTML para correo)
  scrape_easy.py                 Captura de precios en Easy (API de catálogo VTEX) -> data/historial_easy.sqlite
  cargar_web.py                  Carga las corridas en la base local de la web (data/web.duckdb); --tienda easy para Easy
db/
  schema_local.sql               Modelo de datos de la web en DuckDB; schema.sql es el original en PostgreSQL (ver db/README.md)
web/                             Interfaz web local: informe, precios con historial y descargas (ver web/README.md)
data/
  historial_homecenter.sqlite    Historial de todas las capturas
  precios/                       Un Excel de precios por captura
output/                          (no se versiona) informes, logs
```

## Instalación (una sola vez por máquina)

Requiere Python 3.11 o superior y conexión a internet.

Windows (PowerShell, dentro de la carpeta del proyecto):

```powershell
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

Linux / macOS:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Uso semanal

Un solo comando hace todo:

```powershell
.venv\Scripts\python scripts\ejecutar_semanal.py        # Windows
.venv/bin/python scripts/ejecutar_semanal.py            # Linux / macOS
```

Hace cuatro pasos y deja un log en `output/logs/ejecucion_<fecha>.log`:

1. **Captura** (25 a 40 minutos): recorre Homecenter y guarda la corrida en `data/historial_homecenter.sqlite`. Cada producto queda con su precio anterior y la variación frente a la captura previa.
2. **Excel de precios**: `data/precios/precios_homecenter_<fecha_hora>.xlsx`, con todos los productos de la corrida.
3. **Excel comparativo**: `output/informes/informe_henkel_homecenter_<fecha>.xlsx` y su vista previa HTML (pensada para el cuerpo de un correo).
4. **Carga a la base de la web**: guarda la corrida, sus promociones y el informe en `data/web.duckdb` con `scripts/cargar_web.py`; ver [db/README.md](db/README.md).

Opciones: `--sin-competencia` (solo Henkel, unos 4 minutos), `--sin-informe` (solo captura y Excel de precios) y `--sin-web` (no actualiza la base de la web).

### Ver la web

```bash
.venv/bin/python web/servir.py          # http://localhost:8080
```

Carga las corridas que falten y sirve la web en el equipo. No usa servicios en la nube: hasta 2026-12-10 la web estaba publicada en Vercel y leía de Supabase; ahora todo corre local. Detalle en [web/README.md](web/README.md).

### Programarlo cada martes

**Linux / WSL (cron)**: cron corre `scripts/corrida_semanal.sh` los martes a las 9:00 a. m. El script lanza `ejecutar_semanal.py`, salvo que ese mismo día ya haya una captura completa o con errores, o que haya otra corrida en curso. La salida queda en `output/logs/cron.log`.

```cron
0 9 * * 2 "/ruta/al/proyecto/scripts/corrida_semanal.sh"
```

Para cambiar el día o la hora, editar esa línea con `crontab -e` (el último campo es el día: 1 = lunes … 7 = domingo).

Cron no recupera corridas perdidas: si a las 9:00 del martes el equipo (o WSL) está apagado, esa semana no hay captura automática y hay que correr `ejecutar_semanal.py` a mano.

**Windows (Programador de tareas)**: Crear tarea básica, desencadenador semanal los martes (por ejemplo 6:00 a. m.). Acción: iniciar un programa.
- Programa: `C:\ruta\al\proyecto\.venv\Scripts\python.exe`
- Argumentos: `scripts\ejecutar_semanal.py`
- Iniciar en: `C:\ruta\al\proyecto`

En las propiedades de la tarea, pestaña Configuración, marcar **"Ejecutar la tarea lo antes posible si no se ejecutó a la hora programada"**, para que corra apenas se encienda el equipo si estaba apagado el martes temprano.

### Guardar el historial en GitHub

La base y los Excel de precios están versionados para poder mover el proyecto de máquina sin perder el historial. Después de cada corrida, si se quiere conservar en el repositorio:

```bash
git add data/
git commit -m "Captura de precios <fecha>"
git push
```

La base crece unos 300 KB por captura semanal.

## Qué datos trae

Cada fila del Excel de precios (hoja `precios`) y de la tabla `capturas` es un producto en una corrida. Las primeras columnas son las de comparación:

| Columna | Qué es |
|---|---|
| `fecha`, `dia_semana`, `fecha_captura` | Día y hora de la captura |
| `grupo` | `Henkel` o `Competencia` |
| `marca`, `proveedor` | Marca y empresa que surte a Homecenter (agrupa marcas del mismo fabricante, por ejemplo Topex es de Soudal) |
| `segmento`, `categoria` | Tipo de producto según Homecenter (por ejemplo "Siliconas de baños y cocinas") y categoría |
| `nombre`, `contenido`, `url` | Nombre, presentación y link de la ficha |
| `precio_normal` | Precio original (de lista, sin descuento) |
| `precio_venta` | Precio que paga cualquier cliente en internet; si hay oferta, el precio con descuento |
| `precio_cmr` | Precio pagando con tarjeta CMR, si existe |
| `tiene_promocion` | Si hay alguna promoción vigente en la captura |
| `promo_descripcion` | Resumen legible. Ejemplo: "Precio internet $13.900 (antes $17.900, -22,4%) hasta el 2026-11-03" o "Ahorra 10% comprando 5 Unidades (cada unidad a $42.210 llevando 5)" |
| `descuento_pct`, `ahorro_valor` | Descuento frente al precio normal |
| `promo_inicio`, `promo_fin` | Vigencia publicada del precio promocional |
| `promo_adicional`, `precio_unitario_promo_cantidad` | Promoción por cantidad tal como la publica Homecenter y precio unitario resultante (calculado) |
| `precio_unidad_medida`, `unidad_medida` | Precio por mililitro, gramo o unidad (lo calcula Homecenter); sirve para comparar presentaciones distintas |
| `precio_normal_anterior`, `precio_venta_anterior`, `fecha_captura_anterior` | Precios del mismo producto en la captura anterior |
| `variacion_precio_normal_pct`, `variacion_precio_venta_pct` | Cuánto cambió el precio frente a la captura anterior |
| `stock_estado`, `disponible_domicilio`, `disponible_retiro_tienda`, `disponible_compra_tienda` | Disponibilidad por canal (Homecenter no publica cantidades) |

Además: `evento` (badges como "Envío gratis" o "Black Days"), `promo_tipo`, `descuento_cmr_pct`, `badge_descuento`, `calificacion`, `num_resenas`, `atributos` (todos los atributos de la ficha: uso, color, secado, etc.), `product_id`, `sku`, `origen` y `observacion`. La hoja `resumen_marcas` agrupa por grupo y marca.

## Cómo funciona

1. **Productos Henkel**: recorre las páginas de marca `/homecenter-co/brand/<marca>/` (paginando con `?currentpage=N`) y descarta los productos patrocinados de otras marcas que Homecenter intercala.
2. **Ficha de cada producto**: abre `/homecenter-co/product/<id>/` y lee el JSON `__NEXT_DATA__` con el que se dibuja la página. Los precios salen de los valores numéricos (`priceWithoutFormatting`) por tipo: `NORMAL`, `INTERNET`, `CMR` y precio por unidad. No se lee el texto visible, para evitar errores de formato.
3. **Competencia automática por segmento**: de cada ficha Henkel toma el segmento ("Tipo") y la categoría superior. Recorre esa categoría filtrada por segmento (`?f.product.attribute.Tipo=...`) y abre la ficha de cada producto de otra marca. Si Henkel entra o sale de un segmento, la competencia se ajusta sola.
4. Es Henkel si la marca es de Henkel o si el proveedor de la ficha es Henkel Colombiana.
5. Si una ficha falla, usa los precios del listado y lo anota en `observacion`; un producto con error no detiene la corrida.

Solo usa páginas permitidas por el `robots.txt` de Homecenter (marca, categoría y producto; no la búsqueda) y espera 1 segundo entre peticiones.

## Excel comparativo

`scripts/informe_semanal.py` compara la captura del día contra la captura inmediatamente anterior, sin importar cuántos días hayan pasado, y contra la de hace 4 semanas. Una captura repetida el mismo día no cuenta como anterior: se compara contra la del día previo.

- `resumen`: indicadores de Henkel (productos, con descuento, descuento promedio y máximo, promociones por cantidad, agotados, variación del precio normal) y los hallazgos de la semana agrupados por tema.
- `marcas`, `ofertas_vigentes`, `novedades_semana` (ofertas nuevas y terminadas, subidas y bajadas de precio normal, productos nuevos o retirados, cambios de stock).
- `competencia_segmentos`: por segmento, productos Henkel y de competencia, precio mediano por unidad de cada lado, brecha y porcentaje con descuento. `competencia_ofertas` y `competencia_novedades`.
- `tendencia_4_semanas` (con gráficos), `productos_4_semanas`, `historial_precios` (precio por captura; en azul las capturas con descuento) y `detalle_hoy` (todo, filtrable).

Se puede generar en cualquier momento, para una fecha dada:

```bash
python scripts/informe_semanal.py                       # con la fecha de hoy
python scripts/informe_semanal.py --fecha 2026-11-09
```

## Otros comandos

```bash
python scripts/scrape_homecenter_henkel.py              # solo la captura (guarda en la base)
python scripts/scrape_homecenter_henkel.py --limite 3   # prueba rápida; no guarda en la base
python scripts/historial.py corridas                    # lista las corridas y su estado
python scripts/historial.py exportar --run-id 20261029_165833   # Excel de precios de una corrida
```

## Base de datos

`data/historial_homecenter.sqlite` se puede abrir con DB Browser for SQLite.

| Tabla | Una fila por | Contenido |
|---|---|---|
| `capturas` | producto y corrida | Todas las columnas descritas arriba. Clave primaria `(run_id, product_id)`; índices por fecha, producto y `(grupo, segmento)`. |
| `corridas` | corrida | Inicio, fin, duración, productos Henkel y de competencia, fichas con error y `estado` (`completa`, `con_errores` o `fallida`, con el motivo en `detalle`). |

Si el scraper agrega columnas nuevas, se añaden a la tabla sin perder el historial.

```sql
-- Henkel vs competencia en un segmento, última corrida
SELECT grupo, marca, nombre, precio_normal, precio_venta, promo_descripcion, precio_unidad_medida, unidad_medida, url
FROM capturas
WHERE run_id = (SELECT run_id FROM corridas WHERE estado != 'fallida' ORDER BY inicio DESC LIMIT 1)
  AND segmento = 'Siliconas de baños y cocinas'
ORDER BY grupo DESC, precio_unidad_medida;

-- Historial de precio de un producto
SELECT fecha, precio_normal, precio_venta, promo_descripcion FROM capturas WHERE product_id = '409154' ORDER BY fecha_captura;
```

## Problemas frecuentes

- **La corrida falló**: revisar `output/logs/ejecucion_<fecha>.log` y `python scripts/historial.py corridas`. Una corrida fallida queda registrada con el motivo y no afecta las anteriores; se puede volver a ejecutar.
- **`PermissionError` al escribir un Excel (Windows)**: el archivo está abierto en Excel; cerrarlo y repetir.
- **Muchos menos productos que la semana anterior**: el informe lo marca como alerta ("captura incompleta"). Suele ser un problema de red o un cambio en la página de Homecenter; repetir la captura y, si persiste, revisar el log.

## Limitaciones conocidas

- La competencia sigue la clasificación "Tipo" de Homecenter, que tiene categorías amplias ("Otros adhesivos") y, en plomería, nombres distintos para productos similares ("Soldadura PVC", "Pegante PVC"). Se puede filtrar por `segmento` en el Excel.
- La brecha de precio por segmento compara medianas del precio por unidad; los empaques pequeños cuestan más por gramo, así que para comparaciones finas conviene filtrar presentaciones similares.
- Si Homecenter cambia la estructura de sus páginas, la captura puede fallar o venir incompleta; el log y la tabla `corridas` lo muestran.

## Easy

Desde el 24-nov-2026 también se captura **Easy** (easy.com.co), con su propia base:

- **Captura**: `scripts/scrape_easy.py`. Lee la API pública de catálogo de VTEX, que devuelve precio, precio de lista, existencias, EAN, categoría y contenido, sin abrir fichas. Tarda menos de un minuto.
- **Productos Henkel**: búsqueda por marca (Loctite, Pattex, Sista, Ceresit, Tangit).
- **Competencia**: todos los productos de las categorías donde hay algún producto Henkel. Las categorías se recorren por su ruta, sin los filtros `fq` que prohíbe el robots.txt de Easy. "Pistolas para pintar" y "Esquineros" no se usan como competencia.
- **Descuentos**: solo cuentan las diferencias de al menos 1 % entre precio de lista y precio de venta.
- **Precio por unidad**: Easy no lo publica; se calcula del contenido (ml, g, l, kg, galón) o del nombre.
- **Historial local**: `data/historial_easy.sqlite`, con un Excel por captura en `data/precios_easy/`.
- **Base de la web**: el esquema `easy` de `data/web.duckdb`, separado de `precios` (Homecenter). Se carga con `scripts/cargar_web.py --tienda easy`.
- **Corrida semanal**: `ejecutar_semanal.py` corre Easy primero y después Homecenter. Si Easy falla, Homecenter sigue. `--sin-easy` lo omite.

Éxito (exito.com) no se captura: bloquea el acceso automatizado con Cloudflare y su robots.txt prohíbe la API.

