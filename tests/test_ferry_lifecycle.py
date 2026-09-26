import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.store import SummerStore


CST = timezone(timedelta(hours=8))


class FerryLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp_dir.name)
        self.store = SummerStore(self.data_dir)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def write_ferry(self, rows: list[dict[str, str]]) -> None:
        (self.data_dir / "ferry.json").write_text(
            json.dumps(rows, ensure_ascii=False),
            encoding="utf-8",
        )

    def test_expired_ferry_sinks_in_state_and_stays_out_of_wake(self) -> None:
        now = datetime.now(CST)
        expired = {
            "id": "expired",
            "title": "expired handoff",
            "content": "old ferry content",
            "created_at": (now - timedelta(hours=30)).isoformat(),
            "expires_at": (now - timedelta(hours=6)).isoformat(),
        }
        active = {
            "id": "active",
            "title": "active handoff",
            "content": "current ferry content",
            "created_at": (now - timedelta(hours=1)).isoformat(),
            "expires_at": (now + timedelta(hours=23)).isoformat(),
        }
        self.write_ferry([expired, active])

        self.assertEqual(["active", "expired"], [item["id"] for item in self.store.snapshot()["ferry"]])
        wake = self.store.wake()
        parts = self.store.wake_parts()
        self.assertEqual(wake, f"{parts['stable']}\n\n{parts['dynamic']}")
        self.assertIn("current ferry content", wake)
        self.assertNotIn("old ferry content", wake)
        self.assertIn("current ferry content", parts["dynamic"])
        self.assertNotIn("old ferry content", parts["dynamic"])

    def test_adding_ferry_does_not_prune_expired_history(self) -> None:
        now = datetime.now(CST)
        rows = []
        for index in range(12):
            created_at = now - timedelta(days=index + 2)
            rows.append(
                {
                    "id": f"history-{index}",
                    "title": f"history {index}",
                    "content": f"content {index}",
                    "created_at": created_at.isoformat(),
                    "expires_at": (created_at + timedelta(hours=24)).isoformat(),
                }
            )
        self.write_ferry(rows)

        self.store.add_ferry("new handoff")

        saved = json.loads((self.data_dir / "ferry.json").read_text(encoding="utf-8"))
        self.assertEqual(13, len(saved))
        self.assertTrue(any(item["id"] == "history-11" for item in saved))


if __name__ == "__main__":
    unittest.main()
