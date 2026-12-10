-- =====================================================================================
-- Base local de la web (DuckDB). Mismo modelo y mismas vistas que db/schema.sql
-- (PostgreSQL), adaptado a DuckDB:
--   * las identidades son secuencias;
--   * no hay claves foráneas ni borrado en cascada: scripts/cargar_web.py borra en orden;
--   * jsonb -> JSON; las columnas calculadas son VIRTUAL (DuckDB no tiene STORED).
-- __S__ se reemplaza por el esquema de cada tienda (precios = Homecenter, easy = Easy).
-- La crea scripts/cargar_web.py la primera vez; no hace falta correrla a mano.
-- =====================================================================================

CREATE SCHEMA IF NOT EXISTS __S__;

CREATE SEQUENCE IF NOT EXISTS __S__.retailer_seq;
CREATE SEQUENCE IF NOT EXISTS __S__.marca_seq;
CREATE SEQUENCE IF NOT EXISTS __S__.proveedor_seq;
CREATE SEQUENCE IF NOT EXISTS __S__.categoria_seq;
CREATE SEQUENCE IF NOT EXISTS __S__.segmento_seq;
CREATE SEQUENCE IF NOT EXISTS __S__.producto_seq;
CREATE SEQUENCE IF NOT EXISTS __S__.corrida_seq;
CREATE SEQUENCE IF NOT EXISTS __S__.promocion_seq;
CREATE SEQUENCE IF NOT EXISTS __S__.informe_seq;
CREATE SEQUENCE IF NOT EXISTS __S__.novedad_seq;

CREATE TABLE IF NOT EXISTS __S__.retailer (
    id          SMALLINT PRIMARY KEY DEFAULT nextval('__S__.retailer_seq'),
    codigo      TEXT NOT NULL UNIQUE,
    nombre      TEXT NOT NULL,
    pais        CHAR(2) NOT NULL DEFAULT 'CO',
    moneda      CHAR(3) NOT NULL DEFAULT 'COP',
    sitio_url   TEXT
);

CREATE TABLE IF NOT EXISTS __S__.marca (
    id          INTEGER PRIMARY KEY DEFAULT nextval('__S__.marca_seq'),
    nombre      TEXT NOT NULL,
    slug        TEXT NOT NULL UNIQUE,
    es_henkel   BOOLEAN NOT NULL DEFAULT false,
    fabricante  TEXT
);

CREATE TABLE IF NOT EXISTS __S__.proveedor (
    id          INTEGER PRIMARY KEY DEFAULT nextval('__S__.proveedor_seq'),
    nombre      TEXT NOT NULL UNIQUE,
    es_henkel   BOOLEAN NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS __S__.categoria (
    id          INTEGER PRIMARY KEY DEFAULT nextval('__S__.categoria_seq'),
    retailer_id SMALLINT NOT NULL,
    id_externo  TEXT,
    nombre      TEXT NOT NULL,
    padre_id    INTEGER,
    ruta        TEXT NOT NULL,
    UNIQUE (retailer_id, ruta)
);

CREATE TABLE IF NOT EXISTS __S__.segmento (
    id          INTEGER PRIMARY KEY DEFAULT nextval('__S__.segmento_seq'),
    retailer_id SMALLINT NOT NULL,
    nombre      TEXT NOT NULL,
    clave       TEXT NOT NULL,
    UNIQUE (retailer_id, clave)
);

CREATE TABLE IF NOT EXISTS __S__.producto (
    id              BIGINT PRIMARY KEY DEFAULT nextval('__S__.producto_seq'),
    retailer_id     SMALLINT NOT NULL,
    id_externo      TEXT NOT NULL,
    sku             TEXT,
    ean             TEXT,
    nombre          TEXT NOT NULL,
    marca_id        INTEGER,
    proveedor_id    INTEGER,
    segmento_id     INTEGER,
    categoria_id    INTEGER,
    contenido       TEXT,
    url             TEXT,
    imagen_url      TEXT,
    atributos       JSON NOT NULL DEFAULT '{}',
    actualizado_en  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (retailer_id, id_externo)
);

CREATE TABLE IF NOT EXISTS __S__.corrida (
    id                      BIGINT PRIMARY KEY DEFAULT nextval('__S__.corrida_seq'),
    retailer_id             SMALLINT NOT NULL,
    run_id                  TEXT NOT NULL UNIQUE,
    fecha                   DATE NOT NULL,
    inicio                  TIMESTAMPTZ NOT NULL,
    fin                     TIMESTAMPTZ,
    estado                  TEXT NOT NULL CHECK (estado IN ('en_curso', 'completa', 'con_errores', 'fallida')),
    incluye_competencia     BOOLEAN NOT NULL DEFAULT true,
    productos_henkel        INTEGER,
    productos_competencia   INTEGER,
    fichas_sin_datos        INTEGER,
    fichas_desde_listado    INTEGER,
    detalle                 TEXT,
    version_scraper         TEXT,
    excel_precios_url       TEXT,
    publicada               BOOLEAN NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS __S__.observacion (
    corrida_id                  BIGINT NOT NULL,
    producto_id                 BIGINT NOT NULL,
    capturado_en                TIMESTAMPTZ NOT NULL,
    grupo                       TEXT NOT NULL CHECK (grupo IN ('Henkel', 'Competencia')),
    segmento_id                 INTEGER,
    origen                      TEXT,
    encontrado                  BOOLEAN NOT NULL,
    fuente_datos                TEXT NOT NULL CHECK (fuente_datos IN ('ficha_producto', 'listado_marca', 'no_disponible')),
    observacion                 TEXT,
    precio_normal               DECIMAL(14,2),
    precio_venta                DECIMAL(14,2),
    precio_cmr                  DECIMAL(14,2),
    precio_unidad               DECIMAL(14,2),
    unidad_medida               TEXT,
    precio_minimo               DECIMAL(14,2) GENERATED ALWAYS AS (LEAST(precio_venta, precio_cmr)) VIRTUAL,
    descuento_pct               DECIMAL(6,2) GENERATED ALWAYS AS (
        CASE WHEN precio_normal > 0 AND precio_venta < precio_normal
             THEN round((precio_normal - precio_venta) / precio_normal * 100, 2) END) VIRTUAL,
    descuento_cmr_pct           DECIMAL(6,2) GENERATED ALWAYS AS (
        CASE WHEN precio_normal > 0 AND precio_cmr < precio_normal
             THEN round((precio_normal - precio_cmr) / precio_normal * 100, 2) END) VIRTUAL,
    stock_estado                TEXT NOT NULL CHECK (stock_estado IN ('disponible', 'agotado', 'no_publicado')),
    disponible_domicilio        BOOLEAN,
    disponible_retiro_tienda    BOOLEAN,
    disponible_compra_tienda    BOOLEAN,
    calificacion                DECIMAL(3,2),
    num_resenas                 INTEGER,
    PRIMARY KEY (corrida_id, producto_id)
);

CREATE TABLE IF NOT EXISTS __S__.promocion (
    id                  BIGINT PRIMARY KEY DEFAULT nextval('__S__.promocion_seq'),
    corrida_id          BIGINT NOT NULL,
    producto_id         BIGINT NOT NULL,
    tipo                TEXT NOT NULL CHECK (tipo IN ('precio_internet', 'precio_cmr', 'por_cantidad',
                                                      'por_monto_compra', 'otra', 'evento')),
    subtipo             TEXT,
    descripcion         TEXT NOT NULL,
    precio_promocional  DECIMAL(14,2),
    descuento_pct       DECIMAL(6,2),
    cantidad_minima     INTEGER,
    precio_unitario     DECIMAL(14,2),
    vigente_desde       TIMESTAMPTZ,
    vigente_hasta       TIMESTAMPTZ,
    badge               TEXT
);

CREATE TABLE IF NOT EXISTS __S__.informe (
    id                      BIGINT PRIMARY KEY DEFAULT nextval('__S__.informe_seq'),
    corrida_id              BIGINT NOT NULL UNIQUE,
    corrida_anterior_id     BIGINT,
    corrida_4_semanas_id    BIGINT,
    generado_en             TIMESTAMPTZ NOT NULL DEFAULT now(),
    asunto                  TEXT NOT NULL,
    subtitulo               TEXT NOT NULL,
    indicadores             JSON NOT NULL,
    excel_url               TEXT,
    html_url                TEXT,
    enviado_en              TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS __S__.informe_hallazgo (
    informe_id  BIGINT NOT NULL,
    orden       SMALLINT NOT NULL,
    tema        TEXT NOT NULL,
    texto       TEXT NOT NULL,
    PRIMARY KEY (informe_id, orden)
);

CREATE TABLE IF NOT EXISTS __S__.novedad (
    id              BIGINT PRIMARY KEY DEFAULT nextval('__S__.novedad_seq'),
    informe_id      BIGINT NOT NULL,
    producto_id     BIGINT NOT NULL,
    grupo           TEXT NOT NULL CHECK (grupo IN ('Henkel', 'Competencia')),
    tipo            TEXT NOT NULL,
    antes           DECIMAL(14,2),
    ahora           DECIMAL(14,2),
    variacion_pct   DECIMAL(8,2),
    detalle         TEXT
);

-- -------------------------------------------------------------------------------------
-- Vistas para la web (misma lógica que db/schema.sql)
-- -------------------------------------------------------------------------------------

CREATE OR REPLACE VIEW __S__.v_corrida AS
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
FROM __S__.corrida c
LEFT JOIN LATERAL (
    SELECT p.id, p.fecha
    FROM __S__.corrida p
    WHERE p.retailer_id = c.retailer_id
      AND p.publicada
      AND p.estado IN ('completa', 'con_errores')
      AND p.fecha < c.fecha
    ORDER BY p.inicio DESC
    LIMIT 1
) ant ON true
WHERE c.publicada
  AND c.estado IN ('completa', 'con_errores');

CREATE OR REPLACE VIEW __S__.v_observacion AS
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
FROM __S__.observacion o
JOIN __S__.v_corrida vc     ON vc.id = o.corrida_id
JOIN __S__.producto p       ON p.id = o.producto_id
LEFT JOIN __S__.marca m     ON m.id = p.marca_id
LEFT JOIN __S__.proveedor pv ON pv.id = p.proveedor_id
LEFT JOIN __S__.segmento s  ON s.id = o.segmento_id
LEFT JOIN __S__.categoria cat ON cat.id = p.categoria_id
LEFT JOIN __S__.observacion a
       ON a.corrida_id = vc.corrida_anterior_id
      AND a.producto_id = o.producto_id
      AND a.encontrado
LEFT JOIN (
    SELECT pm.corrida_id,
           pm.producto_id,
           string_agg(pm.descripcion, ' | '
                      ORDER BY list_position(['precio_internet', 'precio_cmr', 'por_cantidad', 'por_monto_compra', 'otra'], pm.tipo))
               FILTER (WHERE pm.tipo <> 'evento')                                   AS promociones,
           string_agg(pm.descripcion, ' | ' ORDER BY pm.id) FILTER (WHERE pm.tipo = 'evento') AS eventos,
           bool_or(pm.tipo = 'por_cantidad')                                         AS hay_promo_cantidad,
           min(pm.vigente_hasta) FILTER (WHERE pm.tipo IN ('precio_internet', 'precio_cmr')) AS oferta_vigente_hasta
    FROM __S__.promocion pm
    GROUP BY pm.corrida_id, pm.producto_id
) pr ON pr.corrida_id = o.corrida_id AND pr.producto_id = o.producto_id
WHERE o.encontrado;

CREATE OR REPLACE VIEW __S__.v_precio_actual AS
SELECT * FROM __S__.v_observacion WHERE es_ultima;

CREATE OR REPLACE VIEW __S__.v_producto_retirado AS
SELECT vc.retailer_id,
       vc.id AS corrida_id,
       vc.fecha,
       a.producto_id,
       p.nombre,
       m.nombre AS marca,
       a.grupo,
       a.precio_venta AS ultimo_precio_venta,
       vc.fecha_anterior AS visto_por_ultima_vez
FROM __S__.v_corrida vc
JOIN __S__.observacion a   ON a.corrida_id = vc.corrida_anterior_id AND a.encontrado
JOIN __S__.producto p      ON p.id = a.producto_id
LEFT JOIN __S__.marca m    ON m.id = p.marca_id
WHERE vc.es_ultima
  AND NOT EXISTS (
      SELECT 1 FROM __S__.observacion o
      WHERE o.corrida_id = vc.id AND o.producto_id = a.producto_id AND o.encontrado);

CREATE OR REPLACE VIEW __S__.v_competencia_segmento AS
WITH base AS (
    SELECT * FROM __S__.v_observacion WHERE segmento_clave IS NOT NULL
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
           quantile_cont(b.precio_unidad::DOUBLE, 0.5)
               FILTER (WHERE b.grupo = 'Henkel' AND b.unidad_medida = u.unidad_medida)      AS mediana_unidad_henkel,
           quantile_cont(b.precio_unidad::DOUBLE, 0.5)
               FILTER (WHERE b.grupo = 'Competencia' AND b.unidad_medida = u.unidad_medida) AS mediana_unidad_competencia,
           round(100.0 * avg(b.en_oferta::INTEGER) FILTER (WHERE b.grupo = 'Henkel'), 1)      AS pct_con_descuento_henkel,
           round(100.0 * avg(b.en_oferta::INTEGER) FILTER (WHERE b.grupo = 'Competencia'), 1) AS pct_con_descuento_competencia,
           max(b.descuento_efectivo_pct) FILTER (WHERE b.grupo = 'Competencia')            AS descuento_maximo_competencia_pct,
           count(*) FILTER (WHERE b.grupo = 'Competencia' AND b.hay_promo_cantidad)        AS promo_cantidad_competencia
    FROM base b
    JOIN con_henkel USING (corrida_id, segmento_clave)
    LEFT JOIN unidad u USING (corrida_id, segmento_clave)
    GROUP BY b.corrida_id, b.segmento_clave, u.unidad_medida
)
SELECT r.*,
       round(((r.mediana_unidad_henkel / NULLIF(r.mediana_unidad_competencia, 0)) - 1) * 100, 1) AS brecha_precio_unidad_pct
FROM resumen r;
