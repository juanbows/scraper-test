"""Servidor local para ver la web sin cache del navegador (cada recarga trae los archivos actuales).

Uso, desde la carpeta web/:
    python3 servir.py          # http://localhost:8080
    python3 servir.py 8090     # otro puerto
"""

import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class SinCache(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store, must-revalidate")
        super().end_headers()


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    handler = partial(SinCache, directory=str(Path(__file__).resolve().parent))
    print(f"Sirviendo la web en http://localhost:{port} (Ctrl+C para detener)")
    ThreadingHTTPServer(("127.0.0.1", port), handler).serve_forever()
