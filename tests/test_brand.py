import json
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile.brand import avatar_filename, display_name, initial_for, load_brand, model_label


class BrandTests(unittest.TestCase):
    def setUp(self):
        self.brand = load_brand(ROOT / "config" / "brand.json")

    def test_single_name_source(self):
        self.assertEqual(self.brand["name"], "Snowrabbit.inc")  # owner 2026-12-02 03:31「正式名称決定　Snowrabbit.inc」
        self.assertEqual(self.brand["nameEn"], "Snowrabbit.inc")
        self.assertEqual(self.brand["brand"], "SnowRabbit Works")
        self.assertEqual(self.brand["author"], "SnowRabbit")
        self.assertEqual(self.brand["seller"], "SnowRabbit")
        self.assertEqual(display_name(self.brand, "ja"), self.brand["name"])
        self.assertEqual(display_name(self.brand, "en"), self.brand["nameEn"])

    @unittest.skipUnless((ROOT / "assets" / "avatars" / "sakura.png").is_file(),
                         "the desk's own character art is kept out of the repository (.gitignore)")
    def test_original_avatars_include_sakura(self):
        folder = self.brand["avatarsPath"]
        for key in ("fio", "aria", "luna", "utera", "sakura"):
            self.assertEqual(avatar_filename(self.brand, key), f"{key}.png")
            path = folder / f"{key}.png"
            self.assertTrue(path.is_file(), key)
            self.assertGreater(path.stat().st_size, 10_000)

    def test_missing_art_means_no_avatar_not_a_broken_link(self):
        brand = dict(self.brand, avatarsPath=ROOT / "tests" / "fixtures", avatars={"x": "nope.png"})
        self.assertIsNone(avatar_filename(brand, "x", "y"))

    def test_model_label(self):
        self.assertEqual(model_label({"provider": "claude/claude-opus-5-5"}), "claude-opus-5-5")
        self.assertEqual(model_label({"provider": "codex/gpt-6.1-sol"}), "gpt-6.1-sol")
        self.assertEqual(model_label({"provider": "opencode/fio-local/fio-qwopus-122b-q8"}), "fio-qwopus-122b-q8")
        self.assertEqual(model_label({"model": "fio-qwopus-122b-q8", "provider": "opencode/x"}), "fio-qwopus-122b-q8")

    def test_initial(self):
        self.assertEqual(initial_for("アリア（ご主人様の窓口）"), "ア")
        self.assertEqual(initial_for("task-1"), "T")
        self.assertEqual(initial_for("MAOS"), "M")
        self.assertIsNone(avatar_filename(self.brand, "maos"))


if __name__ == "__main__":
    unittest.main()
