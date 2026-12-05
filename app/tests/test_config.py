import tempfile
import unittest
from pathlib import Path

from terminal import config


class LoadTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.path = Path(self._dir.name) / "terminal.toml"

    def test_missing_file_is_an_empty_config(self):
        self.assertEqual(config.load(self.path), {})

    def test_reads_tables(self):
        self.path.write_text('[terminal]\nequipment_id = "press-01"\n', encoding="utf-8")

        self.assertEqual(config.load(self.path), {"terminal": {"equipment_id": "press-01"}})

    def test_japanese_comments_are_fine_in_utf8(self):
        self.path.write_text('# 設備の ID\n[terminal]\nequipment_id = "press-01"\n', encoding="utf-8")

        self.assertEqual(config.load(self.path)["terminal"]["equipment_id"], "press-01")

    def test_syntax_error_names_the_file(self):
        self.path.write_text("[terminal\n", encoding="utf-8")

        with self.assertRaises(config.ConfigError) as caught:
            config.load(self.path)
        self.assertIn("terminal.toml", str(caught.exception))

    def test_non_utf8_file_is_a_config_error(self):
        for encoding in ("utf-16", "shift_jis"):
            with self.subTest(encoding=encoding):
                self.path.write_text('# 設備の ID\n[terminal]\n', encoding=encoding)

                with self.assertRaises(config.ConfigError) as caught:
                    config.load(self.path)
                self.assertIn("UTF-8", str(caught.exception))

    def test_top_level_value_that_is_not_a_table_is_a_config_error(self):
        self.path.write_text('terminal = "press-01"\n', encoding="utf-8")

        with self.assertRaises(config.ConfigError) as caught:
            config.load(self.path)
        self.assertIn("[terminal]", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
