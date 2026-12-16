"""有料店の公開HTMLを地域ごとに分散取得。画像、動画本体、XHR、計測リンクにはアクセスしない。"""
import argparse
import csv
import datetime as dt
import gzip
import json
import os
import re
import time
import urllib.error
import urllib.request
import urllib.robotparser
from collections import Counter
from pathlib import Path

if __package__:
    from .detail_coverage import PAGES, paid_stores
    from .public_cards import VERSION, fingerprint, parse_cards
else:
    from detail_coverage import PAGES, paid_stores
    from public_cards import VERSION, fingerprint, parse_cards

ROOT = Path(__file__).resolve().parent.parent
JST = dt.timezone(dt.timedelta(hours=9))
BASE = "https://www.esthe-ranking.jp"
UA = "EstheRankingTracker/1.0"
KEYS = "slot_jst fetched_at_jst area_slug shop_uuid page".split()
RUN = KEYS + ("status http_status ranking_slot_jst parser item_count image_count age_or_time_count "
              "status_label_count item_set_key order_key image_set_key previous_jst added removed "
              "image_changed order_changed github_run_id").split()
ITEM = KEYS + "position item_key image_keys display_time display_age schedule_label".split()
FMT = "%Y-%m-%d %H:00"
ID = re.compile(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}")


class Direct(urllib.request.HTTPRedirectHandler):
    # 計測用URLや別サイトに転送されても追跡しない。
    def redirect_request(self, *args):
        return None


class PublicHTML:
    def __init__(self):
        self.client = urllib.request.build_opener(Direct)
        self.wait = 2.5
        self.last = 0.0
        self.halt = ""
        self.failures = 0
        self.policy = urllib.robotparser.RobotFileParser()
        status, raw = self.read(BASE + "/robots.txt")
        if status in (404, 410):
            self.policy.parse([])
        elif status == 200 and "<html" not in raw.lower():
            self.policy.parse(raw.splitlines())
            self.wait = max(self.wait, self.policy.crawl_delay(UA) or 0)
            limit = self.policy.request_rate(UA)
            if limit and limit.requests:
                self.wait = max(self.wait, limit.seconds / limit.requests)
        else:
            self.halt = "robots_unavailable"

    def read(self, url):
        time.sleep(max(0, self.last + self.wait - time.monotonic()))
        self.last = time.monotonic()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ja"})
            with self.client.open(req, timeout=12) as res:
                raw = res.read(4_000_001)
                if len(raw) > 4_000_000:
                    return res.status, ""
                return res.status, raw.decode("utf-8", "replace")
        except urllib.error.HTTPError as err:
            err.close()
            return err.code, ""
        except (OSError, ValueError):
            return 0, ""

    def page(self, url):
        if self.halt:
            return self.halt, "", ""
        if not self.policy.can_fetch(UA, url):
            return "robots_disallowed", "", ""
        status, raw = self.read(url)
        self.failures = self.failures + 1 if not status or status >= 500 else 0
        if status in (429, 403) or self.failures >= 3:
            self.halt = "paused"
        if status != 200:
            return (f"http_{status}" if status else "network_error"), status, ""
        return ("ok" if raw else "invalid_body"), status, raw


def page_url(area, shop, page):
    if not re.fullmatch(r"[a-z0-9_-]+", area) or not ID.fullmatch(shop) or page not in PAGES:
        raise ValueError("invalid public page key")
    path = f"{area}/shop-detail" if page == "shop" else page
    return f"{BASE}/{path}/{shop}/"


def summary(items, previous=None):
    keys = [r["item_key"] for r in items]
    images = set(k for r in items for k in r["image_keys"].split("|") if k)
    result = dict(item_count=len(keys), image_count=len(images) if images else "",
                  age_or_time_count=sum(bool(r["display_time"] or r["display_age"]) for r in items),
                  status_label_count=sum(bool(r["schedule_label"]) for r in items),
                  item_set_key=fingerprint("|".join(sorted(keys))), order_key=fingerprint("|".join(keys)),
                  image_set_key=fingerprint("|".join(sorted(images))))
    if previous:
        prev = [r["item_key"] for r in previous]
        old = set(k for r in previous for k in r["image_keys"].split("|") if k)
        result.update(previous_jst=previous[0]["fetched_at_jst"],
                      added=len(set(keys)-set(prev)), removed=len(set(prev)-set(keys)),
                      order_changed=int([k for k in keys if k in prev] != [k for k in prev if k in keys]),
                      image_changed=int(old != images) if old and images else "")
    return result


def bucket(data, kind, slot):
    return data / kind / slot.strftime("%Y/%Y-%m-%d/%H.csv")


def old_items(data, slot):
    # 同じ時間帯の過去3日で直近に解析できたページのみを比較。
    prev = {}
    for days in (3, 2, 1):
        path = bucket(data, "detail_items", slot - dt.timedelta(days=days)).with_suffix(".csv.gz")
        if not path.exists():
            continue
        by_page = {}
        with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                key = tuple(r[k] for k in KEYS[2:])
                by_page.setdefault(key, []).append(r)
        prev.update(by_page)
    return prev


def write_table(path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(tmp, "wt", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)


def collect(data, source, slot, sample=False, client_factory=PublicHTML):
    plan = json.loads((ROOT / "detail_hours.json").read_text())
    if len(plan) != 24 or len(set(sum(plan, []))) != len(sum(plan, [])):
        raise ValueError("check detail_hours.json")
    last, paid = paid_stores(source)
    areas = ["tokorozawa"] if sample else plan[slot.hour]
    dest = bucket(data, "detail_runs", slot)
    if dest.exists():
        print("Already sampled", dest)
        return 0
    deadline = time.monotonic() + 38*60
    old = old_items(data, slot)
    jobs = []
    for area in areas:
        shops = sorted(paid.get(area, set()))
        if sample:
            shops = [s for s in shops if s == "9d9c4efa-2c13-494c-829e-06a4c9027a91"]
        if not shops:
            print("::warning::No paid stores for", area)
        jobs.extend((area, s, page) for s in shops for page in PAGES)
    if not jobs:
        print("::error::No targets found")
        return 1
    client = client_factory()
    results, rows = [], []
    for area, shop, page in jobs:
        url = page_url(area, shop, page)
        if time.monotonic() >= deadline:
            status, code, html = "budget", "", ""
        else:
            status, code, html = client.page(url)
        fetched = dt.datetime.now(JST).isoformat(timespec="seconds")
        base = dict(zip(KEYS, (slot.strftime(FMT), fetched, area, shop, page)))
        result = dict(base, http_status=code, ranking_slot_jst=last[area], parser=VERSION,
                      github_run_id=os.getenv("GITHUB_RUN_ID", "local"))
        if status == "ok":
            try:
                items = parse_cards(page, html, shop)
                if not items:
                    status = "unparsed"
                else:
                    result.update(summary(items, old.get((area, shop, page))))
                    rows.extend(dict(base, **item) for item in items)
            except Exception as exc:
                status = "parse_error"
                print("::warning::", area, page, type(exc).__name__)
        result["status"] = status
        results.append(result)
        if sample:
            print(area, page, status, code, "items", result.get("item_count", "-"),
                  "images", result.get("image_count", "-"),
                  "time", result.get("age_or_time_count", "-"),
                  "labels", result.get("status_label_count", "-"))
    write_table(bucket(data, "detail_items", slot).with_suffix(".csv.gz"), ITEM, rows)
    write_table(dest, RUN, results)
    counts = Counter(r["status"] for r in results)
    print(slot.strftime(FMT), len(jobs), dict(counts))
    if counts["ok"] < len(jobs):
        print("::warning::Some public pages were not observed. See detail_runs.")
    return int(not counts["ok"] or (sample and counts["ok"] < len(jobs)))


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--sample", action="store_true")
    cli.add_argument("--preview", action="store_true", help="write one sample to runner temp")
    args = cli.parse_args()
    if args.preview and not args.sample:
        cli.error("--preview requires --sample")
    slot = dt.datetime.now(JST).replace(minute=0, second=0, microsecond=0)
    data = ROOT / ("data_test" if args.sample else "data")
    if args.preview:
        import tempfile
        data = Path(tempfile.mkdtemp(prefix="ranking-preview-"))
    raise SystemExit(collect(data, ROOT / "data", slot, args.sample))
