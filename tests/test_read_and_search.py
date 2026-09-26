import json
import tempfile
import unittest
from pathlib import Path

from src.store import SummerStore


class UnifiedReadAndSearchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp_dir.name)
        self.store = SummerStore(self.data_dir)
        for name in ("lixia", "xiaoman", "mangzhong"):
            (self.data_dir / f"{name}.md").write_text(f"{name} document", encoding="utf-8")
        (self.data_dir / "xiazhi.json").write_text(
            json.dumps([
                {"id": "xz-1", "date": "2026-07-17", "title": "核心", "content": "关键词甲", "weight": 8},
            ], ensure_ascii=False),
            encoding="utf-8",
        )
        (self.data_dir / "xiaoshu.jsonl").write_text(
            "\n".join([
                json.dumps({"id": "xs-1", "date": "2026-07-16", "title": "小暑碎片 6", "content": "关键词乙", "weight": 7}, ensure_ascii=False),
                json.dumps({"id": "xs-2", "date": "2026-07-17", "title": "当天", "content": "关键词丙", "weight": 5}, ensure_ascii=False),
            ]) + "\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_read_single_multiple_item_date_and_reference(self) -> None:
        single = self.store.read(layers=["lixia"])
        multiple = self.store.read(layers=["lixia", "xiazhi"])
        item = self.store.read(layers=["xiazhi"], item_id="xz-1")
        day = self.store.read(layers=["xiaoshu"], date_value="2026-07-17")
        fragment = self.store.read(ref="小暑碎片6")

        self.assertEqual("document", single["results"][0]["type"])
        self.assertEqual(["lixia", "xiazhi"], multiple["layers"])
        self.assertEqual("xz-1", item["results"][0]["items"][0]["id"])
        self.assertEqual(["xs-2"], [row["id"] for row in day["results"][0]["items"]])
        self.assertEqual(["xs-1"], [row["id"] for row in fragment["results"][0]["items"]])

    def test_search_supports_layer_date_and_weight_filters(self) -> None:
        layer_only = self.store.search("关键词", layers=["xiazhi"])
        date_only = self.store.search("关键词", date_from="2026-07-17", date_to="2026-07-17")
        high_weight = self.store.search("关键词", min_weight=6)

        self.assertEqual({"xiazhi"}, {row["layer"] for row in layer_only["results"]})
        self.assertEqual({"xz-1", "xs-2"}, {row["id"] for row in date_only["results"]})
        self.assertEqual({"xz-1", "xs-1"}, {row["id"] for row in high_weight["results"]})

    def test_read_unknown_layer_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "unknown layer"):
            self.store.read(layers=["sunny"])


if __name__ == "__main__":
    unittest.main()
