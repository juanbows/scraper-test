"""Servidor local de la web: los archivos de esta carpeta y las consultas a la base local.

La web lee data/web.duckdb (la arma scripts/cargar_web.py a partir de los historiales SQLite).
Al arrancar, este servidor carga primero las corridas que falten, así que siempre muestra la última
captura. Cada recarga del navegador trae los archivos actuales (sin caché).

Uso, desde la carpeta web/:
    python3 servir.py              # http://localhost:8080
    python3 servir.py 8090         # otro puerto
    python3 servir.py --sin-carga  # no carga corridas nuevas al arrancar
"""

from __future__ import annotations

import datetime
import decimal
import json
import re
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import duckdb

WEB_DIR = Path(__file__).resolve().parent
ROOT = WEB_DIR.parent
sys.path.insert(0, str(ROOT / "scripts"))

import cargar_web  # noqa: E402  (vive en scripts/)

ESQUEMAS = {tienda["schema"] for tienda in cargar_web.TIENDAS.values()}
MAX_FILAS = 5000
IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")


class ConsultaInvalida(ValueError):
    pass


class Base:
    """Lectura de data/web.duckdb. Valida tablas y columnas contra el catálogo antes de armar el SQL.

    Abre la base en cada consulta y la cierra al terminar: así la corrida semanal puede escribir
    en ella con el servidor encendido, y la web ve la captura nueva sin reiniciar nada.
    """

    def __init__(self, path: Path):
        self.path = path

    def consultar(self, spec: dict) -> list[dict]:
        with duckdb.connect(str(self.path), read_only=True) as conn:
            conn.execute("SET TimeZone = 'America/Bogota'")
            self.conn = conn
            self.columnas: dict[tuple[str, str], dict[str, str]] = {}
            for schema, tabla, columna, tipo in conn.execute(
                "SELECT table_schema, table_name, column_name, data_type FROM information_schema.columns"
            ).fetchall():
                if schema in ESQUEMAS:
                    self.columnas.setdefault((schema, tabla), {})[columna] = tipo
            return self._consultar(spec)

    # ---- select con recursos anidados: "id, tipo, producto(id, nombre, marca(nombre))"
    @staticmethod
    def parsear_select(texto: str) -> list:
        items, actual, nivel = [], "", 0
        for ch in texto:
            if ch == "(":
                nivel += 1
            elif ch == ")":
                nivel -= 1
            if ch == "," and nivel == 0:
                items.append(actual.strip())
                actual = ""
            else:
                actual += ch
        if actual.strip():
            items.append(actual.strip())
        salida = []
        for item in items:
            if "(" in item:
                nombre, resto = item.split("(", 1)
                salida.append((nombre.strip(), Base.parsear_select(resto[: resto.rindex(")")])))
            else:
                salida.append(item)
        return salida

    def _cols(self, schema: str, tabla: str) -> dict[str, str]:
        if schema not in ESQUEMAS or (schema, tabla) not in self.columnas:
            raise ConsultaInvalida(f"No existe {schema}.{tabla}")
        return self.columnas[(schema, tabla)]

    def _validar(self, schema: str, tabla: str, columna: str) -> str:
        if not IDENT.match(columna) or columna not in self._cols(schema, tabla):
            raise ConsultaInvalida(f"Columna desconocida: {tabla}.{columna}")
        return columna

    def _filas(self, schema, tabla, columnas, filtros, orden, limit, offset):
        cols = ", ".join(f'"{c}"' for c in columnas)
        sql, params = f'SELECT {cols} FROM "{schema}"."{tabla}"', []
        donde = []
        for columna, op, valor in filtros:
            self._validar(schema, tabla, columna)
            if op == "eq":
                donde.append(f'"{columna}" = ?')
                params.append(valor)
            elif op == "in":
                if not valor:
                    return []
                donde.append(f'"{columna}" IN ({", ".join("?" for _ in valor)})')
                params.extend(valor)
            else:
                raise ConsultaInvalida(f"Operador no soportado: {op}")
        if donde:
            sql += " WHERE " + " AND ".join(donde)
        if orden:
            sql += " ORDER BY " + ", ".join(
                f'"{self._validar(schema, tabla, c)}" {"ASC" if asc else "DESC"} NULLS LAST' for c, asc in orden
            )
        sql += f" LIMIT {int(limit)} OFFSET {int(offset)}"
        resultado = self.conn.execute(sql, params)
        nombres = [d[0] for d in resultado.description]
        tipos = self._cols(schema, tabla)
        filas = [dict(zip(nombres, fila)) for fila in resultado.fetchall()]
        for fila in filas:
            for clave, valor in fila.items():
                if tipos.get(clave) == "JSON" and isinstance(valor, str):
                    fila[clave] = json.loads(valor)
        return filas

    def _consultar(self, spec: dict) -> list[dict]:
        schema, tabla = spec.get("schema"), spec.get("tabla")
        disponibles = self._cols(schema, tabla)
        limit = min(int(spec.get("limit") or MAX_FILAS), MAX_FILAS)
        offset = max(int(spec.get("offset") or 0), 0)
        return self._resolver(schema, tabla, self.parsear_select(spec.get("select") or "*"), disponibles,
                              spec.get("filtros") or [], spec.get("orden") or [], limit, offset)

    def _resolver(self, schema, tabla, seleccion, disponibles, filtros, orden, limit, offset):
        simples = [c for c in seleccion if isinstance(c, str)]
        anidados = [c for c in seleccion if isinstance(c, tuple)]
        columnas = list(disponibles) if "*" in simples else [self._validar(schema, tabla, c) for c in simples]
        # Relación muchos a uno por convención: producto(...) usa la columna producto_id.
        extra = []
        for nombre, _ in anidados:
            fk = self._validar(schema, tabla, f"{nombre}_id")
            if fk not in columnas:
                extra.append(fk)
        filas = self._filas(schema, tabla, columnas + extra, filtros, orden, limit, offset)
        for nombre, sub in anidados:
            ids = sorted({f[f"{nombre}_id"] for f in filas if f[f"{nombre}_id"] is not None})
            sub_cols = self._cols(schema, nombre)
            sub_sel = sub if any(isinstance(c, str) and c == "id" for c in sub) else ["id", *sub]
            hijos = self._resolver(schema, nombre, sub_sel, sub_cols, [["id", "in", ids]], [], MAX_FILAS, 0)
            por_id = {h["id"]: h for h in hijos}
            pidio_id = "*" in sub or "id" in sub
            for fila in filas:
                hijo = por_id.get(fila[f"{nombre}_id"])
                if hijo is not None and not pidio_id:
                    hijo = {k: v for k, v in hijo.items() if k != "id"}
                fila[nombre] = hijo
        for fila in filas:
            for fk in extra:
                fila.pop(fk, None)
        return filas


def a_json(valor):
    if isinstance(valor, decimal.Decimal):
        return float(valor)
    if isinstance(valor, (datetime.datetime, datetime.date)):
        return valor.isoformat()
    raise TypeError(type(valor))


class Manejador(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store, must-revalidate")
        super().end_headers()

    def _responder(self, codigo: int, cuerpo: dict) -> None:
        datos = json.dumps(cuerpo, default=a_json, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(datos)))
        self.end_headers()
        self.wfile.write(datos)

    def do_POST(self):
        if self.path.split("?")[0] != "/api/consulta":
            self._responder(404, {"error": "No encontrado"})
            return
        try:
            largo = int(self.headers.get("Content-Length", 0))
            spec = json.loads(self.rfile.read(largo) or b"{}")
            self._responder(200, {"data": Base(cargar_web.WEB_DB).consultar(spec)})
        except ConsultaInvalida as error:
            self._responder(400, {"error": str(error)})
        except Exception as error:  # noqa: BLE001 - el navegador muestra el mensaje en la tarjeta de error
            self._responder(500, {"error": f"Error en la base local: {error}"})

    def log_message(self, formato, *args):
        if self.command != "POST":
            super().log_message(formato, *args)


def cargar_pendientes() -> None:
    """Carga en data/web.duckdb las corridas de los historiales SQLite que todavía no estén."""
    for clave, tienda in cargar_web.TIENDAS.items():
        if not Path(tienda["db"]).exists():
            continue
        print(f"Revisando corridas nuevas de {clave}...", flush=True)
        argv = sys.argv
        try:
            sys.argv = ["cargar_web.py", "--tienda", clave]
            cargar_web.main()
        finally:
            sys.argv = argv


if __name__ == "__main__":
    argumentos = [a for a in sys.argv[1:] if not a.startswith("--")]
    port = int(argumentos[0]) if argumentos else 8080
    if "--sin-carga" not in sys.argv:
        cargar_pendientes()
    if not cargar_web.WEB_DB.exists():
        raise SystemExit(f"No existe {cargar_web.WEB_DB}. Correr: python scripts/cargar_web.py")
    handler = partial(Manejador, directory=str(WEB_DIR))
    print(f"Sirviendo la web en http://localhost:{port} (Ctrl+C para detener)")
    ThreadingHTTPServer(("127.0.0.1", port), handler).serve_forever()
