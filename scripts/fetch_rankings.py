#!/usr/bin/env python3
"""全国メンズエステランキング（esthe-ranking.jp）のメンズエステ部門の順位を取得して CSV に追記する。

1回の実行で areas.json の全エリアの /{slug}/ippan/ を1ページずつ取得する。
標準ライブラリだけで動く。

出力（日付は日本時間。前日以前の日別ファイルは .csv.gz に圧縮）:
  data/rankings/YYYY/YYYY-MM-DD.csv    順位の表。1行 = 1回の取得 × 1エリア × 1順位（軽い列だけ）
  data/shop_stats/YYYY/YYYY-MM-DD.csv  同じ店舗の付帯情報（出勤・在籍・クーポン・動画の数）
  data/news/YYYY/YYYY-MM-DD.csv        エリアの新着ニュース（初めて見た回だけ1行）
  data/pickup/YYYY/YYYY-MM-DD.csv      店長一押しセラピストの並び（毎回）
  data/area_stats/YYYY/YYYY-MM-DD.csv  エリア統計（全店舗数・登録セラピスト数・料金相場）。1日1回
  data/runs.csv                      1行 = 1回の取得 × 1エリア（取得できたかの記録）
  data/shops.csv                     店舗マスタ（UUID・店名・初出/最終確認時刻）
  data/raw/...                       解析に失敗したときだけ生HTMLを保存
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

if __package__:
    from .listing_signals import COLUMNS as SIGNAL_COLUMNS, listing_rows
else:
    from listing_signals import COLUMNS as SIGNAL_COLUMNS, listing_rows

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / os.environ.get("DATA_DIR", "data")
JST = dt.timezone(dt.timedelta(hours=9))
BASE = "https://www.esthe-ranking.jp"
TOP_N = int(os.environ.get("TOP_N", "20"))     # 1〜TOP_N 位がそろっていれば成功
SAVE_N = int(os.environ.get("SAVE_N", "999"))  # 保存は1〜SAVE_N 位（2026-12-12〜 既定は掲載全店。以前は30位まで）
SLEEP_SEC = float(os.environ.get("SLEEP_SEC", "2"))
USER_AGENT = os.environ.get(
    "USER_AGENT",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
)

RANK_COLUMNS = [
    "slot_jst", "fetched_at_jst", "delay_min", "area_slug",
    "rank", "shop_uuid", "shop_name", "has_thumbnail", "in_pr_slot",
]
STATS_COLUMNS = [
    "slot_jst", "area_slug", "rank", "shop_uuid",
    "today_staff", "therapist_count", "coupon_count", "video_count", "tab_total_shops",
    "pr_slot_after_rank", "business_type", "net_reserve", "tags", "tag_count",
    "before_opening", "new_icon", "min_price_text", "min_price_yen", "description_hash",
]
AREA_STATS_COLUMNS = ["date_jst", "slot_jst", "area_slug", "label", "value", "value_num"]
NEWS_COLUMNS = [
    "first_seen_slot_jst", "area_slug", "news_id", "posted_at_jst", "news_type",
    "shop_uuid", "shop_name", "title",
]
PICKUP_COLUMNS = [
    "slot_jst", "area_slug", "position", "shop_uuid", "therapist_id", "therapist_name", "is_new",
]
RUN_COLUMNS = [
    "slot_jst", "fetched_at_jst", "delay_min", "area_slug", "http_status",
    "ranks_parsed", "ok", "note", "github_run_id",
]
SHOP_COLUMNS = ["shop_uuid", "shop_name", "area_slug", "first_seen_jst", "last_seen_jst"]

RANK_RE = re.compile(r"^\s*(\d{1,3})\s*位\s*$")
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
STAFF_RE = re.compile(r"本日出勤\s*(\d+|-)\s*(?:名)?")
THERAPIST_RE = re.compile(r"セラピスト\s*(\d+|-)\s*(?:名)?")
TAB_RE = re.compile(r"メンズエステ店\s*(\d+)")
COUPON_RE = re.compile(r"クーポン\s*(\d+|-)\s*(?:枚)?")   # 「-」は0件
VIDEO_RE = re.compile(r"動画\s*(\d+|-)\s*(?:件)?")
NEWS_RE = re.compile(
    rf'<a href="/[^/"]+/shop-detail/({UUID})/news/#news(\d+)"[^>]*>\s*<div class="blog-thumb">\s*'
    r'<span class="badge[^"]*">([^<]*)</span>\s*<time datetime="([^"]+)"[^>]*>.*?</time>\s*'
    r'<p>(.*?)</p>\s*<div class="news-shopname2">(.*?)</div>', re.S)
PICKUP_CARD_RE = re.compile(rf'<a href="/therapist/({UUID})/#therapist-detail-(\d+)"[^>]*>(.*?)</a>', re.S)
TAG_RE = re.compile(r"<[^>]+>")
AREA_STAT_RE = re.compile(r'<dl class="ht-flex"><dt>(.*?)</dt><dd>(.*?)</dd></dl>', re.S)


def _num(v: str) -> int:
    return 0 if v == "-" else int(v)


class RankingParser(HTMLParser):
    """ページを上から順に読み、「N位」マーカー・「PR」ラベル・店舗リンクの並びから順位を組み立てる。

    - 1〜3位は <img alt="1位">、4位以降は「4位」というテキスト（サイトの現状の構造）。
    - 「PR」ラベルの後に出る店舗は PR 枠として扱い、順位には数えない。
    - マーカーの後に最初に出る /{area}/shop-detail/{UUID}/ のリンクを、その順位の店舗とする。
    - <a href=shop-detail/UUID> の中に /uploads/ の画像があればサムネイル有り（有料プランの目印）。
    - PR 枠の店舗は同じページに PR 広告カードと本来の順位カードの2枚が出る。出勤・在籍などの数は
      本来の順位カードから取り、そちらに無いときだけ PR カードの値を使う。
    """

    def __init__(self, area_slug: str):
        super().__init__(convert_charrefs=True)
        self.shop_re = re.compile(rf"/{re.escape(area_slug)}/shop-detail/({UUID})/?$")
        self.events: list[tuple] = []  # ("rank", n) / ("pr",) / ("shop", uuid)
        self.thumbs: set[str] = set()
        self.names: dict[str, str] = {}
        self.staff: dict[str, int] = {}
        self.therapists: dict[str, int] = {}
        self.coupons: dict[str, int] = {}
        self.videos: dict[str, int] = {}
        self._pr_counts: dict[str, dict[str, int]] = {}  # PRカードから拾った数（予備）
        self._pr_pending = False   # 「PR」ラベルを見て、まだ店舗リンクが来ていない
        self._block_is_pr = False  # いまの店舗ブロックが PR カード
        self.tab_total: int | None = None
        self._a_uuid: str | None = None
        self._a_text: list[str] = []
        self._last_uuid: str | None = None
        self._in_script = False
        self._block: list[str] = []   # 直前の店舗リンク以降のテキスト
        self._all: list[str] = []     # ページ全体のテキスト

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style"):
            self._in_script = True
        elif tag == "a":
            m = self.shop_re.search((a.get("href") or "").split("?")[0].split("#")[0])
            self._a_uuid = m.group(1) if m else None
            self._a_text = []
            if self._a_uuid:
                self.events.append(("shop", self._a_uuid))
                if self._a_uuid != self._last_uuid:
                    self._flush()
                    self._block_is_pr = self._pr_pending
                    self._pr_pending = False
                self._last_uuid = self._a_uuid
        elif tag == "img":
            alt = (a.get("alt") or "").strip()
            m = RANK_RE.match(alt)
            if m:
                self.events.append(("rank", int(m.group(1))))
                self._new_card(pr=False)
            src = a.get("src") or a.get("data-src") or ""
            if self._a_uuid and "/uploads/" in src:
                self.thumbs.add(self._a_uuid)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._in_script = False
        elif tag == "a":
            if self._a_uuid:
                text = " ".join("".join(self._a_text).split())
                if text and self._a_uuid not in self.names:
                    self.names[self._a_uuid] = text
            self._a_uuid = None

    def handle_data(self, data):
        if self._in_script:
            return
        if self._a_uuid:
            self._a_text.append(data)
        s = data.strip()
        if not s:
            return
        m = RANK_RE.match(s)
        if m:
            self.events.append(("rank", int(m.group(1))))
            self._new_card(pr=False)
            return
        if s == "PR":
            self.events.append(("pr",))
            self._new_card(pr=True)
            return
        self._all.append(s)
        if self._last_uuid:
            self._block.append(s)

    def _new_card(self, pr: bool):
        """順位マーカーか「PR」ラベル = 次のカードの始まり。同じ店のカードが続いても別ブロックにする。"""
        self._flush()
        self._last_uuid = None
        self._pr_pending = pr

    def _flush(self):
        """店舗ブロックのテキスト（数字が別要素に分かれていても結合して）から人数を拾う。"""
        u = self._last_uuid
        if u and self._block:
            text = "".join(self._block)
            for key, rx in (("staff", STAFF_RE), ("therapists", THERAPIST_RE),
                            ("coupons", COUPON_RE), ("videos", VIDEO_RE)):
                m = rx.search(text)
                if not m:
                    continue
                dest = self._pr_counts.setdefault(key, {}) if self._block_is_pr else getattr(self, key)
                dest.setdefault(u, _num(m.group(1)))
        self._block = []
        self._block_is_pr = False

    def close(self):
        super().close()
        self._flush()
        for key, vals in self._pr_counts.items():  # 本来のカードに無かった店だけ PR カードの値で補う
            dest = getattr(self, key)
            for u, v in vals.items():
                dest.setdefault(u, v)
        m = TAB_RE.search("".join(self._all))
        if m:
            self.tab_total = int(m.group(1))

    def result(self):
        ranks: dict[int, str] = {}
        pr: dict[str, int] = {}  # PR枠の店舗 → 何位の下に出たか
        pending = None  # ("rank", n) or ("pr", 直前の順位)
        last_rank = 0
        for ev in self.events:
            if ev[0] == "rank":
                pending = ev
                last_rank = ev[1]
            elif ev[0] == "pr":
                pending = ("pr", last_rank)
            elif ev[0] == "shop" and pending:
                if pending[0] == "rank":
                    n = pending[1]
                    if n not in ranks:  # 最初に出たものを採用
                        ranks[n] = ev[1]
                else:
                    pr.setdefault(ev[1], pending[1])
                pending = None
        return ranks, pr


def _text(html: str) -> str:
    import html as _h
    return " ".join(_h.unescape(TAG_RE.sub(" ", html)).split())


def parse_news(html: str) -> list[dict]:
    """「新着ニュース」欄（id="subnews"）の投稿。"""
    i = html.find('id="subnews"')
    if i < 0:
        return []
    out = []
    for m in NEWS_RE.finditer(html, i, i + 200000):
        out.append({"shop_uuid": m.group(1), "news_id": m.group(2), "news_type": _text(m.group(3)),
                    "posted_at_jst": m.group(4), "title": _text(m.group(5))[:120],
                    "shop_name": _text(m.group(6))})
    return out


def parse_pickup(html: str) -> list[dict]:
    """「おすすめセラピスト」（店長一押し、pickupgirl-list）の並び。"""
    i = html.find("pickupgirl-list")
    if i < 0:
        return []
    j = html.find('id="subnews"', i)  # 次の欄（新着ニュース）の手前まで
    seg = html[i: j if j > 0 else i + 300000]
    out = []
    for pos, m in enumerate(PICKUP_CARD_RE.finditer(seg), 1):
        card = m.group(3)
        nm = re.search(r'class="pickup-nickname"><b>(.*?)</b>', card, re.S)
        out.append({"position": pos, "shop_uuid": m.group(1), "therapist_id": m.group(2),
                    "therapist_name": _text(nm.group(1)) if nm else "",
                    "is_new": int('alt="NEW"' in card)})
    return out


def card_features(html: str, area: str, uuid: str) -> dict:
    """一覧の店舗カード（shop-ranking の div 1つ分）から残りの項目を取る。

    PR 枠の店は「ranking-pr」の広告カードと本来の順位カードの2枚があり、広告カードは料金・タグ・
    紹介文が入れ替わるので、本来の順位カードを使う（無ければ広告カード）。
    """
    head = f'<h3><a href="/{area}/shop-detail/{uuid}/"'
    cards = []
    h3 = html.find(head)
    while h3 >= 0:
        start = html.rfind('class="', 0, html.rfind("shop-ranking", 0, h3))
        end = html.find("shop-ranking", h3)
        end = html.rfind('class="', h3, end) if end > 0 else -1
        cards.append(html[start if start >= 0 else h3: end if end > h3 else h3 + 12000])
        h3 = html.find(head, h3 + 1)
    if not cards:
        return {}
    card = next((c for c in cards if "ranking-pr" not in c[:80]), cards[0])
    f = {}
    m = re.search(r'<span class="badge badge-blue[^"]*">([^<]*)</span>', card)
    f["business_type"] = _text(m.group(1)) if m else ""
    f["net_reserve"] = int(f"/shop-detail/{uuid}/reserve/" in card)
    c1 = card.find("ranking_c1badge")
    c1_end = card.find("</div>", c1)
    tags = [_text(t) for t in re.findall(r'<a class="badge[^"]*"[^>]*>(.*?)</a>', card[c1:c1_end])] if c1 >= 0 else []
    f["tags"] = "|".join(tags)
    f["tag_count"] = len(tags)
    f["before_opening"] = int("オープン前" in card)
    f["new_icon"] = int('alt="NEW"' in card)
    m = re.search(r'class="thera-price-box">(.*?)</li>', card, re.S)
    price = _text(m.group(1)).replace("⁄", " ") if m else ""
    f["min_price_text"] = price
    m = re.search(r"([\d,]+)\s*円", price)
    f["min_price_yen"] = int(m.group(1).replace(",", "")) if m else ""
    m = re.search(r'class="[^"]*rd-description[^"]*">(.*?)</p>', card, re.S)
    f["description_hash"] = hashlib.md5(_text(m.group(1)).encode()).hexdigest()[:10] if m else ""
    return f


def parse_area_stats(html: str) -> list[dict]:
    i = html.find('class="area-stats"')
    if i < 0:
        return []
    out = []
    for m in AREA_STAT_RE.finditer(html, i, i + 30000):
        label = _text(m.group(1)).rstrip(":： ")
        value = _text(m.group(2))
        num = re.search(r"[\d,]+", value)
        out.append({"label": label, "value": value, "value_num": num.group(0).replace(",", "") if num else ""})
    for m in re.finditer(r"<tr><th>(\d+分)</th><td>(.*?)</td>", html[i:i + 30000]):
        out.append({"label": f"コース料金相場 {m.group(1)}", "value": _text(m.group(2)), "value_num": ""})
    return out


def read_rows_any(path: Path) -> list[dict]:
    """.csv と .csv.gz のどちらでも読む。"""
    for p in (path, path.with_suffix(".csv.gz")):
        if p.exists():
            raw = gzip.decompress(p.read_bytes()) if p.suffix == ".gz" else p.read_bytes()
            return list(csv.DictReader(raw.decode("utf-8").splitlines()))
    return []


def fetch(url: str) -> tuple[int, str]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "ja"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, ""


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def append_csv(path: Path, columns: list[str], rows: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        with path.open(newline="", encoding="utf-8") as f:
            header = next(csv.reader(f), [])
        if header != columns:  # 列を増やしたときは既存の行を新しい列で書き直す（足りない列は空）
            old = read_csv(path)
            with path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
                w.writeheader()
                w.writerows(old)
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        if new:
            w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-if-done", action="store_true",
                    help="この時間枠の取得がすでに全エリア成功していれば何もしない（予備の実行用）")
    ap.add_argument("--areas", default=str(ROOT / "areas.json"))
    ap.add_argument("--html", help="ネットに出ずにローカルのHTMLを1件解析する（テスト用）")
    ap.add_argument("--area", help="--html と一緒に使うエリアslug")
    args = ap.parse_args()

    if args.html:
        p = RankingParser(args.area)
        p.feed(Path(args.html).read_text(encoding="utf-8"))
        p.close()
        ranks, pr = p.result()
        for n in sorted(ranks):
            u = ranks[n]
            print(n, u, p.names.get(u, ""), "thumb" if u in p.thumbs else "-",
                  "PR" if u in pr else "", p.staff.get(u, ""), p.therapists.get(u, ""))
        print("tab_total", p.tab_total)
        html_s = Path(args.html).read_text(encoding="utf-8")
        print("coupons", list(p.coupons.items())[:3], "videos", list(p.videos.items())[:3])
        nw = parse_news(html_s); pk = parse_pickup(html_s)
        print("news", len(nw), nw[:2]); print("pickup", len(pk), pk[:2])
        print("pr", pr)
        for n in (1, 2, 20):
            print(n, card_features(html_s, args.area, ranks[n]))
        print("area_stats", parse_area_stats(html_s))
        return 0

    areas = json.loads(Path(args.areas).read_text(encoding="utf-8"))
    now = dt.datetime.now(JST)
    slot = now.replace(minute=0, second=0, microsecond=0)
    slot_s = slot.strftime("%Y-%m-%d %H:00")
    runs_path = DATA / "runs.csv"

    done = {r["area_slug"] for r in read_csv(runs_path) if r["slot_jst"] == slot_s and r["ok"] == "1"}
    if args.skip_if_done and all(a["slug"] in done for a in areas):
        print(f"{slot_s} は取得済みのためスキップ")
        return 0

    shops = {r["shop_uuid"]: r for r in read_csv(DATA / "shops.csv")}
    run_id = os.environ.get("GITHUB_RUN_ID", "local")
    rank_rows, stat_rows, news_rows, pickup_rows, run_rows, failures = [], [], [], [], [], 0
    area_rows, signals = [], []
    day = f"{slot:%Y-%m-%d}"
    prev_day = f"{slot - dt.timedelta(days=1):%Y-%m-%d}"
    stats_done = {r["area_slug"] for r in read_rows_any(DATA / "area_stats" / day[:4] / f"{day}.csv")}
    seen_news = {(r["area_slug"], r["news_id"]) for d in (day, prev_day)
                 for r in read_rows_any(DATA / "news" / d[:4] / f"{d}.csv")}

    for i, area in enumerate(areas):
        if area["slug"] in done:
            continue
        if i:
            time.sleep(SLEEP_SEC)
        url = f"{BASE}/{area['slug']}/ippan/"
        fetched = dt.datetime.now(JST)
        fetched_s = fetched.isoformat(timespec="seconds")
        delay = round((fetched - slot).total_seconds() / 60, 1)
        note = ""
        try:
            status, html = fetch(url)
        except Exception as e:  # ネットワークエラー
            status, html, note = 0, "", f"{type(e).__name__}: {e}"[:200]

        ranks, pr, parser = {}, set(), None
        if status == 200 and html:
            parser = RankingParser(area["slug"])
            parser.feed(html)
            parser.close()
            ranks, pr = parser.result()

        # 掲載店が TOP_N 店に満たない小さいエリアは「掲載店数ぶん」そろえば成功
        need = TOP_N
        if parser is not None and parser.tab_total is not None:
            # 順位の付かない「オープン前」店は掲載店数に含まれるが順位には出ないので除く
            ranked = set(ranks.values())
            listed = {e[1] for e in parser.events if e[0] == "shop"}
            pre_open = sum(1 for u in listed - ranked
                           if card_features(html, area["slug"], u).get("before_opening"))
            need = max(1, min(TOP_N, parser.tab_total - pre_open))
        got = [n for n in range(1, need + 1) if n in ranks]
        uuids = [ranks[n] for n in got]
        ok = status == 200 and parser is not None and len(got) == need and len(set(uuids)) == len(uuids)
        if status == 200 and (not ok or os.environ.get("SAVE_RAW") == "1"):
            if not ok:
                note = note or f"parsed {len(got)}/{need} ranks, unique={len(set(uuids))}"
            raw = DATA / "raw" / fetched.strftime("%Y-%m-%d") / f"{fetched:%H%M}_{area['slug']}.html.gz"
            raw.parent.mkdir(parents=True, exist_ok=True)
            raw.write_bytes(gzip.compress(html.encode("utf-8")))
        if not ok:
            failures += 1

        for n in [n for n in sorted(ranks) if n <= SAVE_N]:  # 1〜SAVE_N 位を保存
            u = ranks[n]
            name = parser.names.get(u, "")
            rank_rows.append({
                "slot_jst": slot_s, "fetched_at_jst": fetched_s, "delay_min": delay,
                "area_slug": area["slug"], "rank": n, "shop_uuid": u, "shop_name": name,
                "has_thumbnail": int(u in parser.thumbs), "in_pr_slot": int(u in pr),
            })
            cf = card_features(html, area["slug"], u)
            stat_rows.append({
                "slot_jst": slot_s, "area_slug": area["slug"], "rank": n, "shop_uuid": u,
                "today_staff": parser.staff.get(u, ""), "therapist_count": parser.therapists.get(u, ""),
                "coupon_count": parser.coupons.get(u, ""), "video_count": parser.videos.get(u, ""),
                "tab_total_shops": parser.tab_total if parser.tab_total is not None else "",
                "pr_slot_after_rank": pr.get(u, ""),
                **{k: cf.get(k, "") for k in STATS_COLUMNS[10:]},
            })
            s = shops.get(u)
            if s:
                s["last_seen_jst"] = fetched_s
                if name:
                    s["shop_name"] = name
            else:
                shops[u] = {"shop_uuid": u, "shop_name": name, "area_slug": area["slug"],
                            "first_seen_jst": fetched_s, "last_seen_jst": fetched_s}

        if got:
            news, pickups = parse_news(html), parse_pickup(html)
            if ok:
                try:
                    signals.extend(listing_rows(html, area["slug"], slot_s, fetched_s,
                                                ranks, pickups, news))
                except Exception as exc:
                    print(f"::warning::listing signals {area['slug']} {type(exc).__name__}")
            for nw in news:
                key = (area["slug"], nw["news_id"])
                if key not in seen_news:
                    seen_news.add(key)
                    news_rows.append({"first_seen_slot_jst": slot_s, "area_slug": area["slug"], **nw})
            for pk in pickups:
                pickup_rows.append({"slot_jst": slot_s, "area_slug": area["slug"], **pk})
            if area["slug"] not in stats_done:
                for st in parse_area_stats(html):
                    area_rows.append({"date_jst": day, "slot_jst": slot_s, "area_slug": area["slug"], **st})

        run_rows.append({
            "slot_jst": slot_s, "fetched_at_jst": fetched_s, "delay_min": delay,
            "area_slug": area["slug"], "http_status": status, "ranks_parsed": len([n for n in ranks if n <= SAVE_N]),
            "ok": int(ok), "note": note, "github_run_id": run_id,
        })
        print(f"{area['slug']:15s} status={status} ranks={len(got)} ok={ok} {note}")

    for kind, cols, rows in (("rankings", RANK_COLUMNS, rank_rows), ("shop_stats", STATS_COLUMNS, stat_rows),
                             ("news", NEWS_COLUMNS, news_rows), ("pickup", PICKUP_COLUMNS, pickup_rows),
                             ("area_stats", AREA_STATS_COLUMNS, area_rows),
                             ("listing_signals", SIGNAL_COLUMNS, signals)):
        append_csv(DATA / kind / day[:4] / f"{day}.csv", cols, rows)
    # 前日までの日別ファイルは gzip で圧縮する（pandas はそのまま読める）
    for f in [f for k in ("rankings", "shop_stats", "news", "pickup", "area_stats", "listing_signals") for f in (DATA / k).glob("*/*.csv")]:
        if f.stem < f"{slot:%Y-%m-%d}":
            f.with_suffix(".csv.gz").write_bytes(gzip.compress(f.read_bytes()))
            f.unlink()
    append_csv(runs_path, RUN_COLUMNS, run_rows)
    with (DATA / "shops.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=SHOP_COLUMNS)
        w.writeheader()
        w.writerows(sorted(shops.values(), key=lambda r: (r["area_slug"], r["first_seen_jst"])))

    # 記録は失敗があっても書き出す。終了コード 2 = まだ取れていないエリアがある（ワークフローが取り直す）
    print(f"failures={failures}")
    return 2 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
