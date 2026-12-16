import unittest

from scripts.listing_signals import COLUMNS, listing_rows

SHOP = "00000000-0000-0000-0000-000000000001"
OTHER = "00000000-0000-0000-0000-000000000002"
LINK = f"/tokorozawa/shop-detail/{SHOP}/"


def parse(page="", pickups=(), news=()):
    return listing_rows(page, "tokorozawa", "2026-12-15 13:00",
                        "2026-12-15T13:05:44+09:00", {2: SHOP}, pickups, news)


class ListingSignalsTests(unittest.TestCase):
    def test_thumbnail_is_stable_and_scoped(self):
        card = f'<a href="{LINK}"><img src="/uploads/shop.jpg"></a>'
        page = f"""
        <div class="ranking-pr shop-ranking">{card.replace("shop.jpg", "ad.jpg")}</div>
        <div class="shop-ranking">
          <a href="{LINK}?ref=a"><img src="placeholder" data-src="/uploads/shop.jpg?v=2"></a>
          {card}<img src="/uploads/outside.jpg">
          <a href="{LINK}news/"><img src="/uploads/news.jpg"></a>
          <a href="{LINK.replace('tokorozawa', 'another')}"><img src="/uploads/other.jpg"></a>
          <script>{card.replace("shop.jpg", "dummy.jpg")}</script>
        </div>"""
        rows = parse(page)
        self.assertEqual(rows, parse(card))
        self.assertEqual(len(rows), 1)
        self.assertEqual(list(rows[0]), COLUMNS)
        self.assertEqual(len(rows[0]["thumbnail_keys"]), 16)
        self.assertNotEqual(rows, parse(card.replace("shop.jpg", "other.jpg")))
        self.assertNotIn("shop.jpg", repr(rows))
        self.assertEqual(parse(f'<div class="shop-ranking ranking-pr">{card}</div>'), [])
        self.assertEqual(parse(f'<a href="{LINK}"><img src="?ref=/uploads/file"></a>'), [])

    def test_one_row_per_shop_and_aligned_positions(self):
        pickups = [
            dict(shop_uuid=SHOP, position=1, therapist_id="123456789", is_new=0),
            dict(shop_uuid=OTHER, position=2, therapist_id="123456789", is_new=1),
            dict(shop_uuid=SHOP, position=3, therapist_id="987654321", is_new=1),
        ]
        posts = [
            dict(shop_uuid=SHOP, news_id="9", title="sample title", posted_at_jst="2026-12-15 12:35"),
            dict(shop_uuid=OTHER, news_id="8", title="sample title"),
            dict(shop_uuid=SHOP, news_id="7", title=""),
        ]
        one, two = parse(pickups=pickups, news=posts)
        self.assertEqual(one["rank"], 2)
        self.assertEqual(two["rank"], "")
        self.assertEqual(one["pickup_positions"], "1|3")
        self.assertEqual(one["pickup_new"], "0|1")
        self.assertNotIn("123456789", repr(one))
        self.assertNotEqual(one["pickup_keys"].split("|")[0], two["pickup_keys"])
        self.assertEqual(one["news_positions"], "1|3")
        self.assertEqual(one["news_ids"], "9|7")
        self.assertEqual(one["news_title_keys"], two["news_title_keys"] + "|")
        self.assertNotIn("sample title", repr(one))
        self.assertEqual(one["news_posted_jst"], "2026-12-15 12:35|")
        self.assertEqual(parse(), [])
