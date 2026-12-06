#!/usr/bin/env python3
"""data/runs.csv から「毎時ちゃんと取れているか」を COVERAGE.md にまとめる。"""
from __future__ import annotations

import csv
import datetime as dt
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JST = dt.timezone(dt.timedelta(hours=9))
HOURS_SHOWN = 48


def main():
    areas = [a["slug"] for a in json.loads((ROOT / "areas.json").read_text(encoding="utf-8"))]
    runs_path = ROOT / "data" / "runs.csv"
    runs = list(csv.DictReader(runs_path.open(encoding="utf-8"))) if runs_path.exists() else []

    best: dict[tuple[str, str], dict] = {}
    for r in runs:
        key = (r["slot_jst"], r["area_slug"])
        if key not in best or (r["ok"] == "1" and best[key]["ok"] != "1"):
            best[key] = r

    now = dt.datetime.now(JST).replace(minute=0, second=0, microsecond=0)
    fmt = "%Y-%m-%d %H:00"
    # エリアごとに計測を始めた時間枠（あとから追加したエリアは追加前を欠けとして数えない）
    start: dict[str, dt.datetime] = {}
    for r in runs:
        t0 = dt.datetime.strptime(r["slot_jst"], fmt).replace(tzinfo=JST)
        if r["area_slug"] not in start or t0 < start[r["area_slug"]]:
            start[r["area_slug"]] = t0
    first = min(start.values(), default=now)

    total = missing = partial = 0
    delays = []
    t = first
    while t <= now:
        for a in areas:
            if t < start.get(a, now):
                continue
            total += 1
            r = best.get((t.strftime(fmt), a))
            if not r:
                missing += 1
            elif r["ok"] != "1":
                partial += 1
            else:
                delays.append(float(r["delay_min"]))
        t += dt.timedelta(hours=1)

    lines = [
        "# 取得状況",
        "",
        f"更新: {dt.datetime.now(JST):%Y-%m-%d %H:%M} JST",
        "",
        f"- 計測開始: {first:%Y-%m-%d %H:00}（エリア数 {len(areas)}、あとから追加したエリアは追加した時間枠から数える）",
        f"- 時間枠 × エリア: {total} 件中、成功 {len(delays)} / 一部失敗 {partial} / 未取得 {missing}",
    ]
    if delays:
        delays.sort()
        lines.append(f"- 取得時刻の遅れ（毎時0分から）: 中央値 {delays[len(delays)//2]:.0f} 分、最大 {delays[-1]:.0f} 分")
    lines += ["", f"## 直近{HOURS_SHOWN}時間", "",
              "| 時刻 | 成功 | 対象 | 一部失敗のエリア | 未取得のエリア |", "|---|---|---|---|---|"]
    for h in range(HOURS_SHOWN):
        t = now - dt.timedelta(hours=h)
        if t < first:
            break
        targets = [a for a in areas if t >= start.get(a, now)]
        ok_n, part, miss = 0, [], []
        for a in targets:
            r = best.get((t.strftime(fmt), a))
            if not r:
                miss.append(a)
            elif r["ok"] == "1":
                ok_n += 1
            else:
                part.append(a)
        lines.append(f"| {t:%m/%d %H時} | {ok_n} | {len(targets)} | {' '.join(part)} | {' '.join(miss)} |")
    (ROOT / "COVERAGE.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
