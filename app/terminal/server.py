"""画面（HTML）と、画面が読む状態（JSON）を返す HTTP サーバー。"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .monitor import Monitor

INDEX_HTML = Path(__file__).parent / "static" / "index.html"


def respond(target: str, monitor: Monitor) -> tuple[int, str, bytes]:
    """リクエストの宛先から、ステータス、Content-Type、本文を決める。"""
    path = urlsplit(target).path

    if path == "/":
        return 200, "text/html; charset=utf-8", INDEX_HTML.read_bytes()

    if path == "/api/status":
        body = json.dumps(monitor.snapshot(), ensure_ascii=False).encode("utf-8")
        return 200, "application/json; charset=utf-8", body

    return 404, "text/plain; charset=utf-8", b"not found\n"


def make_handler(monitor: Monitor) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            status, content_type, body = respond(self.path, monitor)
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            # 画面は数秒おきに読み直す。古い状態を表示させない。
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            # 画面が数秒おきに読みに来るため、1件ずつ記録するとログが埋まる。
            pass

    return Handler


def make_server(host: str, port: int, monitor: Monitor) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(monitor))
