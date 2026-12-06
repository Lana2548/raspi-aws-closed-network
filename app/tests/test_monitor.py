import tempfile
import threading
import unittest
from pathlib import Path

from terminal.monitor import DEFAULT_EQUIPMENT_ID, Monitor


class MonitorTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.config_path = Path(self._dir.name) / "terminal.toml"

    def make_monitor(self, temperature=47.2, **kwargs):
        kwargs.setdefault("clock", lambda: 1000.0)
        return Monitor(self.config_path, lambda: temperature, **kwargs)

    def write_config(self, text):
        self.config_path.write_text(text, encoding="utf-8")

    def test_snapshot_before_first_refresh_shows_all_lamps_off(self):
        snapshot = self.make_monitor().snapshot()

        self.assertEqual(len(snapshot["lamps"]), 5)
        self.assertEqual({lamp["state"] for lamp in snapshot["lamps"]}, {"off"})
        self.assertIsNone(snapshot["checked_at"])
        self.assertFalse(snapshot["stale"])
        self.assertEqual(snapshot["equipment_id"], DEFAULT_EQUIPMENT_ID)
        self.assertIsNone(snapshot["equipment_name"])

    def test_equipment_name_comes_from_the_api_lamp(self):
        from terminal import lamps

        def api(section, config):
            return lamps.Result(lamps.OK, "ok", facts={"equipment_name": "プレス機 1号"})

        self.write_config('[terminal]\nequipment_id = "press-01"\n\n[api]\nurl = "http://example.invalid"\n')
        monitor = self.make_monitor(checks_by_lamp={"api": api})

        monitor.refresh()

        self.assertEqual(monitor.snapshot()["equipment_name"], "プレス機 1号")

    def test_missing_config_file_is_not_an_error(self):
        monitor = self.make_monitor()

        monitor.refresh()
        snapshot = monitor.snapshot()

        self.assertIsNone(snapshot["config_error"])
        self.assertEqual(snapshot["checked_at"], 1000.0)
        self.assertEqual(snapshot["temperature_c"], 47.2)

    def test_config_is_reloaded_on_every_refresh(self):
        monitor = self.make_monitor()
        self.write_config('[terminal]\nequipment_id = "press-01"\n')
        monitor.refresh()
        self.assertEqual(monitor.snapshot()["equipment_id"], "press-01")

        self.write_config('[terminal]\nequipment_id = "press-02"\n')
        monitor.refresh()

        self.assertEqual(monitor.snapshot()["equipment_id"], "press-02")

    def test_broken_config_keeps_last_good_one_and_reports_the_error(self):
        monitor = self.make_monitor()
        self.write_config('[terminal]\nequipment_id = "press-01"\n')
        monitor.refresh()

        self.write_config('[terminal\nequipment_id = "press-02"\n')
        monitor.refresh()
        snapshot = monitor.snapshot()

        self.assertEqual(snapshot["equipment_id"], "press-01")
        self.assertIn("terminal.toml", snapshot["config_error"])

    def test_terminal_written_as_a_plain_value_does_not_break_the_snapshot(self):
        monitor = self.make_monitor()
        self.write_config('[terminal]\nequipment_id = "press-01"\n')
        monitor.refresh()

        self.write_config('terminal = "press-02"\n')
        monitor.refresh()
        snapshot = monitor.snapshot()

        self.assertEqual(snapshot["equipment_id"], "press-01")
        self.assertIn("[terminal]", snapshot["config_error"])

    def test_unreadable_temperature_is_none(self):
        monitor = self.make_monitor(temperature=None)

        self.assertIsNone(monitor.snapshot()["temperature_c"])

    def test_snapshot_turns_stale_when_checks_stop(self):
        now = [1000.0]
        monitor = self.make_monitor(interval=5.0, clock=lambda: now[0])
        monitor.refresh()
        self.assertFalse(monitor.snapshot()["stale"])

        # 相手に届かないあいだは、1回の確認が 24秒ほどかかる。そのあいだは古いと見なさない。
        now[0] += 5 + 24
        self.assertFalse(monitor.snapshot()["stale"])

        now[0] += 17

        self.assertTrue(monitor.snapshot()["stale"])

    def test_loop_keeps_running_after_an_unexpected_error(self):
        monitor = self.make_monitor(interval=0)
        stop = threading.Event()
        calls = []

        def failing_refresh():
            calls.append(1)
            if len(calls) == 2:
                stop.set()
            raise RuntimeError("boom")

        monitor.refresh = failing_refresh

        monitor.run_forever(stop)

        self.assertEqual(len(calls), 2)
        self.assertIn("boom", monitor.snapshot()["config_error"])


if __name__ == "__main__":
    unittest.main()
