#!/usr/bin/env python3
"""急上昇のきっかけ調査用の一時スナップショット（本番の毎時計測とは別）。

mode=lite : 11エリアのメンズエステ部門の一覧だけ（順位がいつ動いたかを細かく見る）
mode=full : lite に加えて、トップ・都道府県・エリア総合・本日出勤の各ページ、
            各エリア15〜30位（と常連の急上昇店）の店舗ページ、その公式サイトのトップ

生HTMLを gzip で probe/YYYY-MM-DD/HHMM_mode/ に保存し、manifest.csv に取得記録を残す。
"""
from __future__ import annotations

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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_rankings import BASE, JST, USER_AGENT, RankingParser  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SLEEP = float(os.environ.get("PROBE_SLEEP", "3"))
RANK_FROM, RANK_TO = 15, 30
PREFS = [8, 10, 11, 12, 13, 14, 22]  # 茨城 群馬 埼玉 千葉 東京 神奈川 静岡
WATCH = {  # 1週間で13時・19時に急上昇を繰り返した店（順位にかかわらず取る）
    "chiba": ["837d682f-1e1f-44a8-bba0-a10f80a6cd7d", "2e94c71b-186a-48f6-b0bb-78e83a96eaf6",
              "fe5d6f10-a758-4ca4-9f7d-fb36e7b6d87f"],
    "shinjuku": ["d261d219-ae44-4b2f-9107-23e901cdb0c5", "73399a73-43b4-4f09-b6b3-2c994cf56efc",
                 "322a579b-e7a2-4b09-b852-a28b8f482b32", "cc106c30-233a-46a4-8ba2-6606412ff9a8",
                 "8f542879-857c-474d-988f-cb75ed441062"],
    "yokohama": ["0de0bb80-d0f7-46f8-8e50-f11684c05b15"],
    "omiya": ["b6be9499-6801-4f0d-86df-905769b858e9", "eaa0363d-be29-429d-8631-6dc38e43efa2"],
    "gunma": ["54638dd7-c0e5-4948-a14a-f0dd4cc3f816"],
}


def get(url: str, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "ja"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
            return r.status, body, dict(r.headers), r.geturl()
    except urllib.error.HTTPError as e:
        return e.code, b"", dict(e.headers or {}), url
    except Exception as e:  # noqa: BLE001
        return 0, str(e).encode(), {}, url


class OfficialLink(HTMLParser):
    """店舗ページで ping が /cc/{UUID}/16/（一覧では 6）（公式サイトへのクリック）になっているリンク先を拾う。"""

    def __init__(self, uuid):
        super().__init__()
        self.uuid, self.urls = uuid, []

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        a = dict(attrs)
        if re.search(rf"/cc/{self.uuid}/1?6/?$", a.get("ping") or "") and (a.get("href") or "").startswith("http"):
            self.urls.append(a["href"])


def main():
    mode = (sys.argv[1] if len(sys.argv) > 1 else "lite").strip()
    now = dt.datetime.now(JST)
    out = ROOT / "probe" / f"{now:%Y-%m-%d}" / f"{now:%H%M}_{mode}"
    (out / "pages").mkdir(parents=True, exist_ok=True)
    areas = [a["slug"] for a in json.loads((ROOT / "areas.json").read_text(encoding="utf-8"))]
    rows = []

    def save(kind, area, key, url, timeout=30, sleep=True):
        t = dt.datetime.now(JST)
        st, body, hd, final = get(url, timeout)
        name = f"{kind}__{area}__{key}.html.gz"
        if body:
            (out / "pages" / name).write_bytes(gzip.compress(body))
        rows.append(dict(fetched_at_jst=t.isoformat(timespec="seconds"), kind=kind, area=area, key=key,
                         url=url, final_url=final, status=st, bytes=len(body),
                         sha1=hashlib.sha1(body).hexdigest()[:12],
                         last_modified=hd.get("Last-Modified", ""), etag=hd.get("ETag", ""),
                         file=name))
        if sleep:
            time.sleep(SLEEP)
        return st, body

    targets = {}
    for a in areas:
        st, body = save("ippan", a, "list", f"{BASE}/{a}/ippan/")
        if st == 200:
            p = RankingParser(a)
            p.feed(body.decode("utf-8", "replace"))
            p.close()
            ranks, _ = p.result()
            targets[a] = [ranks[n] for n in range(RANK_FROM, RANK_TO + 1) if n in ranks]
        for u in WATCH.get(a, []):
            if u not in targets.setdefault(a, []):
                targets[a].append(u)

    if mode == "full":
        # 前回の full で取った店も続けて取る（上位に上がって15〜30位から外れた店の「後」を取るため）
        prev = sorted(d for d in out.parent.glob("*_full") if d != out and (d / "manifest.csv").exists())
        if prev:
            for r in csv.DictReader((prev[-1] / "manifest.csv").open(encoding="utf-8")):
                if r["kind"] == "shop" and r["key"] not in targets.setdefault(r["area"], []):
                    targets[r["area"]].append(r["key"])
        save("top", "-", "top", f"{BASE}/")
        for n in PREFS:
            save("pref", "-", str(n), f"{BASE}/prefecture/{n}/")
        for a in areas:
            save("area", a, "total", f"{BASE}/{a}/")
            save("schedule", a, "list", f"{BASE}/schedule/{a}/ippan/")
        official = []
        for a in areas:
            for u in targets.get(a, []):
                st, body = save("shop", a, u, f"{BASE}/{a}/shop-detail/{u}/")
                if st == 200:
                    lp = OfficialLink(u)
                    lp.feed(body.decode("utf-8", "replace"))
                    if lp.urls:
                        official.append((a, u, lp.urls[0]))
        for a, u, url in official:  # 店ごとに別のサーバーなので待ち時間なし
            save("official", a, u, url, timeout=20, sleep=False)

    with (out / "manifest.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(out, len(rows), "pages", sum(r["status"] == 200 for r in rows), "ok")


if __name__ == "__main__":
    main()
