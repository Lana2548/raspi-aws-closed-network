import socket
import threading
import unittest
from unittest import mock

from terminal import check_dns, lamps

NAME = "s3.ap-northeast-1.amazonaws.com"
SECTION = {"name": NAME, "expect": "10.20.0.0/24"}

# S3 用のエンドポイントのアドレス。
ENDPOINT = ["10.20.0.10", "10.20.0.42"]
# インターネットで使われるアドレスの例。
PUBLIC = ["52.219.136.20", "52.219.1.83", "3.5.156.10"]


class FakeResolve:
    """OS の名前解決の代わり。尋ねられた名前を覚え、決めておいた答えを返す。"""

    def __init__(self, answer):
        self.answer = answer
        self.asked = []

    def __call__(self, name):
        self.asked.append(name)
        if isinstance(self.answer, Exception):
            raise self.answer
        return list(self.answer)


class CheckTest(unittest.TestCase):
    def test_ok_when_every_address_is_in_the_expected_range(self):
        resolve = FakeResolve(ENDPOINT)

        result = check_dns.check(SECTION, {}, resolve=resolve)

        self.assertEqual(result.state, lamps.OK)
        self.assertEqual(result.detail, f"{NAME} を引くと、10.20.0.10、10.20.0.42 が返ります")
        self.assertEqual(resolve.asked, [NAME])

    def test_ok_with_more_addresses_than_the_screen_shows(self):
        result = check_dns.check(SECTION, {}, resolve=FakeResolve(ENDPOINT + ["10.20.0.43"]))

        self.assertEqual(result.state, lamps.OK)
        self.assertEqual(result.detail, f"{NAME} を引くと、10.20.0.10、10.20.0.42 など が返ります")

    def test_ng_when_public_addresses_come_back(self):
        result = check_dns.check(SECTION, {}, resolve=FakeResolve(PUBLIC))

        self.assertEqual(result.state, lamps.NG)
        self.assertEqual(result.detail, f"{NAME} を引くと、公開のアドレス（52.219.136.20 など）が返ります")

    def test_ng_when_a_public_address_is_mixed_in(self):
        result = check_dns.check(SECTION, {}, resolve=FakeResolve(["10.20.0.10", "52.219.136.20"]))

        self.assertEqual(result.state, lamps.NG)
        self.assertEqual(result.detail, f"{NAME} を引くと、公開のアドレス（52.219.136.20）が返ります")

    def test_ng_when_a_private_address_outside_the_range_comes_back(self):
        # 範囲の外でも、インターネットで使われないアドレスは「公開のアドレス」と呼ばない。
        for address in ("192.168.1.1", "10.30.0.5", "10.20.1.10"):
            with self.subTest(address=address):
                result = check_dns.check(SECTION, {}, resolve=FakeResolve([address]))

                self.assertEqual(result.state, lamps.NG)
                self.assertEqual(result.detail, f"{NAME} を引くと、10.20.0.0/24 の外のアドレス（{address}）が返ります")

    def test_ng_when_the_name_cannot_be_resolved(self):
        cases = (
            (socket.gaierror(socket.EAI_NONAME, "Name or service not known"), "その名前が見つかりません"),
            (
                socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution"),
                "DNS サーバーから答えが得られません",
            ),
            # 言い換えを用意していない失敗は、OS の文面をそのまま出す。
            (
                socket.gaierror(socket.EAI_FAIL, "Non-recoverable failure in name resolution"),
                "Non-recoverable failure in name resolution",
            ),
            (TimeoutError("3秒待っても応答がありません"), "3秒待っても応答がありません"),
            (OSError(101, "Network is unreachable"), "Network is unreachable"),
        )
        for error, reason in cases:
            with self.subTest(error=error):
                result = check_dns.check(SECTION, {}, resolve=FakeResolve(error))

                self.assertEqual(result.state, lamps.NG)
                self.assertEqual(result.detail, f"{NAME} を引けません（{reason}）")

    def test_ng_when_no_address_comes_back(self):
        result = check_dns.check(SECTION, {}, resolve=FakeResolve([]))

        self.assertEqual(result.state, lamps.NG)
        self.assertEqual(result.detail, f"{NAME} を引いても、IPv4 アドレスが返りません")

    def test_expect_can_be_a_narrower_range(self):
        section = {"name": NAME, "expect": "10.20.0.0/27"}

        result = check_dns.check(section, {}, resolve=FakeResolve(ENDPOINT))

        # 10.20.0.42 は、10.20.0.0/27 の外。
        self.assertEqual(result.state, lamps.NG)
        self.assertIn("10.20.0.0/27 の外のアドレス（10.20.0.42）", result.detail)

    def test_value_that_is_not_a_host_name_never_reaches_the_resolver(self):
        names = (
            None,
            "",
            "localhost",
            # IP アドレスは、DNS サーバーに尋ねないまま返ってしまう。
            "10.20.0.10",
            "-s3.amazonaws.com",
            "s3..amazonaws.com",
            "s3.amazonaws.com.",
            "s3.amazonaws.com; reboot",
            "s3 .amazonaws.com",
            "https://s3.ap-northeast-1.amazonaws.com",
            NAME + "\n",
            "a" * 64 + ".example.com",
            ".".join(["a" * 60] * 5) + ".com",
            5,
        )
        resolve = FakeResolve(ENDPOINT)
        for name in names:
            with self.subTest(name=name):
                result = check_dns.check({"name": name, "expect": "10.20.0.0/24"}, {}, resolve=resolve)

                self.assertEqual(result.state, lamps.NG)
                self.assertIn("name に", result.detail)
        self.assertEqual(resolve.asked, [])

    def test_other_host_names_are_accepted(self):
        for name in ("api.factory.internal", "raspi-lab-logs-123456789012.s3.ap-northeast-1.amazonaws.com", "EXAMPLE.COM"):
            with self.subTest(name=name):
                resolve = FakeResolve(ENDPOINT)

                result = check_dns.check({"name": name, "expect": "10.20.0.0/24"}, {}, resolve=resolve)

                self.assertEqual(result.state, lamps.OK)
                self.assertEqual(resolve.asked, [name])

    def test_value_that_is_not_a_range_never_reaches_the_resolver(self):
        ranges = (None, "", "vpc", "10.20.0.10/24", "10.20.0.0/33", "fd00::/8", "10.20.0.0/24\n", 5, True)
        resolve = FakeResolve(ENDPOINT)
        for expect in ranges:
            with self.subTest(expect=expect):
                result = check_dns.check({"name": NAME, "expect": expect}, {}, resolve=resolve)

                self.assertEqual(result.state, lamps.NG)
                self.assertIn("expect に", result.detail)
        self.assertEqual(resolve.asked, [])

    def test_fits_the_lamp_evaluation(self):
        config = {"dns": SECTION}

        result = lamps.evaluate(config, {"dns": lambda section, config: check_dns.check(section, config, FakeResolve(ENDPOINT))})

        dns = result[3]
        self.assertEqual(dns["key"], "dns")
        self.assertEqual(dns["label"], "名前解決")
        self.assertEqual(dns["state"], lamps.OK)


class ResolveWithOsTest(unittest.TestCase):
    @staticmethod
    def info(address):
        """getaddrinfo が返す1件ぶんの形。"""
        return (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, 0))

    def test_returns_each_ipv4_address_once_in_the_order_given(self):
        infos = [self.info("10.20.0.42"), self.info("10.20.0.10"), self.info("10.20.0.42")]
        with mock.patch.object(socket, "getaddrinfo", return_value=infos) as getaddrinfo:
            addresses = check_dns.resolve_with_os(NAME)

        self.assertEqual(addresses, ["10.20.0.42", "10.20.0.10"])
        getaddrinfo.assert_called_once_with(NAME, None, family=socket.AF_INET, type=socket.SOCK_STREAM)

    def test_failure_of_the_lookup_is_raised_to_the_caller(self):
        error = socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        with mock.patch.object(socket, "getaddrinfo", side_effect=error):
            with self.assertRaises(socket.gaierror) as raised:
                check_dns.resolve_with_os(NAME)

        self.assertIs(raised.exception, error)

    def test_gives_up_when_the_lookup_does_not_come_back_in_time(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def stuck(*args, **kwargs):
            # 応答のない DNS サーバーを待ち続ける状態。テストの終わりに解放する。
            release.wait(5)
            return []

        with mock.patch.object(socket, "getaddrinfo", side_effect=stuck):
            with self.assertRaises(TimeoutError) as raised:
                check_dns.resolve_with_os(NAME, timeout=0.05)

        self.assertEqual(str(raised.exception), "0.05秒待っても応答がありません")

    def test_timeout_reaches_the_screen_as_a_reason(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def stuck(*args, **kwargs):
            release.wait(5)
            return []

        def resolve(name):
            return check_dns.resolve_with_os(name, timeout=0.05)

        with mock.patch.object(socket, "getaddrinfo", side_effect=stuck):
            result = check_dns.check(SECTION, {}, resolve=resolve)

        self.assertEqual(result.state, lamps.NG)
        self.assertEqual(result.detail, f"{NAME} を引けません（0.05秒待っても応答がありません）")


class ModuleTest(unittest.TestCase):
    def test_check_is_what_the_lamp_calls(self):
        self.assertTrue(callable(check_dns.check))
        # 引数を省くと、OS の名前解決で引く。
        self.assertIs(check_dns.check.__defaults__[0], check_dns.resolve_with_os)

    def test_default_timeout_is_shorter_than_the_check_interval(self):
        # ランプの確認は5秒おき。名前を引くのに、それより長くは待たない。
        self.assertLess(check_dns.LOOKUP_TIMEOUT_SECONDS, 5)
        self.assertEqual(check_dns.resolve_with_os.__defaults__[0], check_dns.LOOKUP_TIMEOUT_SECONDS)


if __name__ == "__main__":
    unittest.main()
