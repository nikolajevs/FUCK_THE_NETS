import json
import tempfile
import unittest
from pathlib import Path

from scripts import scraper_log
from scripts.feed_health import Report
from scripts.run_scrapers import Job, Result
from scripts.stores import Store

A = Store("alpha", "Alpha", "scrape_alpha.py", "data/alpha-offers.json", "x")
B = Store("beta", "Beta", "scrape_beta.py", "data/beta-offers.json", "x")


def result(store, code=0, lines=()):
    return Result(Job(store.label, ("x",)), code, 2.5, list(lines))


def report(store, status="ok", notes=()):
    return Report(store, status, list(notes), {"offers": 10, "review": 1})


class ScraperLogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "scraper-log.json"

    def tearDown(self):
        self.temp.cleanup()

    def read(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def test_run_is_recorded_with_status_and_lines(self):
        scraper_log.record_run(
            [result(A, lines=["start", "done"]), result(B, code=3, lines=["boom"])],
            [report(A), report(B, "failed", ["scraper exited with an error"])],
            "2026-12-03T04:17:00+00:00", 12.34, stores=[A, B], path=self.path)
        payload = self.read()
        self.assertEqual(payload["updatedAt"], "2026-12-03T04:17:00+00:00")
        run = payload["runs"][0]
        self.assertEqual(run["seconds"], 12.3)
        self.assertEqual(run["scope"], ["alpha", "beta"])  # a subset of the registry
        alpha, beta = run["stores"]
        self.assertEqual((alpha["id"], alpha["ok"], alpha["lines"]), ("alpha", True, ["start", "done"]))
        self.assertEqual((beta["ok"], beta["status"], beta["notes"]),
                         (False, "failed", ["scraper exited with an error"]))
        self.assertEqual(beta["metrics"]["offers"], 10)

    def test_partial_run_keeps_scope(self):
        scraper_log.record_run([result(A)], [report(A)], "2026-12-03T05:00:00+00:00", 1.0,
                               stores=[A], path=self.path)
        self.assertEqual(self.read()["runs"][0]["scope"], ["alpha"])

    def test_runs_append_and_old_ones_are_pruned(self):
        for index in range(scraper_log.RUNS_LIMIT + 5):
            scraper_log.record_run([result(A)], [report(A)],
                                   f"2026-12-{index + 1:02d}T04:00:00+00:00", 1.0,
                                   stores=[A, B], path=self.path)
        runs = self.read()["runs"]
        self.assertEqual(len(runs), scraper_log.RUNS_LIMIT)
        self.assertEqual(runs[-1]["at"], f"2026-12-{scraper_log.RUNS_LIMIT + 5:02d}T04:00:00+00:00")

    def test_long_output_keeps_head_and_tail(self):
        lines = [f"line {i}" for i in range(1000)]
        trimmed, dropped = scraper_log._trim_lines(lines)
        self.assertEqual(trimmed[0], "line 0")
        self.assertEqual(trimmed[-1], "line 999")
        self.assertIn("пропущено строк: 880", trimmed[scraper_log.LINES_HEAD])
        self.assertEqual(len(trimmed), scraper_log.LINES_HEAD + scraper_log.LINES_TAIL + 1)
        self.assertEqual(dropped, 880)
        long_line, _ = scraper_log._trim_lines(["x" * 5000])
        self.assertEqual(len(long_line[0]), scraper_log.LINE_CHARS)

    def test_file_size_cap_drops_oldest_runs(self):
        big = ["y" * scraper_log.LINE_CHARS] * (scraper_log.LINES_HEAD + scraper_log.LINES_TAIL)
        many = [Store(f"s{i}", f"S{i}", "x.py", f"data/s{i}.json", "x") for i in range(13)]
        for index in range(10):
            scraper_log.record_run([result(store, lines=big) for store in many],
                                   [report(store) for store in many],
                                   f"2026-12-{index + 1:02d}T04:00:00+00:00", 1.0,
                                   stores=many, path=self.path)
        self.assertLessEqual(self.path.stat().st_size, scraper_log.MAX_FILE_BYTES)
        runs = self.read()["runs"]
        self.assertLess(len(runs), 10)
        self.assertEqual(runs[-1]["at"], "2026-12-10T04:00:00+00:00")

    def test_broken_existing_file_is_replaced(self):
        self.path.write_text("{not json", encoding="utf-8")
        scraper_log.record_run([result(A)], [report(A)], "2026-12-03T04:00:00+00:00", 1.0,
                               stores=[A, B], path=self.path)
        self.assertEqual(len(self.read()["runs"]), 1)


if __name__ == "__main__":
    unittest.main()