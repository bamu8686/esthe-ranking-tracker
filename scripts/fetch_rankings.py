#!/usr/bin/env python3
"""全国メンズエステランキング（esthe-ranking.jp）のメンズエステ部門の順位を取得して CSV に追記する。

1回の実行で areas.json の全エリアの /{slug}/ippan/ を1ページずつ取得する。
標準ライブラリだけで動く。

出力:
  data/rankings/YYYY/YYYY-MM-DD.csv  1行 = 1回の取得 × 1エリア × 1順位（日付は日本時間、前日以前は .csv.gz）
  data/runs.csv                      1行 = 1回の取得 × 1エリア（取得できたかの記録）
  data/shops.csv                     店舗マスタ（UUID・店名・初出/最終確認時刻）
  data/raw/...                       解析に失敗したときだけ生HTMLを保存
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import gzip
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / os.environ.get("DATA_DIR", "data")
JST = dt.timezone(dt.timedelta(hours=9))
BASE = "https://www.esthe-ranking.jp"
TOP_N = int(os.environ.get("TOP_N", "20"))     # 1〜TOP_N 位がそろっていれば成功
SAVE_N = int(os.environ.get("SAVE_N", "30"))   # 保存は1〜SAVE_N 位
SLEEP_SEC = float(os.environ.get("SLEEP_SEC", "4"))
USER_AGENT = os.environ.get(
    "USER_AGENT",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
)

RANK_COLUMNS = [
    "slot_jst", "fetched_at_jst", "delay_min", "area_slug", "area_name", "prefecture",
    "rank", "shop_uuid", "shop_name", "has_thumbnail", "in_pr_slot",
    "today_staff", "therapist_count", "tab_total_shops",
]
RUN_COLUMNS = [
    "slot_jst", "fetched_at_jst", "delay_min", "area_slug", "http_status",
    "ranks_parsed", "ok", "note", "github_run_id",
]
SHOP_COLUMNS = ["shop_uuid", "shop_name", "area_slug", "first_seen_jst", "last_seen_jst"]

RANK_RE = re.compile(r"^\s*(\d{1,3})\s*位\s*$")
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
STAFF_RE = re.compile(r"本日出勤\s*(\d+)\s*名")
THERAPIST_RE = re.compile(r"セラピスト\s*(\d+)\s*名")
TAB_RE = re.compile(r"メンズエステ店\s*(\d+)")


class RankingParser(HTMLParser):
    """ページを上から順に読み、「N位」マーカー・「PR」ラベル・店舗リンクの並びから順位を組み立てる。

    - 1〜3位は <img alt="1位">、4位以降は「4位」というテキスト（サイトの現状の構造）。
    - 「PR」ラベルの後に出る店舗は PR 枠として扱い、順位には数えない。
    - マーカーの後に最初に出る /{area}/shop-detail/{UUID}/ のリンクを、その順位の店舗とする。
    - <a href=shop-detail/UUID> の中に /uploads/ の画像があればサムネイル有り（有料プランの目印）。
    """

    def __init__(self, area_slug: str):
        super().__init__(convert_charrefs=True)
        self.shop_re = re.compile(rf"/{re.escape(area_slug)}/shop-detail/({UUID})/?$")
        self.events: list[tuple] = []  # ("rank", n) / ("pr",) / ("shop", uuid)
        self.thumbs: set[str] = set()
        self.names: dict[str, str] = {}
        self.staff: dict[str, int] = {}
        self.therapists: dict[str, int] = {}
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
                self._last_uuid = self._a_uuid
        elif tag == "img":
            alt = (a.get("alt") or "").strip()
            m = RANK_RE.match(alt)
            if m:
                self.events.append(("rank", int(m.group(1))))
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
            return
        if s == "PR":
            self.events.append(("pr",))
            return
        self._all.append(s)
        if self._last_uuid:
            self._block.append(s)

    def _flush(self):
        """店舗ブロックのテキスト（数字が別要素に分かれていても結合して）から人数を拾う。"""
        u = self._last_uuid
        if u and self._block:
            text = "".join(self._block)
            m = STAFF_RE.search(text)
            if m and u not in self.staff:
                self.staff[u] = int(m.group(1))
            m = THERAPIST_RE.search(text)
            if m and u not in self.therapists:
                self.therapists[u] = int(m.group(1))
        self._block = []

    def close(self):
        super().close()
        self._flush()
        m = TAB_RE.search("".join(self._all))
        if m:
            self.tab_total = int(m.group(1))

    def result(self):
        ranks: dict[int, str] = {}
        pr: set[str] = set()
        pending = None  # ("rank", n) or ("pr",)
        for ev in self.events:
            if ev[0] in ("rank", "pr"):
                pending = ev
            elif ev[0] == "shop" and pending:
                if pending[0] == "rank":
                    n = pending[1]
                    if n not in ranks:  # 最初に出たものを採用
                        ranks[n] = ev[1]
                else:
                    pr.add(ev[1])
                pending = None
        return ranks, pr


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
    rank_rows, run_rows, failures = [], [], 0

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

        got = [n for n in range(1, TOP_N + 1) if n in ranks]
        uuids = [ranks[n] for n in got]
        ok = len(got) == TOP_N and len(set(uuids)) == len(uuids)
        if status == 200 and (not ok or os.environ.get("SAVE_RAW") == "1"):
            if not ok:
                note = note or f"parsed {len(got)}/{TOP_N} ranks, unique={len(set(uuids))}"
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
                "area_slug": area["slug"], "area_name": area["name"], "prefecture": area["prefecture"],
                "rank": n, "shop_uuid": u, "shop_name": name,
                "has_thumbnail": int(u in parser.thumbs), "in_pr_slot": int(u in pr),
                "today_staff": parser.staff.get(u, ""), "therapist_count": parser.therapists.get(u, ""),
                "tab_total_shops": parser.tab_total if parser.tab_total is not None else "",
            })
            s = shops.get(u)
            if s:
                s["last_seen_jst"] = fetched_s
                if name:
                    s["shop_name"] = name
            else:
                shops[u] = {"shop_uuid": u, "shop_name": name, "area_slug": area["slug"],
                            "first_seen_jst": fetched_s, "last_seen_jst": fetched_s}

        run_rows.append({
            "slot_jst": slot_s, "fetched_at_jst": fetched_s, "delay_min": delay,
            "area_slug": area["slug"], "http_status": status, "ranks_parsed": len([n for n in ranks if n <= SAVE_N]),
            "ok": int(ok), "note": note, "github_run_id": run_id,
        })
        print(f"{area['slug']:15s} status={status} ranks={len(got)} ok={ok} {note}")

    append_csv(DATA / "rankings" / slot.strftime("%Y") / f"{slot:%Y-%m-%d}.csv", RANK_COLUMNS, rank_rows)
    # 前日までの日別ファイルは gzip で圧縮する（pandas はそのまま読める）
    for f in (DATA / "rankings").glob("*/*.csv"):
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
