import json
import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from scripts import gemini_pdf_review as ledger
from scripts import usage_history


def day_offset(days: int) -> str:
    return (date.fromisoformat(usage_history.today_utc()) + timedelta(days=days)).isoformat()


class UsageHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "usage-history.json"
        self.env = mock.patch.dict(os.environ, {
            "USAGE_HISTORY_FILE": str(self.path),
            "GEMINI_USAGE_LEDGER": str(Path(self.temp.name) / "usage.json"),
            "GEMINI_DAILY_BUDGET": "10",
        })
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def read_days(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8"))["days"]

    def test_ledger_writes_mirror_into_history(self):
        today = usage_history.today_utc()
        self.assertEqual(ledger.reserve_requests(6, today), 6)
        self.assertEqual(self.read_days()[today]["gemini"], 6)
        ledger.release_requests(3, today)
        self.assertEqual(self.read_days()[today]["gemini"], 3)
        self.assertFalse(self.path.with_suffix(".lock").exists())

    def test_qwen_counters_accumulate(self):
        today = usage_history.today_utc()
        usage_history.record_qwen(today, cards=2)
        usage_history.record_qwen(today, pages=3)
        usage_history.record_qwen(today, cards=1, pages=1)
        entry = self.read_days()[today]
        self.assertEqual((entry["qwenCards"], entry["qwenPages"]), (3, 4))
        self.assertEqual(entry["gemini"], 0)

    def test_invalid_day_and_empty_updates_are_ignored(self):
        usage_history.record_gemini("not-a-date", 5)
        usage_history.record_qwen("2026-13-99", cards=1)
        usage_history.record_qwen(usage_history.today_utc())
        self.assertFalse(self.path.exists())

    def test_old_days_are_pruned(self):
        today = usage_history.today_utc()
        old = day_offset(-(usage_history.KEEP_DAYS + 5))
        self.path.write_text(json.dumps({"days": {
            old: {"gemini": 99, "qwenCards": 0, "qwenPages": 0},
            today: {"gemini": 1, "qwenCards": 0, "qwenPages": 0},
        }}), encoding="utf-8")
        usage_history.record_qwen(today, cards=1)
        days = self.read_days()
        self.assertNotIn(old, days)
        self.assertEqual(days[today]["qwenCards"], 1)

    def test_history_follows_the_ledger_location(self):
        with tempfile.TemporaryDirectory() as temp:
            with mock.patch.dict(os.environ, {"GEMINI_USAGE_LEDGER": str(Path(temp) / "usage.json")},
                                 clear=False):
                os.environ.pop("USAGE_HISTORY_FILE", None)
                self.assertEqual(usage_history.history_path(), Path(temp) / "usage-history.json")
                ledger.reserve_requests(2, usage_history.today_utc())
                self.assertTrue((Path(temp) / "usage-history.json").is_file())
        # the explicit override from setUp is untouched
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()