import http.client
import io
import json
import os
import socket
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

from terminal import check_api, lamps

URL = "http://api.factory.internal"
SECTION = {"url": URL}
CONFIG = {"terminal": {"equipment_id": "press-01"}, "api": SECTION}

# AWS に置く API サーバーのプログラム。画面アプリの外（terraform のディレクトリ）にある。
SERVER_PY = Path(__file__).resolve().parents[2] / "terraform" / "06-privatelink-api" / "equipment_api.py"

PRESS_01 = (
    '{"equipment_id": "press-01", "name": "プレス機 1号", "line": "第1ライン", "seen_from": "10.30.0.10"}\n'
).encode("utf-8")


class FakeFetch:
    """API の代わり。呼ばれた URL を覚え、決めておいた応答を返す。"""

    def __init__(self, status=200, body=PRESS_01, error=None):
        self.status = status
        self.body = body
        self.error = error
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        if self.error is not None:
            raise self.error
        return self.status, self.body


class CheckTest(unittest.TestCase):
    def test_ok_with_the_name_of_the_equipment(self):
        fetch = FakeFetch()

        result = check_api.check(SECTION, CONFIG, fetch=fetch)

        self.assertEqual(result.state, lamps.OK)
        self.assertEqual(result.detail, "press-01 は「プレス機 1号」（第1ライン）です")
        self.assertEqual(result.facts, {"equipment_name": "プレス機 1号"})
        self.assertEqual(fetch.urls, ["http://api.factory.internal/equipment/press-01"])

    def test_asks_for_the_equipment_in_the_config(self):
        fetch = FakeFetch(body='{"equipment_id": "press-02", "name": "プレス機 2号", "line": "第2ライン"}'.encode())
        config = {"terminal": {"equipment_id": "press-02"}}

        result = check_api.check(SECTION, config, fetch=fetch)

        self.assertEqual(result.facts, {"equipment_name": "プレス機 2号"})
        self.assertEqual(fetch.urls, ["http://api.factory.internal/equipment/press-02"])

    def test_ok_without_the_line(self):
        for body in (b'{"name": "Press 1"}', b'{"name": "Press 1", "line": ""}', b'{"name": "Press 1", "line": 1}'):
            with self.subTest(body=body):
                result = check_api.check(SECTION, CONFIG, fetch=FakeFetch(body=body))

                self.assertEqual(result.state, lamps.OK)
                self.assertEqual(result.detail, "press-01 は「Press 1」です")

    def test_ng_when_the_master_does_not_have_the_equipment(self):
        fetch = FakeFetch(status=404, body='{"error": "設備マスターに press-99 がありません"}'.encode())
        config = {"terminal": {"equipment_id": "press-99"}}

        result = check_api.check(SECTION, config, fetch=fetch)

        self.assertEqual(result.state, lamps.NG)
        self.assertEqual(result.detail, "設備マスターに press-99 がありません")
        self.assertEqual(result.facts, {})

    def test_ng_with_another_status_code(self):
        result = check_api.check(SECTION, CONFIG, fetch=FakeFetch(status=503, body=b""))

        self.assertEqual(result.state, lamps.NG)
        self.assertEqual(result.detail, "api.factory.internal が 503 を返しました")

    def test_ng_with_the_reason_when_the_api_cannot_be_reached(self):
        for reason in ("名前を引けません", "時間内に応答がありません", "接続を断られました"):
            with self.subTest(reason=reason):
                fetch = FakeFetch(error=check_api.FetchError(reason))

                result = check_api.check(SECTION, CONFIG, fetch=fetch)

                self.assertEqual(result.state, lamps.NG)
                self.assertEqual(result.detail, f"api.factory.internal を呼べません（{reason}）")
                self.assertEqual(result.facts, {})

    def test_ng_when_the_body_is_not_json(self):
        for body in (b"", b"<html>It works!</html>", b"\xff\xfe", '{"name": "プレス機'.encode()):
            with self.subTest(body=body):
                result = check_api.check(SECTION, CONFIG, fetch=FakeFetch(body=body))

                self.assertEqual(result.state, lamps.NG)
                self.assertEqual(result.detail, "api.factory.internal の応答が JSON ではありません")

    def test_ng_when_the_body_has_no_name(self):
        for body in (b"{}", b"[]", b'"press-01"', b"null", b'{"name": ""}', b'{"name": "  "}', b'{"name": 1}'):
            with self.subTest(body=body):
                result = check_api.check(SECTION, CONFIG, fetch=FakeFetch(body=body))

                self.assertEqual(result.state, lamps.NG)
                self.assertEqual(result.detail, "api.factory.internal の応答に、設備の名前（name）がありません")

    def test_accepts_a_host_name_or_an_address_with_an_optional_port(self):
        for url in (
            "http://api.factory.internal",
            "https://api.factory.internal",
            "http://10.20.0.11",
            "http://127.0.0.1:8081",
            "http://localhost:65535",
        ):
            with self.subTest(url=url):
                fetch = FakeFetch()

                result = check_api.check({"url": url}, CONFIG, fetch=fetch)

                self.assertEqual(result.state, lamps.OK)
                self.assertEqual(fetch.urls, [f"{url}/equipment/press-01"])

    def test_value_that_is_not_a_base_url_never_reaches_the_api(self):
        for url in (
            None,
            5,
            "",
            "api.factory.internal",
            "ftp://api.factory.internal",
            "file:///etc/passwd",
            "http://",
            "http://api.factory.internal/",
            "http://api.factory.internal/equipment",
            "http://api.factory.internal?x=1",
            "http://user@api.factory.internal",
            "http://-api.factory.internal",
            "http://api..factory.internal",
            "http://api.factory.internal:0",
            "http://api.factory.internal:65536",
            "http://api.factory.internal:http",
            "http://api.factory.internal\n",
            " http://api.factory.internal",
            "http://api factory.internal",
        ):
            with self.subTest(url=url):
                result = check_api.check({"url": url}, CONFIG, fetch=self.fail)

                self.assertEqual(result.state, lamps.NG)
                self.assertEqual(result.detail, "url は http://api.factory.internal の形で書いてください")

    def test_value_that_is_not_an_equipment_id_never_reaches_the_api(self):
        for config in (
            {},
            {"terminal": "press-01"},
            {"terminal": {}},
            {"terminal": {"equipment_id": 1}},
            {"terminal": {"equipment_id": ""}},
            {"terminal": {"equipment_id": "press 01"}},
            {"terminal": {"equipment_id": "../health"}},
            {"terminal": {"equipment_id": "press-01/../press-02"}},
            {"terminal": {"equipment_id": "press-01?x=1"}},
            {"terminal": {"equipment_id": "プレス機"}},
        ):
            with self.subTest(config=config):
                result = check_api.check(SECTION, config, fetch=self.fail)

                self.assertEqual(result.state, lamps.NG)
                self.assertIn("equipment_id", result.detail)

    def test_the_default_fetch_has_a_deadline(self):
        self.assertIs(check_api.check.__defaults__[0], check_api.fetch_within_deadline)


class FakeResponse:
    """urllib が返す応答の代わり。"""

    def __init__(self, status=200, body=PRESS_01, read_error=None):
        self.status = status
        self._body = io.BytesIO(body)
        self._read_error = read_error
        self.read_sizes = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, size):
        self.read_sizes.append(size)
        if self._read_error is not None:
            raise self._read_error
        return self._body.read(size)


class FetchWithUrllibTest(unittest.TestCase):
    TARGET = "http://api.factory.internal/equipment/press-01"

    def fetch(self, *, returns=None, raises=None):
        """urllib の、要求を送る部分だけを偽物にして呼ぶ。"""
        with mock.patch.object(urllib.request.OpenerDirector, "open", autospec=True) as open_:
            open_.return_value = returns
            open_.side_effect = raises
            try:
                return check_api.fetch_with_urllib(self.TARGET)
            finally:
                self.open = open_

    def test_returns_the_status_and_the_body(self):
        response = FakeResponse()

        self.assertEqual(self.fetch(returns=response), (200, PRESS_01))

        _, request = self.open.call_args.args
        self.assertEqual(request.full_url, self.TARGET)
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(self.open.call_args.kwargs, {"timeout": check_api.TIMEOUT_SECONDS})
        self.assertEqual(response.read_sizes, [check_api.MAX_BODY_BYTES])

    def test_a_status_like_404_is_a_response_not_a_failure(self):
        body = '{"error": "設備マスターに press-99 がありません"}'.encode()
        error = urllib.error.HTTPError(self.TARGET, 404, "Not Found", http.client.HTTPMessage(), io.BytesIO(body))

        self.assertEqual(self.fetch(raises=error), (404, body))

    def test_failures_before_the_response_become_short_reasons(self):
        cases = (
            (urllib.error.URLError(socket.gaierror(-2, "Name or service not known")), "名前を引けません"),
            (urllib.error.URLError(TimeoutError("timed out")), "時間内に応答がありません"),
            (urllib.error.URLError(ConnectionRefusedError(111, "Connection refused")), "接続を断られました"),
            (urllib.error.URLError(OSError(101, "Network is unreachable")), "Network is unreachable"),
            (urllib.error.URLError("unknown url type: x"), "unknown url type: x"),
            (ConnectionResetError(104, "Connection reset by peer"), "応答の前に接続が切れました"),
            (http.client.RemoteDisconnected("Remote end closed connection without response"), "応答の前に接続が切れました"),
            (http.client.BadStatusLine("SSH-2.0-OpenSSH"), "HTTP の応答として読めません"),
        )
        for error, reason in cases:
            with self.subTest(error=error):
                with self.assertRaises(check_api.FetchError) as raised:
                    self.fetch(raises=error)

                self.assertEqual(str(raised.exception), reason)

    def test_timeout_while_reading_the_body(self):
        response = FakeResponse(read_error=TimeoutError("timed out"))

        with self.assertRaises(check_api.FetchError) as raised:
            self.fetch(returns=response)

        self.assertEqual(str(raised.exception), "時間内に応答がありません")


class BuildOpenerTest(unittest.TestCase):
    def test_ignores_the_proxy_in_the_environment(self):
        with mock.patch.dict(os.environ, {"http_proxy": "http://proxy.example:3128"}):
            opener = check_api.build_opener()

        self.assertFalse([h for h in opener.handlers if isinstance(h, urllib.request.ProxyHandler)])

    def test_does_not_follow_redirects(self):
        opener = check_api.build_opener()

        redirects = [h for h in opener.handlers if isinstance(h, urllib.request.HTTPRedirectHandler)]
        self.assertEqual(len(redirects), 1)
        request = urllib.request.Request(URL)
        self.assertIsNone(
            redirects[0].redirect_request(request, None, 302, "Found", {}, "http://other.example/"),
        )


class FetchWithinDeadlineTest(unittest.TestCase):
    def test_returns_what_the_fetch_returns(self):
        fetch = FakeFetch()

        result = check_api.fetch_within_deadline(URL, fetch=fetch, seconds=5)

        self.assertEqual(result, (200, PRESS_01))
        self.assertEqual(fetch.urls, [URL])

    def test_passes_on_the_failure_of_the_fetch(self):
        fetch = FakeFetch(error=check_api.FetchError("名前を引けません"))

        with self.assertRaises(check_api.FetchError) as raised:
            check_api.fetch_within_deadline(URL, fetch=fetch, seconds=5)

        self.assertEqual(str(raised.exception), "名前を引けません")

    def test_gives_up_when_the_fetch_does_not_come_back(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def stuck(url):
            # 名前を引く処理が返ってこない状況の代わり。
            release.wait(10)
            return 200, PRESS_01

        with self.assertRaises(check_api.FetchError) as raised:
            check_api.fetch_within_deadline(URL, fetch=stuck, seconds=0.05)

        self.assertEqual(str(raised.exception), "時間内に応答がありません")


class ServerTest(unittest.TestCase):
    """AWS に置く API サーバーの応答と、それをランプの確かめ方が読めること。"""

    SEEN_FROM = "10.30.0.10"

    @classmethod
    def setUpClass(cls):
        # ファイルを読んで実行し、そこで定義された名前を受け取る。
        # __name__ が "__main__" ではないので、サーバーは起動しない。
        # import と違い、terraform のディレクトリに __pycache__ を作らない。
        names = {"__name__": "equipment_api"}
        exec(compile(SERVER_PY.read_text(encoding="utf-8"), str(SERVER_PY), "exec"), names)
        cls.server = names

    def respond(self, path):
        return self.server["respond"](path, self.SEEN_FROM)

    def fetch(self, url):
        """API の代わり。サーバーが決めた応答を、サーバーと同じ形（UTF-8 の JSON と改行）で返す。"""
        status, body = self.respond(urlsplit(url).path)
        return status, json.dumps(body, ensure_ascii=False).encode("utf-8") + b"\n"

    def test_health_check(self):
        self.assertEqual(self.respond("/health"), (200, {"status": "ok"}))

    def test_equipment_in_the_master(self):
        self.assertEqual(
            self.respond("/equipment/press-01"),
            (200, {"equipment_id": "press-01", "name": "プレス機 1号", "line": "第1ライン", "seen_from": self.SEEN_FROM}),
        )

        result = check_api.check(SECTION, CONFIG, fetch=self.fetch)

        self.assertEqual(result.state, lamps.OK)
        self.assertEqual(result.detail, "press-01 は「プレス機 1号」（第1ライン）です")
        self.assertEqual(result.facts, {"equipment_name": "プレス機 1号"})

    def test_equipment_not_in_the_master(self):
        self.assertEqual(self.respond("/equipment/press-99"), (404, {"error": "設備マスターに press-99 がありません"}))

        result = check_api.check(SECTION, {"terminal": {"equipment_id": "press-99"}}, fetch=self.fetch)

        self.assertEqual(result.state, lamps.NG)
        self.assertEqual(result.detail, "設備マスターに press-99 がありません")

    def test_other_paths(self):
        for path in ("/", "/equipment", "/equipment/", "/equipment/press-01/", "/equipment/press 01", "/healthz"):
            with self.subTest(path=path):
                self.assertEqual(self.respond(path), (404, {"error": "このパスはありません"}))


if __name__ == "__main__":
    unittest.main()
