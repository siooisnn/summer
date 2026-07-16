import json
import tempfile
import unittest
from pathlib import Path

from src.mcp_server import TOOLS
from src.store import SummerStore


class WaterlineAndUpdateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp_dir.name)
        self.store = SummerStore(self.data_dir)
        for name in ("lixia", "xiaoman", "mangzhong"):
            (self.data_dir / f"{name}.md").write_text(name, encoding="utf-8")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def write_json(self, filename: str, rows: list[dict]) -> None:
        (self.data_dir / filename).write_text(
            json.dumps(rows, ensure_ascii=False),
            encoding="utf-8",
        )

    def write_jsonl(self, filename: str, rows: list[dict]) -> None:
        (self.data_dir / filename).write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
            encoding="utf-8",
        )

    def test_update_item_edits_title_content_and_weight_in_all_three_layers(self) -> None:
        self.write_json("xiazhi.json", [{"id": "xz-1", "title": "old", "content": "old", "weight": 5}])
        self.write_json("rain.json", [{"id": "rain-1", "title": "old", "content": "old", "status": "open"}])
        self.write_jsonl("xiaoshu.jsonl", [{"id": "xs-1", "title": "old", "content": "old"}])

        xiazhi = self.store.update_item("xiazhi", "xz-1", {"title": "new xz", "content": "xz body", "weight": 8})
        rain = self.store.update_item("rain", "rain-1", {"title": "new rain", "content": "rain body", "weight": 7})
        xiaoshu = self.store.update_item("xiaoshu", "xs-1", {"title": "new xs", "content": "xs body", "weight": 9})

        self.assertEqual(("new xz", "xz body", 8), (xiazhi["title"], xiazhi["content"], xiazhi["weight"]))
        self.assertEqual(("new rain", "rain body", 7), (rain["title"], rain["content"], rain["weight"]))
        self.assertEqual(("new xs", "xs body", 9), (xiaoshu["title"], xiaoshu["content"], xiaoshu["weight"]))
        self.assertEqual("open", rain["status"])

    def test_new_rain_and_xiaoshu_items_keep_their_weight(self) -> None:
        rain = self.store.remember("todo", layer="rain", title="rain", weight=7)
        xiaoshu = self.store.remember("diary", layer="xiaoshu", title="xiaoshu", weight=8)

        self.assertEqual(7, rain["weight"])
        self.assertEqual(8, xiaoshu["weight"])

    def test_list_below_waterline_includes_missing_weight_as_five(self) -> None:
        self.write_json(
            "xiazhi.json",
            [
                {"id": "xz-low", "title": "low core", "content": "a", "weight": 5},
                {"id": "xz-safe", "title": "safe core", "content": "b", "weight": 6},
            ],
        )
        self.write_jsonl(
            "xiaoshu.jsonl",
            [
                {"id": "xs-missing", "title": "old diary", "content": "c"},
                {"id": "xs-safe", "title": "safe diary", "content": "d", "weight": 8},
            ],
        )
        self.write_json(
            "rain.json",
            [
                {"id": "rain-low", "title": "low task", "content": "e", "weight": 4},
                {"id": "rain-safe", "title": "safe task", "content": "f", "weight": 6},
            ],
        )

        result = self.store.list_below_waterline()

        self.assertEqual(3, result["count"])
        self.assertEqual({"xiazhi": 1, "xiaoshu": 1, "rain": 1}, result["by_layer"])
        self.assertEqual({"xz-low", "xs-missing", "rain-low"}, {item["id"] for item in result["items"]})
        missing = next(item for item in result["items"] if item["id"] == "xs-missing")
        self.assertEqual(5, missing["weight"])

    def test_wake_adds_all_layer_counts_and_core_deadline_warning(self) -> None:
        self.write_json(
            "xiazhi.json",
            [
                {"id": "xz-low", "title": "需要提权", "content": "below", "weight": 5},
                {"id": "xz-safe", "title": "稳定核心", "content": "safe", "weight": 7},
            ],
        )
        self.write_jsonl("xiaoshu.jsonl", [{"id": "xs-low", "title": "小暑", "content": "entry"}])
        self.write_json("rain.json", [{"id": "rain-low", "title": "rain", "content": "todo", "status": "open"}])
        self.write_json("ferry.json", [{"id": "ferry-1", "title": "handoff", "content": "old", "expires_at": "2000-01-01T00:00:00+08:00"}])
        self.write_json("sunny_files.json", [{"id": "sea-1", "title": "sea", "content": "readonly"}])

        wake = self.store.wake()

        stats_line = next(line for line in wake.splitlines() if line.startswith("水位统计｜"))
        self.assertIn("立夏 1｜小满 1｜芒种 1", stats_line)
        self.assertIn("夏至 2（<6: 1）", stats_line)
        self.assertIn("小暑 1（<6: 1）", stats_line)
        self.assertIn("rain 1（<6: 1）", stats_line)
        self.assertIn("ferry 1｜sea 1", stats_line)
        self.assertIn("换窗死线下的核心记忆：需要提权", stats_line)

    def test_mcp_exposes_update_and_waterline_tools(self) -> None:
        tools = {tool["name"]: tool for tool in TOOLS}
        self.assertIn("update_item", tools)
        self.assertIn("list_below_waterline", tools)
        self.assertEqual(
            ["rain", "xiazhi", "xiaoshu"],
            tools["update_item"]["inputSchema"]["properties"]["layer"]["enum"],
        )


if __name__ == "__main__":
    unittest.main()
