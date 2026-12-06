import subprocess
import unittest
from unittest import mock

from terminal import checks, lamps


class TunnelTest(unittest.TestCase):
    PEERS = {"peers": ["169.254.10.1", "169.254.20.1"]}

    def test_ok_when_both_tunnels_answer(self):
        result = checks.tunnel(self.PEERS, {}, ping=lambda address: True)

        self.assertEqual(result.state, lamps.OK)
        self.assertEqual(result.detail, "2本のうち2本から応答があります")

    def test_ok_when_one_tunnel_answers(self):
        result = checks.tunnel(self.PEERS, {}, ping=lambda address: address == "169.254.20.1")

        self.assertEqual(result.state, lamps.OK)
        self.assertEqual(result.detail, "2本のうち1本から応答があります")

    def test_ng_when_no_tunnel_answers(self):
        result = checks.tunnel(self.PEERS, {}, ping=lambda address: False)

        self.assertEqual(result.state, lamps.NG)
        self.assertEqual(result.detail, "2本のうち、応答があるものはありません")

    def test_ng_without_peers(self):
        for section in ({}, {"peers": []}, {"peers": "169.254.10.1"}):
            with self.subTest(section=section):
                result = checks.tunnel(section, {}, ping=self.fail)

                self.assertEqual(result.state, lamps.NG)
                self.assertIn("peers", result.detail)

    def test_value_that_is_not_an_address_never_reaches_ping(self):
        for peer in ("-f", "example.com", "169.254.10.1; reboot", 5):
            with self.subTest(peer=peer):
                result = checks.tunnel({"peers": [peer]}, {}, ping=self.fail)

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


class RouteTest(unittest.TestCase):
    SECTION = {"destination": "10.20.0.0/24"}

    def test_ok_with_a_bgp_route_through_one_tunnel(self):
        routes = [{"dst": "10.20.0.0/24", "gateway": "169.254.10.1", "dev": "vpn1", "protocol": "bgp"}]

        result = checks.route(self.SECTION, {}, show=lambda destination: routes)

        self.assertEqual(result.state, lamps.OK)
        self.assertEqual(result.detail, "10.20.0.0/24 への経路があります（vpn1 経由）")

    def test_ok_with_a_bgp_route_through_both_tunnels(self):
        routes = [
            {
                "dst": "10.20.0.0/24",
                "protocol": "bgp",
                "nexthops": [
                    {"gateway": "169.254.10.1", "dev": "vpn1", "weight": 1},
                    {"gateway": "169.254.20.1", "dev": "vpn2", "weight": 1},
                ],
            }
        ]

        result = checks.route(self.SECTION, {}, show=lambda destination: routes)

        self.assertEqual(result.state, lamps.OK)
        self.assertEqual(result.detail, "10.20.0.0/24 への経路があります（vpn1、vpn2 経由）")

    def test_ng_without_any_route(self):
        result = checks.route(self.SECTION, {}, show=lambda destination: [])

        self.assertEqual(result.state, lamps.NG)
        self.assertEqual(result.detail, "10.20.0.0/24 への経路がありません")

    def test_ng_when_the_route_was_not_learned_by_bgp(self):
        routes = [{"dst": "10.20.0.0/24", "gateway": "192.168.1.1", "dev": "eth0", "protocol": "static"}]

        result = checks.route(self.SECTION, {}, show=lambda destination: routes)

        self.assertEqual(result.state, lamps.NG)
        self.assertIn("BGP で受け取ったものではありません", result.detail)

    def test_asks_for_the_exact_normalized_range(self):
        asked = []

        checks.route({"destination": "10.20.0.0/24"}, {}, show=lambda destination: asked.append(destination) or [])

        self.assertEqual(asked, ["10.20.0.0/24"])

    def test_value_that_is_not_a_range_never_reaches_the_command(self):
        for destination in (None, "", "vpc", "10.20.0.10/24", "-6", 5):
            with self.subTest(destination=destination):
                result = checks.route({"destination": destination}, {}, show=self.fail)

                self.assertEqual(result.state, lamps.NG)
                self.assertIn("destination", result.detail)


class ShowRouteTest(unittest.TestCase):
    def test_parses_the_json_that_ip_prints(self):
        with mock.patch.object(subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, stdout='[{"dst":"10.20.0.0/24","dev":"vpn1"}]')

            routes = checks.show_route("10.20.0.0/24")

        self.assertEqual(routes, [{"dst": "10.20.0.0/24", "dev": "vpn1"}])
        self.assertEqual(run.call_args.args[0], ["ip", "-json", "route", "show", "10.20.0.0/24"])

    def test_empty_output_means_no_route(self):
        with mock.patch.object(subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, stdout="")

            self.assertEqual(checks.show_route("10.20.0.0/24"), [])


class RegistryTest(unittest.TestCase):
    def test_every_check_belongs_to_a_lamp(self):
        lamp_keys = {lamp.key for lamp in lamps.LAMPS}

        self.assertLessEqual(set(checks.CHECKS), lamp_keys)

    def test_lamps_use_their_checks(self):
        self.assertIs(checks.CHECKS["tunnel"], checks.tunnel)
        self.assertIs(checks.CHECKS["route"], checks.route)


if __name__ == "__main__":
    unittest.main()
