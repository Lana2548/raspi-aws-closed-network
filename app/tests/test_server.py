import json
import socket
import tempfile
import unittest
from pathlib import Path

from terminal.monitor import Monitor
from terminal.server import make_handler, respond


class RespondTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.monitor = Monitor(Path(self._dir.name) / "terminal.toml", lambda: 47.2)

    def test_root_serves_the_screen(self):
        status, content_type, body = respond("/", self.monitor)

        self.assertEqual(status, 200)
        self.assertTrue(content_type.startswith("text/html"))
        self.assertIn("設備の温度", body.decode("utf-8"))

    def test_status_is_json_with_lamps_and_temperature(self):
        status, content_type, body = respond("/api/status", self.monitor)

        self.assertEqual(status, 200)
        self.assertTrue(content_type.startswith("application/json"))
        data = json.loads(body)
        self.assertEqual(data["temperature_c"], 47.2)
        self.assertEqual([lamp["label"] for lamp in data["lamps"]],
                         ["トンネル", "経路", "S3", "名前解決", "API"])

    def test_query_string_is_ignored(self):
        status, _, _ = respond("/api/status?t=1", self.monitor)

        self.assertEqual(status, 200)

    def test_unknown_path_is_404(self):
        status, _, _ = respond("/etc/passwd", self.monitor)

        self.assertEqual(status, 404)


class HandlerTest(unittest.TestCase):
    """ポートを開かずに、HTTP のやり取りそのものを確かめる。"""

    def request(self, target):
        with tempfile.TemporaryDirectory() as directory:
            monitor = Monitor(Path(directory) / "terminal.toml", lambda: 47.2)
            client, server_side = socket.socketpair()
            with client, server_side:
                client.sendall(f"GET {target} HTTP/1.0\r\n\r\n".encode("ascii"))
                # ハンドラーは、生成した時点で1件のリクエストを処理する。
                make_handler(monitor)(server_side, ("127.0.0.1", 0), None)
                server_side.shutdown(socket.SHUT_WR)
                raw = b""
                while chunk := client.recv(65536):
                    raw += chunk
        head, _, body = raw.partition(b"\r\n\r\n")
        return head.decode("ascii").split("\r\n"), body

    def test_status_response_over_http(self):
        head, body = self.request("/api/status")

        self.assertIn("200", head[0])
        self.assertIn("Cache-Control: no-store", head)
        self.assertIn(f"Content-Length: {len(body)}", head)
        self.assertEqual(json.loads(body)["temperature_c"], 47.2)

    def test_unknown_path_over_http(self):
        head, _ = self.request("/nope")

        self.assertIn("404", head[0])


if __name__ == "__main__":
    unittest.main()
