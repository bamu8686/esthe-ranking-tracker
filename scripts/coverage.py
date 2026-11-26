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
    first = min((dt.datetime.strptime(r["slot_jst"], fmt).replace(tzinfo=JST) for r in runs), default=now)

    total = missing = partial = 0
    delays = []
    t = first
    while t <= now:
        for a in areas:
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
        f"- 計測開始: {first:%Y-%m-%d %H:00}",
        f"- 時間枠 × エリア: {total} 件中、成功 {len(delays)} / 一部失敗 {partial} / 未取得 {missing}",
    ]
    if delays:
        delays.sort()
        lines.append(f"- 取得時刻の遅れ（毎時0分から）: 中央値 {delays[len(delays)//2]:.0f} 分、最大 {delays[-1]:.0f} 分")
    lines += ["", f"## 直近{HOURS_SHOWN}時間（○ 成功 / △ 一部失敗 / × 未取得）", ""]
    lines.append("| 時刻 | " + " | ".join(areas) + " |")
    lines.append("|---|" + "---|" * len(areas))
    for h in range(HOURS_SHOWN):
        t = now - dt.timedelta(hours=h)
        if t < first:
            break
        cells = []
        for a in areas:
            r = best.get((t.strftime(fmt), a))
            cells.append("×" if not r else ("○" if r["ok"] == "1" else "△"))
        lines.append(f"| {t:%m/%d %H時} | " + " | ".join(cells) + " |")
    (ROOT / "COVERAGE.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
