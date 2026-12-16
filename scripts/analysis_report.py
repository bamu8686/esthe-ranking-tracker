#!/usr/bin/env python3
"""既存の順位ファイルだけで施策前後を比較する。日時はすべて日本時間。"""
import argparse
import csv
import gzip
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from statistics import mean

H = timedelta(hours=1)
DAY = timedelta(days=1)
FMT = "%Y-%m-%d %H:%M"


@dataclass(frozen=True)
class Event:
    key: str
    store: tuple
    start: datetime
    end: datetime
    kind: str
    note: str

    def bounds(self, n):
        return self.start.replace(minute=0) - n * H, self.end.replace(minute=0) + n * H

    def pairs(self, n):
        # 直前と直後の24枠を1組とし、それぞれの組の中で同じ時刻を照合する。
        before = self.start.replace(minute=0) - H
        after = self.end.replace(minute=0) + H
        for i in range(n):
            t = after + i * H
            yield before - (i // 24) * DAY - (before.hour - t.hour) % 24 * H, t


def events(path):
    out = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            key = r["event_id"].strip()
            store = (r["area_slug"].strip(), r["shop_uuid"].strip())
            start = datetime.strptime(r["start_jst"].strip(), FMT)
            end = datetime.strptime(r["end_jst"].strip() or r["start_jst"].strip(), FMT)
            if not key or key in out or not all(store) or end < start:
                raise ValueError(f"施策IDの空欄・重複、店舗キー、日時を確認してください ({key})")
            out[key] = Event(key, store, start, end, r["kind"], r["note"])
    return list(out.values())


def read_rankings(data, entries):
    stores = {e.store: {} for e in entries}
    areas = {s[0] for s in stores}
    seen, latest, needed = set(), None, set()
    for e in entries:
        for a, b in e.pairs(72):
            needed.update((a.date(), b.date()))
    files = sorted((data / "rankings").glob("????/????-??-??.csv*"), reverse=True)
    for path in files:
        if path.suffixes not in ([".csv"], [".csv", ".gz"]):
            continue
        day = date.fromisoformat(path.name[:10])
        if latest and day < latest.date() - 6 * DAY and day not in needed:
            continue
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt", encoding="utf-8-sig", newline="") as f:
            rows = csv.reader(f)
            header = next(rows, [])
            if not header:
                continue
            ti, ai, ui, ri, pi = map(header.index,
                ("slot_jst", "area_slug", "shop_uuid", "rank", "has_thumbnail"))
            times = {}
            for row in rows:
                if not row:
                    continue
                label = row[ti]
                if label not in times:
                    times[label] = datetime.strptime(label, FMT)
                    if latest is None or times[label] > latest:
                        latest = times[label]
                if row[ai] not in areas:
                    continue
                slot = times[label]
                seen.add((row[ai], slot))
                series = stores.get((row[ai], row[ui]))
                if series is not None:
                    rank = int(row[ri]) if row[pi] == "1" else 0
                    series[slot] = rank if series.get(slot, rank) == rank else -1
    return stores, seen, latest


def describe(values):
    if not values:
        return "—"
    top = sum(v <= 2 for v in values)
    return f"{mean(values):.2f}位 ・ {top}/{len(values)} ({top/len(values):.0%})"


def clean(s):
    return escape(" ".join(s.split())).replace("|", "&#124;")


def report(data, entries):
    stores, seen, latest = read_rankings(data, entries)
    lines = ["# 有料店舗の施策前後の比較", ""]
    if not entries or not latest:
        return "\n".join(lines + ["施策未登録または順位データなし。", ""])
    lines += [f"最新の順位枠　{latest:{FMT}} JST", "",
              "平均順位と2位以内の回数・割合を表示。サムネイルありの店舗を有料とみなす。", "",
              "## 直近7日", ""]
    for store, ranks in stores.items():
        lines += [f"### {clean(' / '.join(store))}", "",
                  "| 日付 | 有料観測枠 / 経過枠 | 平均 ・ 2位以内 |", "|---|---:|---:|"]
        for i in range(6, -1, -1):
            day = latest.replace(hour=0) - i * DAY
            n = 24 if i else latest.hour + 1
            values = [ranks[day + h*H] for h in range(n) if ranks.get(day + h*H, 0) > 0]
            lines.append(f"| {day:%Y-%m-%d} | {len(values)}/{n} | {describe(values)} |")
        lines.append("")
    lines += ["## 施策別の比較", "",
              "推定範囲に触れる時間枠は両端を含め除外。前後24枠ずつを近い順に組み、同じ時刻で両側とも有料のペアを比較する。"
              "各窓の最終枠に達するまで結果を保留する。欠落を低順位に置換しない。", "",
              "0時・12時の変動は同じ窓内に直前枠もあるペアでの平均絶対順位差。得点リセットの証拠にはならない。"
              "順位は競合の影響も受ける。重複する施策の寄与や、アクセス数・配点・因果関係は分離できない。", ""]
    for e in entries:
        ranks = stores[e.store]
        lines += [f"### {clean(e.key)} ・ {clean(e.kind)}", "",
                  f"{clean(' / '.join(e.store))}　{e.start:{FMT}} ～ {e.end:{FMT}}",
                  "", clean(e.note), ""]
        for n in (24, 72):
            lo, hi = e.bounds(n)
            lines.append(f"**前後{n}枠**　{lo:{FMT}} ～ {hi:{FMT}}")
            pairs = list(e.pairs(n))
            valid = [(a,b) for a,b in pairs if ranks.get(a,0)>0 and ranks.get(b,0)>0]
            missing = [t for pair in pairs for t in pair if t <= latest and ranks.get(t,0)<=0]
            outside = sum(ranks.get(t) == 0 for t in missing)
            unseen = sum((e.store[0],t) not in seen for t in missing)
            lines += ["", f"- 有効 {len(valid)}/{n}組。経過分の除外枠は有料外 {outside}、"
                      f"エリア欠測 {unseen}、掲載未確認・競合行 {len(missing)-outside-unseen}。"]
            if hi > latest:
                lines.append("- 後半の観測待ち。")
            elif valid:
                lines.append(f"- 施策前 {describe([ranks[a] for a,b in valid])} → 施策後 {describe([ranks[b] for a,b in valid])}")
                for hour in (0, 12):
                    delta = [(abs(ranks[t]-ranks[t-H]), abs(ranks[u]-ranks[u-H]))
                             for t,u in valid if t.hour == hour and t > lo and u > hi-(n-1)*H
                             and ranks.get(t-H,0)>0 and ranks.get(u-H,0)>0]
                    if delta:
                        left, right = zip(*delta)
                        lines.append(f"- {hour}時の変動 {mean(left):.2f}位 → {mean(right):.2f}位（{len(delta)}組）")
                    else:
                        lines.append(f"- {hour}時の変動は比較可能なペアなし。")
            for other in entries:
                if other.store != e.store or other.key == e.key:
                    continue
                start, end = other.bounds(n)
                if start <= hi and end >= lo:
                    label = "期間内の別施策" if other.start < hi+H and other.end >= lo else "比較期間の重なり"
                    lines.append(f"- {label}　{clean(other.key)}")
            lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--events", type=Path, default=Path("interventions.csv"))
    parser.add_argument("--output", type=Path, default=Path("data/analysis/INTERVENTIONS.md"))
    args = parser.parse_args()
    text = report(args.data_dir, events(args.events))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text, encoding="utf-8")
