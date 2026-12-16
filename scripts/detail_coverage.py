#!/usr/bin/env python3
"""既存の順位・個別ページ取得記録から直近24枠の進捗を出力する（日本時間）。"""
import argparse
import csv
import gzip
import json
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path

PAGES = ("shop", "therapist", "video", "news")
ONE_DAY = timedelta(days=1)


def recent(paths, date_of):
    paths = sorted(paths, reverse=True)
    if paths:
        cutoff = date_of(paths[0]) - ONE_DAY
        yield from (p for p in paths if date_of(p) >= cutoff)


def paid_stores(data):
    last, paid = {}, {}
    files = (p for p in (data / "rankings").glob("????/????-??-??.csv*")
             if p.name.endswith((".csv", ".csv.gz")))
    for p in recent(files, lambda x: date.fromisoformat(x.name[:10])):
        opener = gzip.open if p.suffix == ".gz" else open
        with opener(p, "rt", newline="", encoding="utf-8-sig") as f:
            rows = csv.reader(f)
            head = next(rows, None)
            if not head:
                continue
            si, ai, ui, pi = map(head.index, ("slot_jst", "area_slug", "shop_uuid", "has_thumbnail"))
            for r in rows:
                if not r:
                    continue
                slot, area = r[si], r[ai]
                if slot > last.get(area, ""):
                    last[area], paid[area] = slot, set()
                if slot == last[area] and r[pi] == "1" and r[ui]:
                    paid[area].add(r[ui])
    return last, paid


def latest_results(data, last, paid):
    end = max(last.values(), default="")
    runs = []
    paths = (data / "detail_runs").glob("????/????-??-??/*.csv")
    for p in recent(paths, lambda x: date.fromisoformat(x.parent.name)):
        with p.open(encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                slot, a, shop, page = (r[k] for k in ("slot_jst", "area_slug", "shop_uuid", "page"))
                end = max(slot, end)
                if page in PAGES and shop in paid.get(a, ()):
                    runs.append((slot, r["fetched_at_jst"], a, shop, page, r["status"] or "unknown"))
    if not end:
        return None, {}, {}
    anchor = datetime.fromisoformat(end[:13] + ":00")
    cutoff = (anchor - timedelta(hours=23)).strftime("%Y-%m-%d %H:%M")
    by_area, total = defaultdict(dict), {}
    for slot, fetched, area, shop, page, status in runs:
        if slot < cutoff:
            continue
        # 窓内で一度でも取得できたら成功。未解決のときのみ最新の理由を数える。
        value = (status == "ok", slot, fetched, status)
        key = shop, page
        for target in (by_area[area], total):
            target[key] = max(target.get(key, ()), value)
    return anchor, by_area, total


def summary(stores, results):
    ok = Counter()
    reasons = Counter()
    complete = untouched = 0
    for shop in stores:
        successes = records = 0
        for page in PAGES:
            row = results.get((shop, page))
            if row:
                records += 1
                if row[0]:
                    successes += 1
                    ok[page] += 1
                else:
                    reasons[row[-1]] += 1
        complete += successes == len(PAGES)
        untouched += records == 0
    n = len(stores)
    rates = [f"{ok[p]} ({ok[p]/n:.1%})" if n else "—" for p in PAGES]
    why = "、".join(f"{escape(k)} ×{v}" for k, v in reasons.most_common(3)) or "—"
    missing = n * len(PAGES) - len(results)
    return [n, complete, untouched, *rates, sum(reasons.values()), missing, why]


def report(data):
    last, paid = paid_stores(data)
    anchor, areas, total = latest_results(data, last, paid)
    title = "# 有料店舗の個別ページ取得状況"
    if not anchor:
        return title + "\n\n順位・個別ページの取得記録がありません。\n"
    start = anchor - timedelta(hours=23)
    shops = set().union(*paid.values())
    names = {}
    config = data.parent / "areas.json"
    if config.exists():
        names = {a["slug"]: a.get("name", a["slug"]) for a in json.loads(config.read_text(encoding="utf-8"))}
    lines = [
        title, "", f"対象枠　{start:%Y-%m-%d %H:%M} ～ {anchor:%Y-%m-%d %H:%M} JST",
        "", "各エリアの最新順位枠でサムネイルがある店を対象に、各ページで1回以上 ok がある店の数と割合を示す。"
        "分母は未着手も含めた有料店数。全体は同一店舗UUIDをまとめ、エリア別は各エリアでの記録だけを使う。",
        "", "「未記録店」は4種とも記録なし。「未確認」は記録があるが成功のないページ数で、"
        "取得予算切れ等の未実行も含む。「未記録頁」は記録自体のないページ数。理由は未確認ページごとの最新状態の上位3件。",
        "", "| エリア | 順位枠 | 有料店 | 4種成功店 | 未記録店 | 店舗 | 在籍 | 動画 | ニュース | 未確認 | 未記録頁 | 主な理由 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"
    ]

    def add(name, time, values):
        cells = [name, time, *values]
        lines.append("| " + " | ".join(str(c).replace("|", "&#124;") for c in cells) + " |")

    add("**全体**", "各最新", summary(shops, total))
    for a in sorted(set(names) | set(paid)):
        if a not in last:
            add(names[a], "欠測", ["—"] * 10)
            continue
        slot = datetime.fromisoformat(last[a])
        mark = " ⚠" if slot < start else ""
        add(names.get(a, a), slot.strftime("%m/%d %H時") + mark, summary(paid[a], areas.get(a, {})))
    lines += ["", "順位枠が対象期間より古い場合は ⚠ を付ける。順位ファイルは最新日と前日を参照し、"
              "両日に順位のないエリアは分母に含めない。全体の4種成功は同時刻に揃ったことを意味しない。", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, default=Path("data/analysis/DETAIL_COVERAGE.md"))
    args = parser.parse_args()
    text = report(args.data_dir)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text, encoding="utf-8")
