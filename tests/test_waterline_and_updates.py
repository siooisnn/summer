import json
import tempfile
import unittest
from pathlib import Path

from src.mcp_server import TOOLS
from src.store import SummerStore


class SimplifiedToolsAndEditTests(unittest.TestCase):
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

    def test_mcp_exposes_exactly_five_tools(self) -> None:
        self.assertEqual(
            ["wake", "search", "edit", "read", "daily_review"],
            [tool["name"] for tool in TOOLS],
        )
        edit_layers = TOOLS[2]["inputSchema"]["properties"]["layer"]["enum"]
        search_layers = TOOLS[1]["inputSchema"]["properties"]["layers"]["items"]["enum"]
        self.assertIn("ferry", edit_layers)
        self.assertIn("sea", edit_layers)
        self.assertNotIn("sea", search_layers)

    def test_edit_updates_title_content_and_weight_in_weighted_layers(self) -> None:
        self.write_json("xiazhi.json", [{"id": "xz-1", "title": "old", "content": "old", "weight": 5}])
        self.write_json("rain.json", [{"id": "rain-1", "title": "old", "content": "old", "status": "open"}])
        self.write_jsonl("xiaoshu.jsonl", [{"id": "xs-1", "title": "old", "content": "old"}])

        xiazhi = self.store.edit("update", "xiazhi", "xz-1", title="new xz", content="xz body", weight=8)["result"]
        rain = self.store.edit("update", "rain", "rain-1", title="new rain", content="rain body", weight=7)["result"]
        xiaoshu = self.store.edit("update", "xiaoshu", "xs-1", title="new xs", content="xs body", weight=9)["result"]

        self.assertEqual(("new xz", "xz body", 8), (xiazhi["title"], xiazhi["content"], xiazhi["weight"]))
        self.assertEqual(("new rain", "rain body", 7), (rain["title"], rain["content"], rain["weight"]))
        self.assertEqual(("new xs", "xs body", 9), (xiaoshu["title"], xiaoshu["content"], xiaoshu["weight"]))
        self.assertEqual("open", rain["status"])

    def test_edit_add_update_delete_ferry_uses_direct_write_path(self) -> None:
        added = self.store.edit(
            "add",
            "ferry",
            content="跨端交接",
            title="ferry 写入验证",
            ttl_hours=48,
        )["result"]
        self.assertEqual(48, added["ttl_hours"])
        self.assertEqual(added["id"], self.store.read(layers=["ferry"], include_closed=True)["results"][0]["items"][0]["id"])

        updated = self.store.edit(
            "update",
            "ferry",
            added["id"],
            title="已更新",
            content="更新后的交接",
            ttl_hours=24,
        )["result"]
        self.assertEqual(("已更新", "更新后的交接", 24), (updated["title"], updated["content"], updated["ttl_hours"]))

        deleted = self.store.edit("delete", "ferry", added["id"])["result"]
        self.assertEqual({"deleted": added["id"]}, deleted)
        self.assertEqual(0, self.store.read(layers=["ferry"], include_closed=True)["count"])

    def test_document_layers_append_replace_but_cannot_delete(self) -> None:
        self.store.edit("add", "mangzhong", title="新的来时路", content="追加段落")
        self.assertEqual(
            "mangzhong\n\n## 新的来时路\n\n追加段落\n",
            (self.data_dir / "mangzhong.md").read_text(encoding="utf-8"),
        )

        self.store.edit("add", "mangzhong", content="没有标题的补记")
        appended = (self.data_dir / "mangzhong.md").read_text(encoding="utf-8")
        self.assertIn("## 芒种补记｜", appended)
        self.assertTrue(appended.endswith("没有标题的补记\n"))

        self.store.edit("update", "mangzhong", content="完整替换")
        self.assertEqual("完整替换\n", (self.data_dir / "mangzhong.md").read_text(encoding="utf-8"))

        with self.assertRaisesRegex(ValueError, "cannot be deleted"):
            self.store.edit("delete", "mangzhong")

    def test_wake_hides_waterline_and_low_weight_xiazhi(self) -> None:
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
        self.write_json("sea_files.json", [{"id": "sea-1", "title": "sea", "content": "readonly"}])

        wake = self.store.wake()
        stats_line = self.store.waterline_summary()
        self.assertIn("立夏 1｜小满 1｜芒种 1", stats_line)
        self.assertIn("夏至 2（<6: 1）", stats_line)
        self.assertIn("小暑 1（<6: 1）", stats_line)
        self.assertIn("rain 1（<6: 1）", stats_line)
        self.assertIn("ferry 1｜sea 1", stats_line)
        self.assertIn("换窗死线下的核心记忆：需要提权", stats_line)
        self.assertNotIn("水位统计｜", wake)
        self.assertNotIn("换窗死线下的核心记忆", wake)
        self.assertNotIn("需要提权", wake)
        self.assertNotIn("below", wake)
        self.assertIn("稳定核心", wake)
        self.assertIn("safe", wake)

    def test_wake_parts_use_the_canonical_top_five_xiazhi_selection(self) -> None:
        self.write_json(
            "xiazhi.json",
            [
                {
                    "id": f"xz-{index}",
                    "date": "2026-09-04",
                    "title": f"xiazhi-marker-{index}",
                    "content": f"content-{index}",
                    "weight": weight,
                    "activation_count": 0,
                    "last_active": "2026-09-04",
                }
                for index, weight in enumerate([10, 9, 8, 7, 6, 6, 6])
            ],
        )

        parts = self.store.wake_parts()

        self.assertEqual(5, parts["dynamic"].count("xiazhi-marker-"))
        self.assertEqual(self.store.wake(), f"{parts['stable']}\n\n{parts['dynamic']}")


if __name__ == "__main__":
    unittest.main()
