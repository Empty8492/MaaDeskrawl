"""The downloadable project must work without a private reference checkout."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from deskrawl import desk_harvest, tbh_vision
from deskrawl.desktop_board import BoardAPI, UI


class PublicBundleTests(TestCase):
    def test_names_and_equipment_grades_do_not_require_reference_data(self):
        items = desk_harvest.bundled_catalog()
        self.assertEqual(items["抛光的蓝宝石菱形"], {("材料", "普通")})
        self.assertEqual(items["神话宝箱"], {("宝箱", "稀有")})
        self.assertEqual(items["开光石"], {("材料", "传奇")})
        self.assertEqual(items["势不可挡护手"], {("装备", "品质待核")})
        self.assertEqual(items["唤风者之靴"], {("装备", "品质待核")})

    def test_recipe_uses_bundled_glyphs_when_optional_template_is_absent(self):
        original = Path.is_file
        def public_only(path):
            return "references" not in path.parts and original(path)
        tbh_vision.template.cache_clear()
        self.addCleanup(tbh_vision.template.cache_clear)
        with patch.object(Path, "is_file", public_only):
            glyph = tbh_vision.template("cube-corrosion-option")
            self.assertEqual(glyph.shape, (21, 38, 3))
            self.assertGreater(glyph.std(), 5)
            self.assertIsNotNone(tbh_vision.template("torment-glyph"))
            self.assertIsNotNone(tbh_vision.template("route-39-selected"))

    def test_dashboard_with_an_empty_runtime(self):
        self.assertTrue(UI.is_file())
        with TemporaryDirectory() as temp:
            reader = BoardAPI(Path(temp), readonly=True)
            result = reader.snapshot()["data"]
            self.assertFalse(result["warnings"])
            self.assertEqual(result["loot"], [])
            self.assertFalse(result["market_update"]["running"])
            self.assertEqual(list(Path(temp).iterdir()), [])
