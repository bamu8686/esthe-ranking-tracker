import csv
import gzip
import io
from contextlib import redirect_stdout
import json
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts import collect_details as c
from scripts.public_cards import parse_cards

SHOP = "9d9c4efa-2c13-494c-829e-06a4c9027a91"
CARD = '<a data-code="123" class="therapist-cc"><img src="/uploads/girl-1.jpg?v=4"></a>'
HTML = {
    "therapist": '<li>' + CARD + '<div>待機中</div></li><a class="schedule-cc" data-code="8"><img src="/uploads/girl-b.jpg"></a>',
    "shop": f'<a href="/therapist/{SHOP}/">一覧</a>',
    "news": '<article><img src="/uploads/news/pr.webp"><time datetime="2026-12-10T10:30:00"></time></article>',
    "video": '<li><img src="/video/girl-one.jpg?v=604">3時間前</li><li><img src="/video/girl-two.jpg">2日前</li>',
}


class Details(unittest.TestCase):
    def test_area_plan(self):
        hours = json.loads((c.ROOT/"detail_hours.json").read_text())
        areas = json.loads((c.ROOT/"areas.json").read_text())
        self.assertEqual(len(hours), 24)
        self.assertCountEqual(sum(hours, []), [a["slug"] for a in areas])

    def test_card_keys(self):
        def items(key):
            return parse_cards(key, HTML[key], SHOP)
        self.assertEqual(items("therapist")[0]["schedule_label"], "待機中")
        self.assertEqual(len(items("therapist")), 1)
        self.assertEqual(len(items("shop")), 1)
        self.assertEqual(items("news")[0]["display_time"], "2026-12-10T10:30:00")
        self.assertEqual([r["display_age"] for r in items("video")], ["3時間前", "2日前"])
        self.assertFalse(parse_cards("video", "<h1>Unavailable</h1>", SHOP))
        self.assertNotIn("girl-one", str(items("video")))
        self.assertEqual(items("video"), parse_cards("video", HTML["video"].replace("604","000"), SHOP))
        self.assertNotIn("girl-1", str(items("therapist")))

    def test_replacement_without_count_change(self):
        first = parse_cards("video", HTML["video"], SHOP)
        second = parse_cards("video", HTML["video"].replace("girl-two","girl-abc"), SHOP)
        for x in first:
            x["fetched_at_jst"] = "2026-12-11T13:55:00+09:00"
        m = c.summary(second, first)
        self.assertEqual((m["added"],m["removed"],m["order_changed"]), (1,1,0))
        self.assertEqual(c.summary(first[::-1], first)["order_changed"], 1)

    def test_avatar_is_not_a_video_thumbnail(self):
        video = HTML["video"].replace("3時間前", '<img src="/uploads/girl-avatar.jpg">3時間前')
        self.assertEqual(parse_cards("video", video, SHOP), parse_cards("video", HTML["video"], SHOP))

    def test_sample_and_missing(self):
        pages = []
        class Client:
            def page(self, url):
                pages.append(url)
                k = url.split("/")[3]
                if k == "news":
                    return "http_404",404,""
                return "ok",200,HTML.get(k, HTML["shop"])
        with TemporaryDirectory() as root, redirect_stdout(io.StringIO()):
            data = Path(root)
            p = data/"rankings/2026/2026-12-16.csv.gz"
            p.parent.mkdir(parents=True)
            with gzip.open(p,"wt") as f:
                f.write("slot_jst,area_slug,shop_uuid,has_thumbnail\n"
                        f"2026-12-16 23:00,tokorozawa,{SHOP},1\n"
                        "2026-12-16 23:00,tokorozawa,free,0\n")
            t = datetime(2026,12,17,1,tzinfo=c.JST)
            self.assertEqual(c.collect(data,data,t,True,Client), 1)
            c.collect(data,data,t,True,Client)
            self.assertEqual(len(pages),4)
            self.assertTrue(all(url.startswith(c.BASE+"/") for url in pages))
            self.assertFalse(any("/esthe-ranking/" in url for url in pages))
            with c.bucket(data,"detail_runs",t).open() as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(rows[-1]["item_count"], "")
            self.assertEqual(rows[-1]["status"], "http_404")
            self.assertEqual(len(c.old_items(data,t+c.dt.timedelta(days=1))),3)
        with self.assertRaises(ValueError):
            c.page_url("bad/../",SHOP,"shop")
