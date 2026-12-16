import csv
import gzip
import tempfile
import unittest
from pathlib import Path

from scripts.detail_coverage import PAGES, report


class CoverageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "data_test"

    def write(self, slot, rows, run=None, compressed=False):
        day = slot[:10]
        if run:
            p = self.data / "detail_runs" / day[:4] / day / (run + ".csv")
            fields = ["slot_jst", "fetched_at_jst", "area_slug", "shop_uuid", "page", "status"]
        else:
            p = self.data / "rankings" / day[:4] / (day + (".csv.gz" if compressed else ".csv"))
            fields = ["slot_jst", "area_slug", "shop_uuid", "has_thumbnail"]
        p.parent.mkdir(parents=True, exist_ok=True)
        with (gzip.open if compressed else open)(p, "wt", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(fields)
            for row in rows:
                writer.writerow(([slot, slot] if run else [slot]) + row)

    def test_midnight_across_year_and_retries(self):
        self.write("2026-12-31 22:00", [["a", "old", 1], ["b", "x", 1]], compressed=True)
        self.write("2027-01-01 00:00", [["a", "s", 1], ["a", "s", 1], ["a", "t", 1], ["a", "u", 0]])
        self.write("2026-12-31 00:00", [["a", "s", "shop", "ok"]], "00")
        self.write("2026-12-31 01:00", [["a", "s", "video", "ok"]], "01")
        self.write("2026-12-31 21:00", [["a", "s", "news", "http_500"], ["a", "s", "video", "http_429"]], "21")
        self.write("2027-01-01 00:00", [["a", "s", "news", "unparsed"], ["a", "s", "shop", "budget"],
                                         ["a", "u", "shop", "ok"], ["a", "old", "shop", "ok"]], "00")
        self.write("2027-01-01 00:00", [["b", "x", page, "ok"] for page in PAGES], "00retry")
        text = report(self.data)
        self.assertIn("2026-12-31 01:00 ～ 2027-01-01 00:00", text)
        self.assertIn("**全体** | 各最新 | 3 | 1 | 1 |", text)
        self.assertIn("| a | 01/01 00時 | 2 | 0 | 1 | 0 (0.0%) | 0 (0.0%) | 1 (50.0%) | 0 (0.0%) | 2 | 5 |", text)
        self.assertIn("unparsed ×1", text)
        self.assertIn("budget ×1", text)
        self.assertNotIn("http_", text)

    def test_duplicate_uuid_and_newer_run(self):
        self.write("2026-12-16 20:00", [["a", "s", 1], ["b", "s", 1]])
        self.write("2026-12-17 02:00", [["a", "s", p, "ok"] for p in PAGES], "02")
        text = report(self.data)
        self.assertIn("2026-12-17 02:00 JST", text)
        self.assertIn("**全体** | 各最新 | 1 | 1 | 0 |", text)
        self.assertIn("| b | 12/16 20時 | 1 | 0 | 1 |", text)

    def test_empty_and_no_detail_runs(self):
        self.assertIn("取得記録がありません", report(self.data))
        self.write("2026-12-16 20:00", [["a", "s", 1], ["b", "x", 0]])
        self.assertIn("**全体** | 各最新 | 1 | 0 | 1 |", report(self.data))
