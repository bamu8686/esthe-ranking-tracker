import csv
import gzip
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from scripts.analysis_report import Event, FMT, H, events, report


class AnalysisTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.t = datetime(2026, 12, 13, 14)
        self.event = Event("one", ("area", "shop"), self.t, self.t, "photo", "")

    def write_ranks(self, offsets):
        days = {}
        for i, rank in offsets.items():
            slot = self.t + i*H
            rows = days.setdefault(slot.date(), [])
            if rank is not None:
                rows.append([slot.strftime(FMT), "area", "shop", abs(rank), int(rank > 0)])
            rows.append([slot.strftime(FMT), "area", "another", 12, 1])
        for day, rows in days.items():
            folder = self.data / "rankings" / str(day.year)
            folder.mkdir(parents=True, exist_ok=True)
            gz = day != max(days)
            path = folder / (day.isoformat() + (".csv.gz" if gz else ".csv"))
            with (gzip.open if gz else open)(path, "wt", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(["slot_jst", "area_slug", "shop_uuid", "rank", "has_thumbnail"])
                w.writerows(rows)

    def test_equal_hour_blocks_exclude_estimated_interval(self):
        e = Event("x", self.event.store, self.t.replace(minute=30),
                  self.t + 32*H, "combined", "")
        pairs = list(e.pairs(72))
        self.assertEqual(len(set(pairs)), 72)
        for k in range(3):
            block = pairs[k*24:(k+1)*24]
            self.assertEqual({a.hour for a,b in block}, set(range(24)))
            for a,b in block:
                self.assertEqual(a.hour, b.hour)
                self.assertLess(a, self.t)
                self.assertGreater(b, e.end)
                self.assertEqual(((self.t-a)//H - 1)//24, k)
                self.assertEqual(((b-e.end)//H - 1)//24, k)

    def test_missing_or_free_drop_only_paired_hours(self):
        offsets = {i: 5 if i < 0 else 2 for i in range(-24, 25)}
        del offsets[1]
        offsets[2] = None
        offsets[3] = -6
        offsets[0] = 1
        offsets[-23] = offsets[-22] = offsets[-21] = 1
        self.write_ranks(offsets)
        text = report(self.data, [self.event])
        self.assertIn("有効 21/24組", text)
        self.assertIn("有料外 1、エリア欠測 1、掲載未確認・競合行 1", text)
        self.assertIn("施策前 5.00位 ・ 0/21", text)
        self.assertIn("施策後 2.00位 ・ 21/21", text)
        self.assertEqual(text.count("後半の観測待ち"), 1)

    def test_overlap_and_no_leakage_across_event(self):
        e = Event("two", self.event.store, self.t + 2*H, self.t + 2*H, "video", "")
        other = Event("other", ("area", "another"), self.t, self.t, "photo", "")
        self.write_ranks({i: 1 if i == 0 else 5 for i in range(-72, 73)})
        text = report(self.data, [self.event, e, other])
        self.assertIn("有効 72/72組", text)
        self.assertIn("期間内の別施策　two", text)
        self.assertNotIn("期間内の別施策　other", text)
        self.assertIn("0時の変動 0.00位 → 0.00位（3組）", text)

    def test_blank_end_and_duplicate_event_ids(self):
        path = self.data / "interventions.csv"
        header = "event_id,area_slug,shop_uuid,start_jst,end_jst,kind,note\n"
        row = "one,area,shop,2026-12-13 14:00,,photo,\n"
        path.write_text(header+row, encoding="utf-8-sig")
        self.assertEqual(events(path), [self.event])
        path.write_text(header+row+row, encoding="utf-8")
        with self.assertRaises(ValueError):
            events(path)
