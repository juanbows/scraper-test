# Monitor de precios Homecenter (web)

Interfaz web para consultar la base local de precios (`data/web.duckdb`, esquemas `precios` y `easy`). HTML, CSS y JavaScript sin compilación, servidos por `servir.py`, que también responde las consultas a la base. SheetJS se carga desde cdn.sheetjs.com solo al descargar un Excel.

## Secciones

| Sección | Qué muestra |
|---|---|
| **Informe** (inicio) | Resumen para leer por encima, en una sola columna como el cuerpo del correo: indicadores Henkel frente a la captura anterior y hace 4 semanas, lo más importante por tema, ofertas y promociones Henkel vigentes, novedades, competencia por segmento, ofertas de la competencia y tendencia por captura. Con "Más reciente" seleccionado se actualiza solo: revisa cada 5 minutos, y al volver a la pestaña, si hay una captura nueva. |
| **Precios Sodimac** / **Precios Easy** | Todos los productos de la última captura de cada tienda (Homecenter en el esquema `precios`, Easy en `easy`), con filtros por grupo, marca, segmento, texto (también EAN en Easy) y "solo con promoción", y columnas ordenables. Al tocar un producto se abre su historial (gráfico y tabla). "Descargar esta vista" baja a Excel lo filtrado. Easy se carga la primera vez que se abre su pestaña y también se actualiza solo. |
| **Descargas** | Un Excel por captura: hojas `precios`, `promociones`, `indicadores`, `hallazgos`, `novedades` y `competencia`. También "Historial completo", con todas las capturas en una hoja. |

## Archivos

- `index.html`, `styles.css`, `app.js`: la aplicación.
- `datos.js`: cliente de la base local (consultas a `servir.py` en `/api/consulta`).
- `servir.py`: servidor local. Sirve estos archivos sin caché, responde las consultas (solo lectura, tablas y columnas validadas) y al arrancar carga las corridas que falten.
- `config.js`: esquema, minutos entre revisiones y rutas de los logos.
- `assets/`: logos (ver [assets/LEEME.md](assets/LEEME.md)).

## Correr en el equipo

```bash
.venv/bin/python web/servir.py          # desde la raíz del proyecto; http://localhost:8080
.venv/bin/python web/servir.py 8090     # otro puerto
```

Necesita el entorno del proyecto (`.venv`, con `duckdb` y `pandas`): `servir.py` usa `scripts/cargar_web.py`. Escucha solo en `127.0.0.1`, así que no queda expuesta a la red. Tiene que abrirse desde ese servidor (`http://`), no con doble clic sobre `index.html`.

La base se abre en cada consulta y se cierra al terminar: la corrida semanal puede escribir en ella con el servidor encendido, y la página detecta la captura nueva sola (revisa cada 5 minutos).

## Seguridad

- Los textos que vienen de Homecenter (nombres de producto, promociones) se insertan siempre como texto, nunca como HTML.
- Los enlaces a productos solo se aceptan si apuntan a `https://www.homecenter.com.co/`.

## Diseño

- **Estilo**: ejecutivo. Fondo neutro, tarjetas blancas, un solo acento azul (`--accent`). Los colores de marca solo aparecen en los logos.
- **Modo oscuro**: sigue el del sistema operativo. Cada color tiene su valor oscuro en `styles.css`.
- **Gráficos**:
  - Líneas de 2 px y marcadores de 8 px con anillo del color de fondo.
  - Leyenda cuando hay dos series.
  - Recuadro emergente con línea vertical que se puede recorrer con el mouse y con las flechas del teclado.
  - Tabla con los mismos datos al lado de cada gráfico.
- **Colores de la brecha**: rojo cuando Henkel es más caro y azul cuando es más barato. La paleta se validó para daltonismo en modo claro y oscuro.
