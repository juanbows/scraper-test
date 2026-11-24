-- =====================================================================================
-- Modelo de datos para la web: precios y promociones Henkel vs competencia
-- Motor: PostgreSQL 15 o superior (validado en PostgreSQL 16 y en Supabase, PostgreSQL 17).
-- Las vistas usan security_invoker: respetan los permisos y RLS de quien consulta.
--
-- Principios:
--   * Catálogo normalizado (retailer, marca, proveedor, categoría, segmento, producto).
--   * Hechos de solo inserción: una observación por producto y corrida, y sus promociones (0..n).
--     El historial nunca se actualiza; "lo más reciente" y las variaciones salen de vistas.
--   * Lo derivable no se guarda (precio anterior, variación, día de la semana). Los descuentos
--     son columnas generadas para que siempre cuadren con los precios.
--   * El informe semanal (indicadores, hallazgos, novedades) se guarda tal como lo genera Python,
--     para que la web lo muestre sin reimplementar esa lógica.
--   * Fechas y horas en timestamptz; `corrida.fecha` es el día de la captura en hora de Colombia.
--   * Dinero en numeric(14,2), en COP. Los precios por unidad de medida traen decimales.
-- =====================================================================================

CREATE SCHEMA IF NOT EXISTS precios;
SET search_path TO precios;

-- -------------------------------------------------------------------------------------
-- Catálogo
-- -------------------------------------------------------------------------------------

-- Tienda monitoreada. Hoy solo Homecenter; permite sumar otras (Easy, Constructor...) sin cambiar el modelo.
CREATE TABLE retailer (
    id          smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    codigo      text NOT NULL UNIQUE,                 -- 'homecenter'
    nombre      text NOT NULL,                        -- 'Homecenter'
    pais        char(2) NOT NULL DEFAULT 'CO',
    moneda      char(3) NOT NULL DEFAULT 'COP',
    sitio_url   text
);

CREATE TABLE marca (
    id          integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nombre      text NOT NULL,                        -- 'Loctite'
    slug        text NOT NULL UNIQUE,                 -- 'loctite' (minúsculas, sin tildes)
    es_henkel   boolean NOT NULL DEFAULT false,       -- marca propia de Henkel (lista curada)
    fabricante  text                                  -- agrupación opcional, p. ej. Topex -> 'Soudal'
);

-- Empresa que surte el producto a la tienda (no siempre el fabricante: Loctite llega por Henkel y por SYH Importadores).
CREATE TABLE proveedor (
    id          integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nombre      text NOT NULL UNIQUE,                 -- 'HENKEL COLOMBIANA S.A.S.'
    es_henkel   boolean NOT NULL DEFAULT false
);

-- Árbol de categorías de la tienda (breadcrumbs).
CREATE TABLE categoria (
    id          integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    retailer_id smallint NOT NULL REFERENCES retailer,
    id_externo  text,                                 -- categoryId de la tienda, si se conoce
    nombre      text NOT NULL,
    padre_id    integer REFERENCES categoria,
    ruta        text NOT NULL,                        -- 'Catálogos vigentes. > ... > Adhesivos'
    UNIQUE (retailer_id, ruta)
);
CREATE UNIQUE INDEX categoria_id_externo_uq ON categoria (retailer_id, id_externo) WHERE id_externo IS NOT NULL;

-- Segmento = atributo "Tipo" de la tienda. Es la base de la comparación con la competencia.
CREATE TABLE segmento (
    id          integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    retailer_id smallint NOT NULL REFERENCES retailer,
    nombre      text NOT NULL,                        -- 'Siliconas de baños y cocinas' (como se publica)
    clave       text NOT NULL,                        -- segment_key() del scraper: agrupa variantes con/sin tilde o plural
    UNIQUE (retailer_id, clave)
);

-- Producto en una tienda. Guarda los datos descriptivos vigentes; lo que cambia en cada captura va en `observacion`.
CREATE TABLE producto (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    retailer_id     smallint NOT NULL REFERENCES retailer,
    id_externo      text NOT NULL,                    -- productId de la tienda ('409154')
    sku             text,
    ean             text,                             -- codigo de barras, si la tienda lo publica (Easy si; Homecenter no)
    nombre          text NOT NULL,
    marca_id        integer REFERENCES marca,
    proveedor_id    integer REFERENCES proveedor,
    segmento_id     integer REFERENCES segmento,
    categoria_id    integer REFERENCES categoria,
    contenido       text,                             -- '280 ml'
    url             text,
    imagen_url      text,                             -- para la web (el scraper aún no la captura)
    atributos       jsonb NOT NULL DEFAULT '{}'::jsonb, -- {"Tipo": "...", "Color": "...", ...}
    actualizado_en  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (retailer_id, id_externo)
);
CREATE INDEX producto_marca_idx ON producto (marca_id);
CREATE INDEX producto_segmento_idx ON producto (segmento_id);
CREATE INDEX producto_ean_idx ON producto (ean) WHERE ean IS NOT NULL;

-- -------------------------------------------------------------------------------------
-- Corridas (una por ejecución del scraper)
-- -------------------------------------------------------------------------------------

CREATE TABLE corrida (
    id                      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    retailer_id             smallint NOT NULL REFERENCES retailer,
    run_id                  text NOT NULL UNIQUE,     -- id del scraper: '20261117_090001'
    fecha                   date NOT NULL,            -- día de la captura, hora de Colombia
    inicio                  timestamptz NOT NULL,
    fin                     timestamptz,
    estado                  text NOT NULL CHECK (estado IN ('en_curso', 'completa', 'con_errores', 'fallida')),
    incluye_competencia     boolean NOT NULL DEFAULT true,
    productos_henkel        integer,
    productos_competencia   integer,
    fichas_sin_datos        integer,
    fichas_desde_listado    integer,
    detalle                 text,                     -- motivo si falló
    version_scraper         text,                     -- commit o versión del código que capturó
    excel_precios_url       text,                     -- archivo en almacenamiento de objetos
    publicada               boolean NOT NULL DEFAULT false, -- la web solo muestra corridas publicadas
    CHECK (fin IS NULL OR fin >= inicio)
);
CREATE INDEX corrida_publicada_idx ON corrida (retailer_id, inicio DESC)
    WHERE publicada AND estado IN ('completa', 'con_errores');

-- -------------------------------------------------------------------------------------
-- Hechos: observación de un producto en una corrida (solo inserción)
-- -------------------------------------------------------------------------------------

CREATE TABLE observacion (
    corrida_id                  bigint NOT NULL REFERENCES corrida ON DELETE CASCADE,
    producto_id                 bigint NOT NULL REFERENCES producto,
    capturado_en                timestamptz NOT NULL,
    -- Clasificación al momento de capturar (puede cambiar si cambia el proveedor o el segmento).
    grupo                       text NOT NULL CHECK (grupo IN ('Henkel', 'Competencia')),
    segmento_id                 integer REFERENCES segmento,
    origen                      text,                 -- 'pagina_marca:sista' | 'segmento:<categoría> > <tipo>'
    -- Calidad del dato
    encontrado                  boolean NOT NULL,
    fuente_datos                text NOT NULL CHECK (fuente_datos IN ('ficha_producto', 'listado_marca', 'no_disponible')),
    observacion                 text,                 -- error o nota del scraper
    -- Precios (COP)
    precio_normal               numeric(14,2) CHECK (precio_normal >= 0),
    precio_venta                numeric(14,2) CHECK (precio_venta >= 0),  -- precio internet si hay oferta, si no el normal
    precio_cmr                  numeric(14,2) CHECK (precio_cmr >= 0),
    precio_unidad               numeric(14,2) CHECK (precio_unidad >= 0), -- precio por ml, g, unidad... (lo calcula la tienda)
    unidad_medida               text,                 -- 'MILILITRO', 'GRAMO', 'UNIDAD', 'KILOGRAMO', 'LITRO', 'METRO'
    precio_minimo               numeric(14,2) GENERATED ALWAYS AS (LEAST(precio_venta, precio_cmr)) STORED,
    descuento_pct               numeric(6,2) GENERATED ALWAYS AS (
        CASE WHEN precio_normal > 0 AND precio_venta < precio_normal
             THEN round((precio_normal - precio_venta) / precio_normal * 100, 2) END) STORED,
    descuento_cmr_pct           numeric(6,2) GENERATED ALWAYS AS (
        CASE WHEN precio_normal > 0 AND precio_cmr < precio_normal
             THEN round((precio_normal - precio_cmr) / precio_normal * 100, 2) END) STORED,
    -- Disponibilidad (la tienda no publica cantidades)
    stock_estado                text NOT NULL CHECK (stock_estado IN ('disponible', 'agotado', 'no_publicado')),
    disponible_domicilio        boolean,
    disponible_retiro_tienda    boolean,
    disponible_compra_tienda    boolean,
    -- Reputación
    calificacion                numeric(3,2),
    num_resenas                 integer,
    PRIMARY KEY (corrida_id, producto_id)
);
CREATE INDEX observacion_producto_idx ON observacion (producto_id, capturado_en DESC);
CREATE INDEX observacion_segmento_idx ON observacion (corrida_id, segmento_id, grupo);

-- Promociones vigentes en una observación. Un producto puede tener varias a la vez.
CREATE TABLE promocion (
    id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    corrida_id          bigint NOT NULL,
    producto_id         bigint NOT NULL,
    tipo                text NOT NULL CHECK (tipo IN (
                            'precio_internet',    -- precio rebajado para todos los clientes
                            'precio_cmr',         -- precio con tarjeta CMR
                            'por_cantidad',       -- lleva X paga Y, N-ésima unidad, % por cantidad
                            'por_monto_compra',   -- descuento por compras superiores a un monto
                            'otra',               -- texto de promoción no clasificado
                            'evento')),           -- badge de evento: 'Envío gratis', 'Black Days'...
    subtipo             text,                     -- por_cantidad: lleva_x_paga_y | unidad_n_con_descuento | descuento_por_cantidad
    descripcion         text NOT NULL,            -- texto publicado o resumen legible
    precio_promocional  numeric(14,2),
    descuento_pct       numeric(6,2),
    cantidad_minima     integer,                  -- por_cantidad: unidades a llevar
    precio_unitario     numeric(14,2),            -- por_cantidad: precio por unidad llevando cantidad_minima (calculado)
    vigente_desde       timestamptz,
    vigente_hasta       timestamptz,
    badge               text,                     -- '-22%' tal como lo muestra la tienda
    FOREIGN KEY (corrida_id, producto_id) REFERENCES observacion ON DELETE CASCADE,
    CHECK (vigente_hasta IS NULL OR vigente_desde IS NULL OR vigente_hasta >= vigente_desde)
);
CREATE INDEX promocion_observacion_idx ON promocion (corrida_id, producto_id);
CREATE INDEX promocion_tipo_idx ON promocion (corrida_id, tipo);

-- -------------------------------------------------------------------------------------
-- Informe semanal (resultado de scripts/informe_semanal.py)
-- -------------------------------------------------------------------------------------

CREATE TABLE informe (
    id                      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    corrida_id              bigint NOT NULL UNIQUE REFERENCES corrida ON DELETE CASCADE, -- un informe por corrida
    corrida_anterior_id     bigint REFERENCES corrida ON DELETE SET NULL,  -- contra qué captura se comparó
    corrida_4_semanas_id    bigint REFERENCES corrida ON DELETE SET NULL,
    generado_en             timestamptz NOT NULL DEFAULT now(),
    asunto                  text NOT NULL,              -- 'Informe semanal Henkel en Homecenter - 17-nov-2026'
    subtitulo               text NOT NULL,
    indicadores             jsonb NOT NULL,             -- {"etiqueta_anterior", "filas": [{"indicador", "hoy", "anterior", "cambio", "hace_4_semanas", "cambio_4_semanas"}]}
    excel_url               text,
    html_url                text,
    enviado_en              timestamptz                 -- cuándo se envió por correo
);

CREATE TABLE informe_hallazgo (
    informe_id  bigint NOT NULL REFERENCES informe ON DELETE CASCADE,
    orden       smallint NOT NULL,
    tema        text NOT NULL CHECK (tema IN ('Alerta', 'Resumen', 'Ofertas', 'Precios', 'Competencia',
                                              'Promociones por cantidad', 'Portafolio y stock')),
    texto       text NOT NULL,
    PRIMARY KEY (informe_id, orden)
);

CREATE TABLE novedad (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    informe_id      bigint NOT NULL REFERENCES informe ON DELETE CASCADE,
    producto_id     bigint NOT NULL REFERENCES producto,
    grupo           text NOT NULL CHECK (grupo IN ('Henkel', 'Competencia')),
    tipo            text NOT NULL CHECK (tipo IN (
                        'Oferta nueva', 'Oferta terminada', 'Oferta modificada', 'Oferta relámpago',
                        'Subió precio normal', 'Bajó precio normal',
                        'Promo por cantidad nueva', 'Promo por cantidad terminada',
                        'Producto nuevo', 'Producto retirado',
                        'Agotado', 'Repuesto', 'Quiebre de stock temporal')),
    antes           numeric(14,2),
    ahora           numeric(14,2),
    variacion_pct   numeric(8,2),
    detalle         text
);
CREATE INDEX novedad_informe_idx ON novedad (informe_id, grupo, tipo);

-- -------------------------------------------------------------------------------------
-- Vistas para la web
-- -------------------------------------------------------------------------------------

-- Corridas visibles, cada una con la captura anterior contra la que se compara:
-- la última corrida publicada de un día anterior (repetir la captura el mismo día no cuenta).
CREATE VIEW v_corrida WITH (security_invoker = true) AS
SELECT c.id,
       c.retailer_id,
       c.run_id,
       c.fecha,
       c.inicio,
       c.fin,
       c.estado,
       c.productos_henkel,
       c.productos_competencia,
       ant.id    AS corrida_anterior_id,
       ant.fecha AS fecha_anterior,
       row_number() OVER (PARTITION BY c.retailer_id ORDER BY c.inicio DESC) = 1 AS es_ultima
FROM corrida c
LEFT JOIN LATERAL (
    SELECT p.id, p.fecha
    FROM corrida p
    WHERE p.retailer_id = c.retailer_id
      AND p.publicada
      AND p.estado IN ('completa', 'con_errores')
      AND p.fecha < c.fecha
    ORDER BY p.inicio DESC
    LIMIT 1
) ant ON true
WHERE c.publicada
  AND c.estado IN ('completa', 'con_errores');

-- Observación enriquecida de cada producto en cada corrida, comparada con la captura anterior.
-- Historial de un producto: WHERE producto_id = ... ORDER BY fecha.
CREATE VIEW v_observacion WITH (security_invoker = true) AS
SELECT vc.retailer_id,
       o.corrida_id,
       vc.fecha,
       vc.es_ultima,
       o.capturado_en,
       o.producto_id,
       p.id_externo,
       p.nombre,
       p.contenido,
       p.url,
       p.imagen_url,
       m.nombre  AS marca,
       pv.nombre AS proveedor,
       o.grupo,
       s.nombre  AS segmento,
       s.clave   AS segmento_clave,
       cat.nombre AS categoria,
       o.precio_normal,
       o.precio_venta,
       o.precio_cmr,
       o.precio_minimo,
       o.descuento_pct,
       o.descuento_cmr_pct,
       COALESCE(o.descuento_pct, o.descuento_cmr_pct)                     AS descuento_efectivo_pct,
       (o.descuento_pct IS NOT NULL OR o.descuento_cmr_pct IS NOT NULL)    AS en_oferta,
       COALESCE(pr.hay_promo_cantidad, false)                             AS hay_promo_cantidad,
       pr.promociones,
       pr.eventos,
       pr.oferta_vigente_hasta,
       o.precio_unidad,
       o.unidad_medida,
       o.stock_estado,
       o.disponible_domicilio,
       o.disponible_retiro_tienda,
       o.disponible_compra_tienda,
       o.calificacion,
       o.num_resenas,
       o.fuente_datos,
       vc.corrida_anterior_id,
       a.precio_normal AS precio_normal_anterior,
       a.precio_venta  AS precio_venta_anterior,
       round((o.precio_normal / NULLIF(a.precio_normal, 0) - 1) * 100, 2) AS variacion_precio_normal_pct,
       round((o.precio_venta  / NULLIF(a.precio_venta, 0)  - 1) * 100, 2) AS variacion_precio_venta_pct,
       (vc.corrida_anterior_id IS NOT NULL AND a.producto_id IS NULL)      AS es_nuevo,
       p.ean
FROM observacion o
JOIN v_corrida vc     ON vc.id = o.corrida_id
JOIN producto p       ON p.id = o.producto_id
LEFT JOIN marca m     ON m.id = p.marca_id
LEFT JOIN proveedor pv ON pv.id = p.proveedor_id
LEFT JOIN segmento s  ON s.id = o.segmento_id
LEFT JOIN categoria cat ON cat.id = p.categoria_id
LEFT JOIN observacion a
       ON a.corrida_id = vc.corrida_anterior_id
      AND a.producto_id = o.producto_id
      AND a.encontrado
LEFT JOIN LATERAL (
    SELECT string_agg(pm.descripcion, ' | '
                      ORDER BY array_position(ARRAY['precio_internet', 'precio_cmr', 'por_cantidad', 'por_monto_compra', 'otra'], pm.tipo))
               FILTER (WHERE pm.tipo <> 'evento')                                   AS promociones,
           string_agg(pm.descripcion, ' | ' ORDER BY pm.id) FILTER (WHERE pm.tipo = 'evento') AS eventos,
           bool_or(pm.tipo = 'por_cantidad')                                         AS hay_promo_cantidad,
           min(pm.vigente_hasta) FILTER (WHERE pm.tipo IN ('precio_internet', 'precio_cmr')) AS oferta_vigente_hasta
    FROM promocion pm
    WHERE pm.corrida_id = o.corrida_id
      AND pm.producto_id = o.producto_id
) pr ON true
WHERE o.encontrado;

-- Lo más reciente: la última corrida publicada de cada tienda, con su comparación contra la anterior.
CREATE VIEW v_precio_actual WITH (security_invoker = true) AS
SELECT * FROM v_observacion WHERE es_ultima;

-- Productos de la captura anterior que ya no aparecen en la última.
CREATE VIEW v_producto_retirado WITH (security_invoker = true) AS
SELECT vc.retailer_id,
       vc.id AS corrida_id,
       vc.fecha,
       a.producto_id,
       p.nombre,
       m.nombre AS marca,
       a.grupo,
       a.precio_venta AS ultimo_precio_venta,
       vc.fecha_anterior AS visto_por_ultima_vez
FROM v_corrida vc
JOIN observacion a   ON a.corrida_id = vc.corrida_anterior_id AND a.encontrado
JOIN producto p      ON p.id = a.producto_id
LEFT JOIN marca m    ON m.id = p.marca_id
WHERE vc.es_ultima
  AND NOT EXISTS (
      SELECT 1 FROM observacion o
      WHERE o.corrida_id = vc.id AND o.producto_id = a.producto_id AND o.encontrado);

-- Henkel vs competencia por segmento y corrida (misma lógica que la hoja competencia_segmentos del informe):
-- solo segmentos donde hay Henkel; mediana del precio por unidad en la unidad de medida más común del segmento.
CREATE VIEW v_competencia_segmento WITH (security_invoker = true) AS
WITH base AS (
    SELECT * FROM v_observacion WHERE segmento_clave IS NOT NULL
),
con_henkel AS (
    SELECT DISTINCT corrida_id, segmento_clave FROM base WHERE grupo = 'Henkel'
),
unidad AS (
    SELECT b.corrida_id, b.segmento_clave,
           mode() WITHIN GROUP (ORDER BY b.unidad_medida) AS unidad_medida
    FROM base b
    JOIN con_henkel USING (corrida_id, segmento_clave)
    WHERE b.unidad_medida IS NOT NULL
    GROUP BY b.corrida_id, b.segmento_clave
),
resumen AS (
    SELECT b.corrida_id,
           min(b.fecha)      AS fecha,
           bool_or(b.es_ultima) AS es_ultima,
           b.segmento_clave,
           min(b.segmento)   AS segmento,
           count(*) FILTER (WHERE b.grupo = 'Henkel')      AS productos_henkel,
           count(*) FILTER (WHERE b.grupo = 'Competencia') AS productos_competencia,
           u.unidad_medida,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY b.precio_unidad)
               FILTER (WHERE b.grupo = 'Henkel' AND b.unidad_medida = u.unidad_medida)      AS mediana_unidad_henkel,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY b.precio_unidad)
               FILTER (WHERE b.grupo = 'Competencia' AND b.unidad_medida = u.unidad_medida) AS mediana_unidad_competencia,
           round(100.0 * avg(b.en_oferta::int) FILTER (WHERE b.grupo = 'Henkel'), 1)      AS pct_con_descuento_henkel,
           round(100.0 * avg(b.en_oferta::int) FILTER (WHERE b.grupo = 'Competencia'), 1) AS pct_con_descuento_competencia,
           max(b.descuento_efectivo_pct) FILTER (WHERE b.grupo = 'Competencia')            AS descuento_maximo_competencia_pct,
           count(*) FILTER (WHERE b.grupo = 'Competencia' AND b.hay_promo_cantidad)        AS promo_cantidad_competencia
    FROM base b
    JOIN con_henkel USING (corrida_id, segmento_clave)
    LEFT JOIN unidad u USING (corrida_id, segmento_clave)
    GROUP BY b.corrida_id, b.segmento_clave, u.unidad_medida
)
SELECT r.*,
       round(((r.mediana_unidad_henkel / NULLIF(r.mediana_unidad_competencia, 0)) - 1)::numeric * 100, 1) AS brecha_precio_unidad_pct
FROM resumen r;

-- -------------------------------------------------------------------------------------
-- Permisos sugeridos (ajustar nombres al servidor; requiere privilegios para crear roles)
-- -------------------------------------------------------------------------------------
-- CREATE ROLE web_lector NOLOGIN;
-- GRANT USAGE ON SCHEMA precios TO web_lector;
-- GRANT SELECT ON ALL TABLES IN SCHEMA precios TO web_lector;      -- incluye las vistas
--
-- CREATE ROLE cargador NOLOGIN;                                    -- lo usa el proceso que sube cada corrida
-- GRANT USAGE ON SCHEMA precios TO cargador;
-- GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA precios TO cargador;
-- GRANT USAGE ON ALL SEQUENCES IN SCHEMA precios TO cargador;
