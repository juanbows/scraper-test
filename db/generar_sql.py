"""Genera el SQL para crear el modelo en un esquema de Supabase: schema.sql + supabase.sql con otro nombre de esquema.

Cada tienda tiene su base aparte (su propio esquema) con la misma estructura:
    precios -> Homecenter (Sodimac)
    easy    -> Easy

Uso:
    python3 db/generar_sql.py easy > /tmp/easy.sql        # pegar en el SQL Editor de Supabase
    python3 db/generar_sql.py easy --migrar-ean           # solo agrega el EAN a un esquema que ya existe
"""

import re
import sys
from pathlib import Path

DB = Path(__file__).resolve().parent


def schema_sql(schema: str) -> str:
    sql = (DB / "schema.sql").read_text(encoding="utf-8")
    sql = sql.replace("CREATE SCHEMA IF NOT EXISTS precios;", f"CREATE SCHEMA IF NOT EXISTS {schema};")
    return re.sub(r"^SET search_path TO precios;", f"SET search_path TO {schema};", sql, flags=re.M)


def permissions_sql(schema: str) -> str:
    sql = (DB / "supabase.sql").read_text(encoding="utf-8")
    sql = re.sub(r"^SET search_path TO precios;", f"SET search_path TO {schema};", sql, flags=re.M)
    sql = re.sub(r"\bSCHEMA precios\b", f"SCHEMA {schema}", sql)
    sql = sql.replace("precios.%I", f"{schema}.%I").replace("schemaname = 'precios'", f"schemaname = '{schema}'")
    return sql


def ean_migration_sql(schema: str) -> str:
    """Agrega el EAN a un esquema creado antes de que existiera esa columna (sin perder datos)."""
    full = (DB / "schema.sql").read_text(encoding="utf-8")
    view = re.search(r"CREATE VIEW v_observacion .*?;\n", full, re.S).group(0).replace("CREATE VIEW", "CREATE OR REPLACE VIEW", 1)
    actual = re.search(r"CREATE VIEW v_precio_actual .*?;\n", full, re.S).group(0).replace("CREATE VIEW", "CREATE OR REPLACE VIEW", 1)
    return (
        f"SET search_path TO {schema};\n"
        "ALTER TABLE producto ADD COLUMN IF NOT EXISTS ean text;\n"
        "CREATE INDEX IF NOT EXISTS producto_ean_idx ON producto (ean) WHERE ean IS NOT NULL;\n"
        f"{view}{actual}"
    )


if __name__ == "__main__":
    if len(sys.argv) < 2 or not re.fullmatch(r"[a-z_][a-z0-9_]*", sys.argv[1]):
        sys.exit(__doc__)
    name = sys.argv[1]
    if "--migrar-ean" in sys.argv:
        print("BEGIN;\n" + ean_migration_sql(name) + "COMMIT;")
    else:
        print("BEGIN;\n" + schema_sql(name) + "\n" + permissions_sql(name) + "\nCOMMIT;")
