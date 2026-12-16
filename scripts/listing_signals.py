"""毎時取得済みのエリア一覧から、店ごとの表示内容を集約する。追加通信はしない。"""

import hashlib
import re
from collections import defaultdict
from html.parser import HTMLParser


COLUMNS = [
    "slot_jst", "fetched_at_jst", "area_slug", "shop_uuid", "rank",
    "thumbnail_keys", "pickup_positions", "pickup_keys", "pickup_new",
    "news_positions", "news_ids", "news_title_keys", "news_posted_jst",
]


def _key(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16] if value else ""


def _path(url):
    return (url or "").strip().split("?", 1)[0].split("#", 1)[0]


class _Thumbnails(HTMLParser):
    """一覧の店舗詳細リンク内の img のみ。広告と同一画像の重複を除く。"""

    def __init__(self, area, shops):
        super().__init__()
        self.link = re.compile(
            r"(?:(?:https?:)?//(?:www\.)?esthe-ranking\.jp)?/"
            + re.escape(area) + r"/shop-detail/([a-f0-9-]+)/?"
        )
        self.shops = shops
        self.current = None
        self.ad = False
        self.images = defaultdict(set)

    def handle_starttag(self, tag, attrs):
        if tag not in ("a", "img", "div", "li", "article", "section"):
            return
        fields = dict(attrs)
        classes = (fields.get("class") or "").split()
        if "shop-ranking" in classes or "ranking-pr" in classes:
            self.ad = "ranking-pr" in classes
            self.current = None
        if tag == "a":
            match = self.link.fullmatch(_path(fields.get("href")))
            self.current = match.group(1) if match and not self.ad else None
        elif tag == "img" and self.current in self.shops:
            for field in ("data-src", "src"):
                path = _path(fields.get(field))
                if re.match(r"^(?:(?:https?:)?//[^/]+)?/uploads/[^/]", path):
                    self.images[self.current].add(_key(path[path.index("/uploads/"):]))
                    break

    def handle_endtag(self, tag):
        if tag == "a":
            self.current = None


def listing_rows(html, area_slug, slot_jst, fetched_at_jst, ranks, pickups, news):
    """news は既出投稿を除く前のリスト。空欄は表示を確認できなかったことを表す。"""
    positions = {}
    for rank, shop in sorted(ranks.items()):
        positions.setdefault(shop, rank)
    parser = _Thumbnails(area_slug, positions)
    parser.feed(html)
    parser.close()
    shows = defaultdict(list)
    for item in pickups:
        shop = item["shop_uuid"]
        person = item.get("therapist_id")
        shows[shop].append((item["position"], _key(f"{shop}:{person}") if person else "",
                            item.get("is_new", "")))
    posts = defaultdict(list)
    for place, item in enumerate(news, 1):
        posts[item["shop_uuid"]].append((place, item["news_id"], _key(item.get("title")),
                                         item.get("posted_at_jst", "")))

    rows = []
    for shop in sorted(set(parser.images) | set(shows) | set(posts)):
        row = dict.fromkeys(COLUMNS, "")
        row.update(slot_jst=slot_jst, fetched_at_jst=fetched_at_jst, area_slug=area_slug,
                   shop_uuid=shop, rank=positions.get(shop, ""),
                   thumbnail_keys="|".join(sorted(parser.images.get(shop, ()))))
        # 各列の n 番目どうしが同じ表示に対応。欠損も区切りを残す。
        for names, entries in ((COLUMNS[6:9], shows[shop]), (COLUMNS[9:], posts[shop])):
            for name, values in zip(names, zip(*entries)):
                row[name] = "|".join("" if v is None else str(v) for v in values)
        rows.append(row)
    return rows
