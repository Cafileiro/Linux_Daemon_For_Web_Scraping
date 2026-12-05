#!/usr/bin/env python3
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

FILE = Path("dummy_web.html")


class ManejadorUnico(BaseHTTPRequestHandler):

    def do_GET(self) -> None:
        if self.path not in ("/", "/dummy_web.html"):
            self.send_error(404, "Recurso no disponible")
            return

        contenido = FILE.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(contenido)))
        self.end_headers()
        self.wfile.write(contenido)


if __name__ == "__main__":
    servidor = HTTPServer(("127.0.0.1", 8000), ManejadorUnico)
    print(
        "[INFO] Sirviendo estrictamente producto.html en http://127.0.0.1:8000/dummy_web.html"
    )
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        servidor.server_close()