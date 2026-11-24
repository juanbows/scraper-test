# Monitor de precios Homecenter (web)

Interfaz web para consultar la base de Supabase (esquema `precios`). Es un sitio estático: HTML, CSS y JavaScript, sin compilación. Las librerías se cargan desde CDN: `supabase-js` (jsDelivr) y SheetJS (cdn.sheetjs.com, solo al descargar).

## Secciones

| Sección | Qué muestra |
|---|---|
| **Informe** (inicio) | Resumen para leer por encima, en una sola columna como el cuerpo del correo: indicadores Henkel frente a la captura anterior y hace 4 semanas, lo más importante por tema, ofertas y promociones Henkel vigentes, novedades, competencia por segmento, ofertas de la competencia y tendencia por captura. Con "Más reciente" seleccionado se actualiza solo: revisa cada 5 minutos, y al volver a la pestaña, si hay una captura nueva. |
| **Precios Sodimac** / **Precios Easy** | Todos los productos de la última captura de cada tienda (Homecenter en el esquema `precios`, Easy en `easy`), con filtros por grupo, marca, segmento, texto (también EAN en Easy) y "solo con promoción", y columnas ordenables. Al tocar un producto se abre su historial (gráfico y tabla). "Descargar esta vista" baja a Excel lo filtrado. Easy se carga la primera vez que se abre su pestaña y también se actualiza solo. |
| **Descargas** | Un Excel por captura: hojas `precios`, `promociones`, `indicadores`, `hallazgos`, `novedades` y `competencia`. También "Historial completo", con todas las capturas en una hoja. |

## Archivos

- `index.html`, `styles.css`, `app.js`: la aplicación.
- `config.js`: URL del proyecto y clave *publishable* de Supabase, esquema, minutos entre revisiones y rutas de los logos.
- `assets/`: logos (ver [assets/LEEME.md](assets/LEEME.md)).

## Probar en el equipo

```bash
cd web
python3 -m http.server 8000
# abrir http://localhost:8000
```

Tiene que abrirse desde un servidor (`http://`), no con doble clic sobre `index.html`. Los módulos de JavaScript no cargan desde `file://`.

## Acceso

La web **no pide inicio de sesión**: entra quien tenga el enlace.

- **Qué puede hacer quien entra**: solo leer. RLS da `SELECT` a los roles `anon` y `authenticated`, y la escritura queda únicamente para `cargador_precios`. Intentar escribir con la clave de la web responde `permission denied`.
- **El enlace equivale al acceso**: cualquiera que lo tenga, o que lo reciba reenviado, ve todo el informe y puede descargar el historial.
- **La clave *publishable* de `config.js` también da lectura** a todo el esquema `precios` a través de la API, aunque no se use la web. Por eso el repositorio que la contiene debe ser privado.
- **La página no se indexa**: tiene `noindex, nofollow`, así que los buscadores no deberían mostrarla, pero eso no impide que alguien con el enlace entre.
- **Para volver a exigir inicio de sesión**: quitar `anon` de `db/supabase.sql` (los GRANT y la política `lectura_web`), aplicarlo y crear los usuarios en *Authentication → Users*. Haría falta además volver a poner la pantalla de ingreso en la web.

## Seguridad

- Los textos que vienen de Homecenter (nombres de producto, promociones) se insertan siempre como texto, nunca como HTML.
- Los enlaces a productos solo se aceptan si apuntan a `https://www.homecenter.com.co/`.

## Publicación (Vercel)

- **Dirección**: https://monitor-precios-henkel.vercel.app (proyecto `monitor-precios-henkel` en la cuenta `juanbows-projects` de Vercel).
- **Los datos se actualizan solos**: la página lee directamente de Supabase. Solo hay que volver a publicar si cambia el código de la web:

```bash
cd web
vercel deploy --prod
```

- **Qué se sube**: `.vercelignore` deja fuera `servir.py`, este README, los logos originales y los archivos `.env*`.
- **Cabeceras**: `vercel.json` agrega `X-Robots-Tag: noindex` (no indexar) y `Cache-Control` para que siempre se vea la última versión.
- **Vínculo local**: `vercel link` crea `web/.vercel/` y `web/.env.local`, que tienen el token de Vercel y no se versionan.
- **Traspaso**: el proyecto está en una cuenta personal. Hay que transferirlo a una cuenta de la empresa (*Settings → General → Transfer Project*), junto con Supabase y GitHub.

Para verla en el equipo sin publicar: `python3 servir.py` desde `web/` (servidor local sin caché).

## Diseño

- **Estilo**: ejecutivo. Fondo neutro, tarjetas blancas, un solo acento azul (`--accent`). Los colores de marca solo aparecen en los logos.
- **Modo oscuro**: sigue el del sistema operativo. Cada color tiene su valor oscuro en `styles.css`.
- **Gráficos**:
  - Líneas de 2 px y marcadores de 8 px con anillo del color de fondo.
  - Leyenda cuando hay dos series.
  - Recuadro emergente con línea vertical que se puede recorrer con el mouse y con las flechas del teclado.
  - Tabla con los mismos datos al lado de cada gráfico.
- **Colores de la brecha**: rojo cuando Henkel es más caro y azul cuando es más barato. La paleta se validó para daltonismo en modo claro y oscuro.
