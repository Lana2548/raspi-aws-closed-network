"""設備マスターの API。SaaS 事業者の役をする EC2 で動かす。

    GET /equipment/<設備の ID>   設備の名前とラインを JSON で返す。知らない ID には 404 を返す
    GET /health                  Network Load Balancer のヘルスチェックに答える

この EC2 はインターネットに出られないので、パッケージを足せない。
Python の標準ライブラリだけで書き、Amazon Linux 2023 に入っている Python 3.9 で動く書き方にしている。
"""

import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

# 待ち受けるポート。Network Load Balancer は 80 番で受けて、ここへ渡す。
PORT = 8080

# 設備マスター。本物のサービスなら、データベースに入っているもの。
EQUIPMENT = {
    "press-01": {"name": "プレス機 1号", "line": "第1ライン"},
    "press-02": {"name": "プレス機 2号", "line": "第2ライン"},
}

_EQUIPMENT_PATH = re.compile(r"/equipment/([A-Za-z0-9_-]{1,63})")


def respond(path, seen_from):
    """要求のパスと、サーバーから見えた送信元のアドレスから、返すステータスコードと中身を決める。"""
    if path == "/health":
        return 200, {"status": "ok"}

    match = _EQUIPMENT_PATH.fullmatch(path)
    if match is None:
        return 404, {"error": "このパスはありません"}

    equipment_id = match.group(1)
    record = EQUIPMENT.get(equipment_id)
    if record is None:
        return 404, {"error": f"設備マスターに {equipment_id} がありません"}

    # seen_from は、このサーバーから見えた送信元のアドレス。
    # PrivateLink を通ってきた要求では、呼び出した端末ではなく、Network Load Balancer のアドレスになる。
    return 200, {"equipment_id": equipment_id, **record, "seen_from": seen_from}


class Handler(BaseHTTPRequestHandler):
    # 要求を送ってこない相手との接続は、10 秒で切る。
    timeout = 10

    def do_GET(self):
        # client_address は、この接続の相手のアドレスとポートの組。
        status, body = respond(urlsplit(self.path).path, self.client_address[0])

        # 日本語をそのまま（\u の形にせず）UTF-8 で返す。
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8") + b"\n"
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def main():
    # 要求ごとにスレッドを作る。1つの要求が遅れても、ヘルスチェックへの応答が止まらない。
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.serve_forever()


if __name__ == "__main__":
    main()
