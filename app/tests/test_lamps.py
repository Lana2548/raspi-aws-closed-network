import unittest

from terminal import lamps


class EvaluateTest(unittest.TestCase):
    def test_all_lamps_are_off_without_config(self):
        result = lamps.evaluate({}, checks={})

        self.assertEqual(
            [lamp["key"] for lamp in result],
            ["tunnel", "route", "s3", "dns", "api"],
        )
        self.assertEqual({lamp["state"] for lamp in result}, {lamps.OFF})
        self.assertEqual({lamp["detail"] for lamp in result}, {"未設定"})

    def test_configured_lamp_without_check_stays_off(self):
        result = lamps.evaluate({"tunnel": {}}, checks={})

        tunnel = result[0]
        self.assertEqual(tunnel["state"], lamps.OFF)
        self.assertNotEqual(tunnel["detail"], "未設定")

    def test_check_result_is_used(self):
        checks = {"tunnel": lambda section, config: lamps.Result(lamps.OK, f"{section['count']}本")}

        result = lamps.evaluate({"tunnel": {"count": 2}}, checks=checks)

        self.assertEqual(result[0]["state"], lamps.OK)
        self.assertEqual(result[0]["detail"], "2本")
        self.assertEqual(result[0]["label"], "トンネル")
        self.assertEqual(result[0]["facts"], {})

    def test_check_can_read_other_sections_and_return_facts(self):
        def api(section, config):
            equipment_id = config["terminal"]["equipment_id"]
            return lamps.Result(lamps.OK, equipment_id, facts={"equipment_name": "プレス機 1号"})

        config = {"terminal": {"equipment_id": "press-01"}, "api": {}}

        result = lamps.evaluate(config, checks={"api": api})

        self.assertEqual(result[4]["detail"], "press-01")
        self.assertEqual(result[4]["facts"], {"equipment_name": "プレス機 1号"})

    def test_failing_check_becomes_ng_and_others_continue(self):
        def broken(section, config):
            raise RuntimeError("boom")

        checks = {"tunnel": broken, "route": lambda section, config: lamps.Result(lamps.OK, "ok")}

        result = lamps.evaluate({"tunnel": {}, "route": {}}, checks=checks)

        self.assertEqual(result[0]["state"], lamps.NG)
        self.assertIn("boom", result[0]["detail"])
        self.assertEqual(result[1]["state"], lamps.OK)


if __name__ == "__main__":
    unittest.main()
