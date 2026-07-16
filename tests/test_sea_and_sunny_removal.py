import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.store import SummerStore


class SeaAndSunnyRemovalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.data_dir = Path(self.temp_dir.name)
        self.store = SummerStore(self.data_dir)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def write_json(self, filename: str, rows: list[dict]) -> None:
        (self.data_dir / filename).write_text(
            json.dumps(rows, ensure_ascii=False),
            encoding="utf-8",
        )

    def test_snapshot_and_read_layer_use_only_sea_files(self) -> None:
        rows = [
            {"id": "sea-1", "title": "first", "content": "one"},
            {"id": "sea-2", "title": "second", "content": "two"},
        ]
        self.write_json("sea_files.json", rows)

        snapshot = self.store.snapshot()
        result = self.store.read_layer("sea", limit=1)

        self.assertEqual(rows, snapshot["sea_files"])
        self.assertNotIn("sunny", snapshot)
        self.assertNotIn("sunny_files", snapshot)
        self.assertEqual(2, result["count"])
        self.assertEqual(rows, result["items"])
        with self.assertRaises(ValueError):
            self.store.read_layer("sunny")

    def test_sea_file_add_update_and_delete_use_sea_file_layer(self) -> None:
        added = self.store.add_sea_file("title", "body", "source.txt")
        self.assertTrue(added["id"].startswith("sea-file-"))

        updated = self.store.update_item("sea_file", added["id"], {"title": "updated"})
        self.assertEqual("updated", updated["title"])
        self.assertTrue((self.data_dir / "sea_files.json").exists())

        deleted = self.store.delete_item("sea_file", added["id"])
        self.assertEqual({"deleted": added["id"]}, deleted)
        self.assertEqual([], self.store.sea_files())

    def test_review_day_writes_only_xiaoshu(self) -> None:
        item = self.store.review_day("2026-07-16", "review body")

        rows = [json.loads(line) for line in (self.data_dir / "xiaoshu.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(item, rows[0])
        self.assertEqual("daily_review", item["source"])
        self.assertFalse((self.data_dir / "sunny.json").exists())

    def test_sea_never_enters_search(self) -> None:
        marker = "SEA_ONLY_MARKER_7291"
        self.write_json("sea_files.json", [{"id": "sea-1", "title": "sea", "content": marker}])

        self.assertEqual([], self.store.search(marker))
        self.assertEqual([], self.store.search_structured(marker)["results"])
        self.assertEqual([], self.store.search_clean(marker)["results"])
        self.assertEqual([], self.store.read_by_ref("sea")["results"])

    def test_legacy_sunny_write_paths_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.store.remember("legacy", layer="sunny")

        result = subprocess.run(
            [sys.executable, "-m", "src.cli", "remember", "legacy", "--layer", "sunny"],
            cwd=Path.cwd(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(0, result.returncode)
        self.assertIn("invalid choice", result.stderr)


if __name__ == "__main__":
    unittest.main()
