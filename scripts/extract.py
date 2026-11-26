#!/usr/bin/env python3
"""たまったデータから必要な列・エリア・期間だけを1つのCSVに取り出す。

例:
  python scripts/extract.py --cols slot_jst,area_slug,rank,shop_name
  python scripts/extract.py --kind rankings --area shinjuku,kawasaki --from 2026-11-27 --to 2026-12-10 --max-rank 20 -o shinjuku.csv
  python scripts/extract.py --kind shop_stats --cols slot_jst,shop_uuid,coupon_count,video_count
--kind: rankings（既定）/ shop_stats / news / pickup
"""
import argparse
import csv
import gzip
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", default="rankings")
    ap.add_argument("--cols", help="取り出す列（カンマ区切り）。省略で全列")
    ap.add_argument("--area", help="エリアslug（カンマ区切り）")
    ap.add_argument("--from", dest="date_from", help="開始日 YYYY-MM-DD")
    ap.add_argument("--to", dest="date_to", help="終了日 YYYY-MM-DD")
    ap.add_argument("--max-rank", type=int, help="この順位まで")
    ap.add_argument("-o", "--out", help="出力ファイル（省略で画面）")
    a = ap.parse_args()

    areas = set(a.area.split(",")) if a.area else None
    files = sorted((ROOT / "data" / a.kind).glob("*/*.csv*"))
    out = open(a.out, "w", newline="", encoding="utf-8") if a.out else sys.stdout
    w = None
    for f in files:
        d = f.name[:10]
        if (a.date_from and d < a.date_from) or (a.date_to and d > a.date_to):
            continue
        raw = gzip.decompress(f.read_bytes()) if f.suffix == ".gz" else f.read_bytes()
        for r in csv.DictReader(raw.decode("utf-8").splitlines()):
            if areas and r.get("area_slug") not in areas:
                continue
            if a.max_rank and "rank" in r and int(r["rank"]) > a.max_rank:
                continue
            cols = a.cols.split(",") if a.cols else list(r.keys())
            if w is None:
                w = csv.DictWriter(out, fieldnames=cols, extrasaction="ignore")
                w.writeheader()
            w.writerow(r)


if __name__ == "__main__":
    main()
