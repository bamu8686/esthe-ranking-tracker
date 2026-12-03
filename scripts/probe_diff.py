#!/usr/bin/env python3
"""probe スナップショット2回分を比べる。usage: probe_diff.py DIR_BEFORE DIR_AFTER [area:uuid ...]

各店舗について、店舗ページと公式サイトの「見える文字の行」の増減と、一覧カードの増減を出す。
引数で渡した店（急上昇した店）を先に、ほかを対照として件数の比較を出す。
"""
import csv
import gzip
import html as H
import re
import sys
from collections import Counter
from pathlib import Path


def lines(p: Path):
    if not p.exists():
        return None
    h = gzip.decompress(p.read_bytes()).decode("utf-8", "replace")
    h = re.sub(r"(?is)<script.*?</script>|<style.*?</style>|<!--.*?-->", "", h)
    t = H.unescape(re.sub(r"<[^>]+>", "\n", h))
    return [l.strip() for l in t.split("\n") if l.strip()]


def card(p: Path, uuid: str):
    if not p.exists():
        return None
    h = gzip.decompress(p.read_bytes()).decode("utf-8", "replace")
    parts = re.split(r'<div class="shop-ranking ', h)
    for c in parts:
        if f"shop-detail/{uuid}/" in c[:3000]:
            c = re.sub(r"\d+位", "N位", c)
            c = re.sub(r'<img src="/assets/img/\d+\.png" alt="N位">', "", c)
            return [l for l in re.sub(r"<[^>]+>", "\n", H.unescape(c)).split("\n") if l.strip()]
    return None


def diff(a, b):
    if a is None or b is None:
        return None
    ca, cb = Counter(a), Counter(b)
    return list((ca - cb).elements()), list((cb - ca).elements())


def main():
    A, B = Path(sys.argv[1]), Path(sys.argv[2])
    focus = [x.split(":") for x in sys.argv[3:]]
    man = {(r["kind"], r["area"], r["key"]): r for r in csv.DictReader(open(B / "manifest.csv"))}
    mana = {(r["kind"], r["area"], r["key"]): r for r in csv.DictReader(open(A / "manifest.csv"))}
    shops = [(k[1], k[2]) for k in man if k[0] == "shop" and ("shop", k[1], k[2]) in mana]
    order = [tuple(f) for f in focus] + [s for s in shops if list(s) not in focus]
    for area, u in order:
        out = []
        for kind in ("shop", "official"):
            d = diff(lines(A / "pages" / f"{kind}__{area}__{u}.html.gz"), lines(B / "pages" / f"{kind}__{area}__{u}.html.gz"))
            ra, rb = mana.get((kind, area, u), {}), man.get((kind, area, u), {})
            lm = f" LM {ra.get('last_modified','')} -> {rb.get('last_modified','')}" if ra.get("last_modified") != rb.get("last_modified") else ""
            if d and (d[0] or d[1]) or lm:
                out.append(f"  [{kind}] -{len(d[0]) if d else '?'} +{len(d[1]) if d else '?'}{lm}")
                if d:
                    for x in d[0][:15]:
                        out.append(f"     - {x[:100]}")
                    for x in d[1][:15]:
                        out.append(f"     + {x[:100]}")
        d = diff(card(A / "pages" / f"ippan__{area}__list.html.gz", u), card(B / "pages" / f"ippan__{area}__list.html.gz", u))
        if d and (d[0] or d[1]):
            out.append(f"  [card] -{len(d[0])} +{len(d[1])}: " + " | ".join(d[0][:5]) + " => " + " | ".join(d[1][:5]))
        tag = "FOCUS" if [area, u] in focus else "ctrl"
        print(f"== {tag} {area} {u} {'(変化なし)' if not out else ''}")
        print("\n".join(out))


if __name__ == "__main__":
    main()
