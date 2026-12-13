"""Local dev HTTP server wrapping api_handler.lambda_handler + serving frontend/."""

from __future__ import annotations

import json
import mimetypes
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

os.environ.setdefault("LOCAL_DEV_MODE", "true")
os.environ.setdefault("ALLOWED_ORIGIN", "*")

BACKEND_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BACKEND_DIR.parent / "frontend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from api_handler import lambda_handler  # noqa: E402


class RideMeshLocalHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: object) -> None:
        pass

    def _handle_api(self, method: str) -> None:
        parsed = urlparse(self.path)
        api_path = parsed.path[4:] or "/"  # strip /api prefix
        qs = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = self.rfile.read(length).decode("utf-8") if length > 0 else ""

        event = {
            "rawPath": api_path,
            "queryStringParameters": qs,
            "headers": {k: v for k, v in self.headers.items()},
            "body": body,
            "isBase64Encoded": False,
            "requestContext": {"http": {"method": method}},
        }
        resp = lambda_handler(event, None)
        status = int(resp.get("statusCode", 200))
        self.send_response(status)
        for k, v in (resp.get("headers") or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write((resp.get("body") or "").encode("utf-8"))

    def _serve_static(self) -> None:
        parsed = urlparse(self.path)
        rel = parsed.path.lstrip("/") or "index.html"
        target = (FRONTEND_DIR / rel).resolve()
        if not str(target).startswith(str(FRONTEND_DIR.resolve())) or not target.is_file():
            target = FRONTEND_DIR / "index.html"
        mime, _ = mimetypes.guess_type(str(target))
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self) -> None:
        if self.path.startswith("/api"):
            self._handle_api("OPTIONS")
        else:
            self.send_response(204)
            self.end_headers()

    def do_GET(self) -> None:
        if self.path.startswith("/api"):
            self._handle_api("GET")
        else:
            self._serve_static()

    def do_POST(self) -> None:
        if self.path.startswith("/api"):
            self._handle_api("POST")
        else:
            self.send_response(405)
            self.end_headers()


def main() -> None:
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer((host, port), RideMeshLocalHandler)
    print(f"RideMesh local dev server listening on http://{host}:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
