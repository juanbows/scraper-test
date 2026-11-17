-- =====================================================================================
-- Permisos y seguridad para Supabase. Se aplica después de db/schema.sql.
--
--   * RLS activado en todas las tablas del esquema `precios`.
--   * Lectura: la web es de acceso abierto (sin inicio de sesión), así que leen `anon` y `authenticated`.
--     Quien tenga la URL de la web (o su clave publishable) puede leer todo el esquema; nadie puede escribir.
--     Para volver a exigir inicio de sesión: quitar `anon` de los GRANT y de la política lectura_web.
--   * Escritura: solo el rol `cargador_precios`, que usa scripts/cargar_supabase.py.
--     Su contraseña no va en este archivo: se define aparte y se guarda en el .env local.
--   * Para consultar desde supabase-js: Project Settings > Data API > Exposed schemas: agregar `precios`.
-- =====================================================================================

SET search_path TO precios;
SET client_min_messages TO warning;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cargador_precios') THEN
        CREATE ROLE cargador_precios LOGIN NOINHERIT;
    END IF;
END
$$;
ALTER ROLE cargador_precios SET search_path TO precios;
ALTER ROLE cargador_precios SET statement_timeout TO '5min';

-- Esquema
GRANT USAGE ON SCHEMA precios TO anon, authenticated, service_role, cargador_precios;

-- Lectura (tablas y vistas)
GRANT SELECT ON ALL TABLES IN SCHEMA precios TO anon, authenticated, service_role;

-- Escritura del cargador
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA precios TO cargador_precios, service_role;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA precios TO cargador_precios, service_role;

-- Tablas y vistas que se creen después heredan los mismos permisos
ALTER DEFAULT PRIVILEGES IN SCHEMA precios GRANT SELECT ON TABLES TO anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES IN SCHEMA precios GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO cargador_precios, service_role;
ALTER DEFAULT PRIVILEGES IN SCHEMA precios GRANT USAGE, SELECT ON SEQUENCES TO cargador_precios, service_role;

-- RLS y políticas en cada tabla
DO $$
DECLARE
    t text;
BEGIN
    FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = 'precios' LOOP
        EXECUTE format('ALTER TABLE precios.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS lectura_autenticados ON precios.%I', t);
        EXECUTE format('DROP POLICY IF EXISTS lectura_web ON precios.%I', t);
        EXECUTE format('CREATE POLICY lectura_web ON precios.%I FOR SELECT TO anon, authenticated USING (true)', t);
        EXECUTE format('DROP POLICY IF EXISTS escritura_cargador ON precios.%I', t);
        EXECUTE format('CREATE POLICY escritura_cargador ON precios.%I FOR ALL TO cargador_precios USING (true) WITH CHECK (true)', t);
    END LOOP;
END
$$;
