import subprocess
import unittest
from unittest import mock

from terminal import checks, lamps


class TunnelTest(unittest.TestCase):
    PEERS = {"peers": ["169.254.10.1", "169.254.20.1"]}

    def test_ok_when_both_tunnels_answer(self):
        result = checks.tunnel(self.PEERS, ping=lambda address: True)

        self.assertEqual(result.state, lamps.OK)
        self.assertEqual(result.detail, "2本のうち2本から応答があります")

    def test_ok_when_one_tunnel_answers(self):
        result = checks.tunnel(self.PEERS, ping=lambda address: address == "169.254.20.1")

        self.assertEqual(result.state, lamps.OK)
        self.assertEqual(result.detail, "2本のうち1本から応答があります")

    def test_ng_when_no_tunnel_answers(self):
        result = checks.tunnel(self.PEERS, ping=lambda address: False)

        self.assertEqual(result.state, lamps.NG)
        self.assertEqual(result.detail, "2本のうち、応答があるものはありません")

    def test_ng_without_peers(self):
        for section in ({}, {"peers": []}, {"peers": "169.254.10.1"}):
            with self.subTest(section=section):
                result = checks.tunnel(section, ping=self.fail)

                self.assertEqual(result.state, lamps.NG)
                self.assertIn("peers", result.detail)

    def test_value_that_is_not_an_address_never_reaches_ping(self):
        for peer in ("-f", "example.com", "169.254.10.1; reboot", 5):
            with self.subTest(peer=peer):
                result = checks.tunnel({"peers": [peer]}, ping=self.fail)

                self.assertEqual(result.state, lamps.NG)
                self.assertIn("IP アドレスでない", result.detail)


class PingOnceTest(unittest.TestCase):
    def test_true_when_ping_exits_with_zero(self):
        with mock.patch.object(subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0)

            self.assertTrue(checks.ping_once("169.254.10.1"))

        command = run.call_args.args[0]
        self.assertEqual(command, ["ping", "-c", "1", "-W", "1", "169.254.10.1"])

    def test_false_when_ping_gets_no_reply(self):
        with mock.patch.object(subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 1)

            self.assertFalse(checks.ping_once("169.254.10.1"))


class RegistryTest(unittest.TestCase):
    def test_every_check_belongs_to_a_lamp(self):
        lamp_keys = {lamp.key for lamp in lamps.LAMPS}

        self.assertLessEqual(set(checks.CHECKS), lamp_keys)

    def test_tunnel_lamp_uses_the_tunnel_check(self):
        self.assertIs(checks.CHECKS["tunnel"], checks.tunnel)


if __name__ == "__main__":
    unittest.main()
