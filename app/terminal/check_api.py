"""「API」のランプの確かめ方。設備マスターの API から、設備の名前を引く。

API は、別の VPC で動いている。Pi からは、閉域の VPC に置いた API 用のエンドポイントを、
名前（api.factory.internal）で呼ぶ。名前を引けること、トンネルを通ること、
エンドポイントの先の API が答えることの、すべてがそろって初めて成功する。
"""

from __future__ import annotations

import http.client
import json
import queue
import re
import socket
import threading
import urllib.error
import urllib.request
from typing import Callable

from . import lamps

# URL を受け取り、HTTP のステータスコードと応答の本文を返す関数。
# 404 のようなステータスコードも、応答として返す。応答を受け取れなかったときは FetchError を出す。
Fetch = Callable[[str], tuple[int, bytes]]

# つなぐときと、応答を読むときに待つ上限（秒）。
TIMEOUT_SECONDS = 3

# 名前を引く時間も含めて、1回の確認にかけてよい上限（秒）。
# 確認は1つのスレッドで順に行うので、ここで待つあいだ、ほかのランプの確認も止まる。
DEADLINE_SECONDS = 4

# 読む応答の大きさの上限（バイト）。設備1つぶんの JSON は、これよりずっと小さい。
MAX_BODY_BYTES = 65536

# 設定の値をそのまま URL にしない。次の形に合うものだけを使う。
# url は、http:// か https:// に、ホスト名（か IP アドレス）とポートだけが続くもの。パスは書けない。
# urllib は file:// のような URL も開けるので、形を確かめずに渡すと、Pi の中のファイルも読めてしまう。
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_URL = re.compile(rf"https?://(?P<host>{_LABEL}(?:\.{_LABEL})*)(?::(?P<port>[0-9]{{1,5}}))?")
# 設備の ID。URL のパスに使う。
_EQUIPMENT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}")


class FetchError(Exception):
    """API から応答を受け取れなかった。文字列にすると、画面に出す短い理由になる。"""


def explain(error: object) -> str:
    """つながらなかったときの例外から、画面に出す短い理由を選ぶ。"""
    if isinstance(error, socket.gaierror):
        return "名前を引けません"
    if isinstance(error, TimeoutError):
        return "時間内に応答がありません"
    if isinstance(error, ConnectionRefusedError):
        return "接続を断られました"
    if isinstance(error, (ConnectionResetError, http.client.RemoteDisconnected)):
        return "応答の前に接続が切れました"
    if isinstance(error, http.client.HTTPException):
        return "HTTP の応答として読めません"
    # 「Network is unreachable」のような、OS の文面をそのまま出す。
    if isinstance(error, OSError) and error.strerror:
        return error.strerror
    return str(error) or type(error).__name__


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """別の URL への転送（301 や 302）に従わない。設定に書いた宛先の応答だけを見る。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def build_opener() -> urllib.request.OpenerDirector:
    # ProxyHandler({}) は、環境変数（http_proxy など）に書かれたプロキシを使わない指定。
    # プロキシを通すと、トンネルを通らずに届いたのか、通って届いたのかが分からなくなる。
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def fetch_with_urllib(url: str) -> tuple[int, bytes]:
    """url に GET を送り、ステータスコードと本文を返す。"""
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with build_opener().open(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status, response.read(MAX_BODY_BYTES)
    except urllib.error.HTTPError as e:
        # urllib は、200 番台でない応答を例外にする。応答は届いているので、ステータスコードとして返す。
        with e:
            return e.code, e.read(MAX_BODY_BYTES)
    except urllib.error.URLError as e:
        # つなぐまでの失敗は URLError に包まれていて、元の例外は reason に入っている。
        raise FetchError(explain(e.reason)) from e
    except (OSError, http.client.HTTPException) as e:
        # つないだあと、応答を読んでいる途中の失敗は、包まれずにそのまま出る。
        raise FetchError(explain(e)) from e


def fetch_within_deadline(
    url: str,
    fetch: Fetch = fetch_with_urllib,
    seconds: float = DEADLINE_SECONDS,
) -> tuple[int, bytes]:
    """fetch を別のスレッドで呼び、seconds 秒たっても終わらなければ、待つのをやめる。

    urllib に渡すタイムアウトは、名前を引く処理には働かない。DNS の転送先に届かないときは、
    名前を引くだけで何秒も待たされることがある。そのあいだ、ほかのランプの確認まで止めないよう、
    待つ時間の上限をここで決める。
    """
    box: queue.SimpleQueue = queue.SimpleQueue()

    def run() -> None:
        try:
            box.put(fetch(url))
        except Exception as e:  # noqa: BLE001
            box.put(e)

    # daemon=True は、待つのをやめたあとも残るスレッドが、画面アプリの終了を妨げないようにする指定。
    # 残ったスレッドは、名前を引く処理が諦めた時点で終わる。
    threading.Thread(target=run, daemon=True).start()
    try:
        outcome = box.get(timeout=seconds)
    except queue.Empty:
        raise FetchError("時間内に応答がありません") from None

    if isinstance(outcome, Exception):
        raise outcome
    return outcome


def check(section: dict, config: dict, fetch: Fetch = fetch_within_deadline) -> lamps.Result:
    """設備マスターの API を呼び、画面に出している設備の名前を受け取れるか。"""
    url = section.get("url")
    match = _URL.fullmatch(url) if isinstance(url, str) else None
    if match is None or (match["port"] is not None and not 1 <= int(match["port"]) <= 65535):
        return lamps.Result(lamps.NG, "url は http://api.factory.internal の形で書いてください")
    host = match["host"]

    terminal = config.get("terminal")
    equipment_id = terminal.get("equipment_id") if isinstance(terminal, dict) else None
    if not isinstance(equipment_id, str) or not _EQUIPMENT_ID.fullmatch(equipment_id):
        return lamps.Result(lamps.NG, "[terminal] の equipment_id に、設備の ID を press-01 の形で書いてください")

    try:
        status, body = fetch(f"{url}/equipment/{equipment_id}")
    except FetchError as e:
        return lamps.Result(lamps.NG, f"{host} を呼べません（{e}）")

    # つながって、応答も返っている。設備マスターに、その ID が登録されていない。
    if status == 404:
        return lamps.Result(lamps.NG, f"設備マスターに {equipment_id} がありません")
    if status != 200:
        return lamps.Result(lamps.NG, f"{host} が {status} を返しました")

    try:
        record = json.loads(body.decode("utf-8"))
    except ValueError:
        return lamps.Result(lamps.NG, f"{host} の応答が JSON ではありません")

    name = record.get("name") if isinstance(record, dict) else None
    if not isinstance(name, str) or not name.strip():
        return lamps.Result(lamps.NG, f"{host} の応答に、設備の名前（name）がありません")

    line = record.get("line")
    where = f"（{line}）" if isinstance(line, str) and line.strip() else ""
    # facts に入れた名前は、画面の左上の、設備の ID の隣に出る。
    return lamps.Result(lamps.OK, f"{equipment_id} は「{name}」{where}です", facts={"equipment_name": name})
