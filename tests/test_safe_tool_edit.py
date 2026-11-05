import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.mcp_server import SummerMCPHandler, TOOLS
from src.store import SummerStore


class SafeToolEditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = SummerStore(Path(self.temp.name))
        self.handler = object.__new__(SummerMCPHandler)
        self.factory = patch("src.mcp_server.SummerStore", return_value=self.store)
        self.factory.start()

    def tearDown(self):
        self.factory.stop()
        self.temp.cleanup()

    def edit(self, layer, **args):
        return self.handler.call_tool("edit", {"layer": layer, **args})

    def test_append_and_exact_fragment_update_preserve_other_content(self):
        for layer in ("lixia", "xiaoman"):
            self.store.update_layer(layer, "第一段\n\n喜欢茶\n\n最后一段")
            self.edit(layer, action="add", content="新增加的一段")
            self.edit(layer, action="update", old_content="喜欢茶", content="喜欢花茶")
            self.assertEqual("第一段\n\n喜欢花茶\n\n最后一段\n\n新增加的一段\n", self.store.layer_text(layer))

    def test_reject_missing_stale_ambiguous_empty_and_whole_document_without_changes(self):
        for layer in ("lixia", "xiaoman"):
            self.store.update_layer(layer, "开头\n重复 重复\n结尾")
            original = self.store.layer_text(layer)
            for fields in (
                {"action": "update", "content": "替换全文"},
                {"action": "update", "old_content": original.strip(), "content": "替换全文"},
                {"action": "update", "old_content": original, "content": "替换全文"},
                {"action": "update", "old_content": "不存在", "content": "新内容"},
                {"action": "update", "old_content": "重复", "content": "新内容"},
                {"action": "update", "old_content": "开头", "content": " "},
                {"action": "delete"},
            ):
                with self.subTest(layer=layer, fields=fields), self.assertRaises(ValueError):
                    self.edit(layer, **fields)
                self.assertEqual(original, self.store.layer_text(layer))

    def test_manual_editor_and_other_item_tools_keep_existing_behavior(self):
        self.store.update_layer("lixia", "手动全文编辑仍可用")
        added = self.store.edit_from_tool("add", "xiazhi", content="一件事")["result"]
        self.store.edit_from_tool("update", "xiazhi", item_id=added["id"], content="补充")
        self.store.edit_from_tool("delete", "xiazhi", item_id=added["id"])
        with self.assertRaises(ValueError):
            self.store.edit_from_tool("add", "sea", content="不允许")
        schema = next(tool for tool in TOOLS if tool["name"] == "edit")["inputSchema"]
        self.assertEqual("string", schema["properties"]["old_content"]["type"])
