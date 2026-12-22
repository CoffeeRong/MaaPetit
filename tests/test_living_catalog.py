"""The furniture and clothing catalog: the sync script's reader, and the data it wrote."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from sync_living_catalog import Ids, Labels, _drop_empty, catalog_labels, parse_chunk, parse_furniture_page

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "client" / "src" / "data"
HANDBOOK = DATA / "handbook"
LOCALES = ("en", "zh-TW", "ja", "ko", "vi")


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _row(key: str, value: str) -> str:
    return f'<div class="frow"><span class="fk">{key}</span><span class="fv" ><span>{value}</span></span></div>'


def _way(title: str, extra: str = "") -> str:
    return f'<div class="wayr"><span class="wi"><img src="a.webp"></span><div><span >{title}</span>{extra}</div></div>'


class ChunkTest(unittest.TestCase):
    def test_reads_the_literals_the_site_uses(self):
        source = "var e={count:2,on:!0,off:!1,none:null,gone:void 0,1e3:`千`,list:[{name:`a\\`b`,n:.5},{name:'c',n:-2}]," \
                 "id:JSON.parse(`{\"rocking-chair\":2046,\"x\":null}`)};export{e as default};"
        self.assertEqual(parse_chunk(source), {
            "count": 2, "on": True, "off": False, "none": None, "gone": None, "1e3": "千",
            "list": [{"name": "a`b", "n": 0.5}, {"name": "c", "n": -2}], "id": {"rocking-chair": 2046, "x": None}})

    def test_refuses_code(self):
        for source in ("var e={a:f(1)};", "var e={a:`${b}`};", "var e={a:b};", "let x=1;"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                parse_chunk(source)


class PageTest(unittest.TestCase):
    def page(self, rows: str, ways: str) -> str:
        return f"<html><head></head><body><main><section>{rows}</section><section>{ways}</section></main></body></html>"

    def test_a_craftable_piece(self):
        craft = '<div class="fu-mats"><span class="fu-mat"><img>竹子 ×10</span><span class="fu-mat"><img>碎木 ×8</span></div>'
        page = parse_furniture_page(self.page(
            _row("种类", "床 · 单人床") + _row("尺寸", "2 × 1格") + _row("材料", "布艺, 竹制") + _row("套组", "听丰年")
            + _row("售价", "1,084 碎钱"), _way("手工图桌制作", craft) + _way("云果赠礼获得")))
        self.assertEqual((page.sub, page.size, page.materials, page.set, page.sell),
                         ("单人床", (2.0, 1.0), ["布艺", "竹制"], "听丰年", 1084))
        self.assertEqual((page.craft, page.glenn, page.sources), ({"竹子": 10, "碎木": 8}, None, ["云果赠礼获得"]))

    def test_a_shop_piece_without_a_size(self):
        page = parse_furniture_page(self.page(_row("种类", "床") + _row("售价", "80 碎钱"),
                                              _way("格连商店", "<span><img>400 碎钱</span>")))
        self.assertEqual((page.sub, page.size, page.sell, page.glenn, page.craft, page.sources), ("", None, 80, 400, {}, []))


class PairingTest(unittest.TestCase):
    def test_a_shared_name_takes_the_sites_own_id_or_the_lowest(self):
        ids = Ids({"150279": "木椅", "1969": "木椅", "3": "石椅"})
        self.assertEqual((ids.find("石椅"), ids.find("木椅", 150279), ids.find("木椅"), ids.find("木椅", 7)), (3, 150279, 1969, 1969))
        self.assertIsNone(ids.find("没有这件"))
        self.assertEqual(ids.missing, {"没有这件"})

    def test_labels_pair_by_position_only_when_both_pages_list_as_many(self):
        labels = Labels()
        labels.pair("en", ["木制", "布艺"], ["Wood", "Fabric"])
        labels.pair("en", ["石制", "竹制"], ["Stone"])
        self.assertEqual(labels.texts["en"], {"木制": "Wood", "布艺": "Fabric"})
        self.assertEqual(labels.missing(["木制", "石制"])["en"], ["石制"])


class ItemTest(unittest.TestCase):
    def test_empty_fields_are_left_out_and_a_zero_stays(self):
        item = {"id": "1", "sell": 0, "dye": False, "set": "", "glenn": None, "sources": [], "craft": {}}
        self.assertEqual(_drop_empty(item), {"id": "1", "sell": 0})


class DataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.names = _load(DATA / "gametaItemNames.json")
        cls.furniture = _load(HANDBOOK / "furniture.json")
        cls.clothing = _load(HANDBOOK / "clothing.json")
        cls.labels = _load(HANDBOOK / "locales" / "living.json")["labels"]

    def test_items_are_the_games_items_in_id_order(self):
        for name, catalog in (("furniture", self.furniture), ("clothing", self.clothing)):
            items = catalog["items"]
            with self.subTest(name):
                self.assertGreater(len(items), 600)
                ids = [item["id"] for item in items]
                self.assertEqual(ids, sorted(set(ids)))
                self.assertEqual([item["name"] for item in items if self.names.get(str(item["id"]), item["name"]) != item["name"]], [])
                self.assertEqual({item["kind"] for item in items} - set(catalog["kinds"]), set())
                self.assertTrue(all(1 <= item["quality"] <= 5 for item in items))
                self.assertEqual({item["set"] for item in items if "set" in item} - set(catalog["sets"]), set())
        self.assertFalse({item["id"] for item in self.furniture["items"]} & {item["id"] for item in self.clothing["items"]})
        unnamed = {item["kind"] for item in (*self.furniture["items"], *self.clothing["items"]) if str(item["id"]) not in self.names}
        self.assertLessEqual(unnamed, {"tools", "skin-tone"})  # their names are in locales/living.json

    def test_crafting_costs_name_real_materials(self):
        craftable = [item for item in self.furniture["items"] if "craft" in item]
        self.assertGreater(len(craftable), 250)
        for item in craftable:
            for material, count in item["craft"].items():
                # A new material may have no id yet; it is then listed by name, and not many are.
                self.assertTrue(material in self.names or not material.isdigit(), (item["name"], material))
                self.assertGreater(count, 0, item["name"])
        numbered = {material for item in craftable for material in item["craft"] if material.isdigit()}
        self.assertEqual({key: self.names[key] for key in numbered}, self.furniture["materials"])
        unnumbered = {material for item in craftable for material in item["craft"] if not material.isdigit()}
        self.assertLess(len(unnumbered), 5, unnumbered)
        self.assertFalse(any("craft" in item for item in self.clothing["items"]))

    def test_prices_say_where_and_in_what(self):
        for name, catalog, shop in (("furniture", self.furniture, 400), ("clothing", self.clothing, 350)):
            with self.subTest(name):
                items = catalog["items"]
                self.assertGreater(sum("glenn" in item for item in items), shop)
                self.assertFalse(any("格连商店" in source for item in items for source in item.get("sources", [])))
                # A price elsewhere always has a place and a currency.
                self.assertFalse([item["name"] for item in items if "price" in item and not (item.get("sources") and "currency" in item)])
                self.assertFalse([item["name"] for item in items if "currency" in item and "price" not in item])

    def test_every_label_has_a_translation(self):
        used = catalog_labels(self.names, self.furniture, self.clothing)
        self.assertEqual(set(self.labels), set(LOCALES))
        for locale in LOCALES:
            with self.subTest(locale):
                self.assertEqual(used - set(self.labels[locale]), set())
                self.assertEqual(set(self.labels[locale]) - used, set())  # nothing left over


if __name__ == "__main__":
    unittest.main()
