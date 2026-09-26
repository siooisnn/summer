import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from io import BytesIO
from pathlib import Path

from src.store import ALL_LAYERS, SummerStore


class SeaAndSunnyRemovalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(dir=Path.cwd())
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

    def test_explicit_read_can_include_full_sea(self) -> None:
        rows = [
            {"id": "sea-1", "title": "first", "content": "one"},
            {"id": "sea-2", "title": "second", "content": "two"},
        ]
        self.write_json("sea_files.json", rows)

        single = self.store.read(layers=["sea"], limit=1)
        all_layers = self.store.read(all_layers=True)

        self.assertEqual(rows, single["results"][0]["items"])
        self.assertEqual(list(ALL_LAYERS), all_layers["layers"])
        sea = next(result for result in all_layers["results"] if result["layer"] == "sea")
        self.assertEqual(rows, sea["items"])

    def test_sea_is_hard_read_only_for_all_edit_actions(self) -> None:
        for action in ("add", "update", "delete"):
            with self.subTest(action=action):
                with self.assertRaisesRegex(ValueError, "sea is read-only"):
                    self.store.edit(action, "sea", item_id="sea-1", content="blocked")
        self.assertFalse((self.data_dir / "sea_files.json").exists())

    def test_docx_upload_appends_metadata_and_preserves_original(self) -> None:
        document_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:r><w:t>第一段</w:t></w:r></w:p>
    <w:p><w:r><w:t>second</w:t><w:tab/><w:t>line</w:t></w:r></w:p>
  </w:body>
</w:document>"""
        buffer = BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("word/document.xml", document_xml)
        original = buffer.getvalue()

        item = self.store.add_sea_file(
            filename="../../赠礼.docx",
            data=original,
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

        self.assertEqual("赠礼.docx", item["filename"])
        self.assertEqual("赠礼", item["title"])
        self.assertEqual("第一段\nsecond\tline", item["content"])
        self.assertEqual(len(original), item["size"])
        self.assertEqual(original, (self.data_dir / item["stored_file"]).read_bytes())
        self.assertEqual([item], self.store.sea_files())
        self.assertEqual([item], self.store.snapshot()["sea_files"])

    def test_text_upload_is_append_only_and_unsupported_types_are_rejected(self) -> None:
        first = self.store.add_sea_file("one.txt", "你好".encode("utf-8"))
        second = self.store.add_sea_file("two.md", b"second")

        self.assertEqual([first, second], self.store.sea_files())
        with self.assertRaisesRegex(ValueError, "unsupported sea file type"):
            self.store.add_sea_file("bad.pdf", b"not a pdf")
        self.assertEqual([first, second], self.store.sea_files())

    def test_review_day_writes_only_xiaoshu(self) -> None:
        item = self.store.review_day("2026-07-16", "review body")

        rows = [json.loads(line) for line in (self.data_dir / "xiaoshu.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(item, rows[0])
        self.assertEqual("daily_review", item["source"])
        self.assertFalse((self.data_dir / "sunny.json").exists())

    def test_sea_never_enters_search_and_results_never_expose_filenames(self) -> None:
        marker = "SEA_ONLY_MARKER_7291"
        self.write_json("sea_files.json", [{"id": "sea-1", "title": "sea", "content": marker}])
        self.write_json("xiazhi.json", [{"id": "xz-1", "title": "summer", "content": "layer marker", "weight": 7}])

        sea_search = self.store.search(marker)
        layer_search = self.store.search("layer marker")
        explicit_sea = self.store.search(marker, layers=["sea"])

        self.assertEqual([], sea_search["results"])
        self.assertEqual(["sea"], explicit_sea["excluded_layers"])
        self.assertEqual([], explicit_sea["results"])
        self.assertEqual("xiazhi", layer_search["results"][0]["layer"])
        self.assertNotIn("source", layer_search["results"][0])
        self.assertNotIn(".json", json.dumps(layer_search, ensure_ascii=False))

    def test_legacy_sunny_write_paths_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.store.edit("add", "sunny", content="legacy")

        result = subprocess.run(
            [sys.executable, "-m", "src.cli", "edit", "add", "sunny", "legacy"],
            cwd=Path.cwd(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(0, result.returncode)
        self.assertIn("invalid choice", result.stderr)


if __name__ == "__main__":
    unittest.main()
