import tempfile
import unittest
from pathlib import Path

from terminal import sensor


class ReadTemperatureTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.path = Path(self._dir.name) / "temp"

    def test_reads_millidegrees_as_celsius_rounded_to_one_decimal(self):
        self.path.write_text("47234\n")

        self.assertEqual(sensor.read_temperature(self.path), 47.2)

    def test_missing_file_gives_none(self):
        self.assertIsNone(sensor.read_temperature(self.path))

    def test_unexpected_content_gives_none(self):
        self.path.write_text("n/a\n")

        self.assertIsNone(sensor.read_temperature(self.path))


class SimulatedTemperatureTest(unittest.TestCase):
    def test_stays_in_a_plausible_range(self):
        values = [sensor.simulated_temperature(clock=lambda t=t: t) for t in range(0, 400, 7)]

        self.assertGreaterEqual(min(values), 40)
        self.assertLessEqual(max(values), 50)


if __name__ == "__main__":
    unittest.main()
