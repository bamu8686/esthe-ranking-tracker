# メンズエステ順位の毎時計測

全国メンズエステランキング（https://www.esthe-ranking.jp/ ）のメンズエステ部門（`/{エリア}/ippan/`）について、
11エリアの1〜30位を毎時5分ごろ（日本時間）に記録する（分析の主対象は1〜20位、20位から落ちた店舗も30位まで追える）。目的はエリア別・店舗別・時間帯別の比較から順位の決まり方を分析すること。

- 取得状況は [COVERAGE.md](COVERAGE.md)（毎回更新）で確認できる。
- 対象エリアは [areas.json](areas.json)。追加・削除はこのファイルを編集するだけ。

## 動き方

GitHub Actions（`.github/workflows/hourly.yml`）が毎時5分に動く。取れなかったエリアがあれば、同じ実行の中で5分ごと（10分、15分…50分）に、そのエリアだけ取り直す。
50分を過ぎても取れないエリアが残ったら、実行を「失敗」で終える。GitHub の通知設定が既定のままなら、失敗した実行はメールで届く。
GitHub 側の都合で5分の実行自体が起きなかったときのために、35分にも予備の実行がある（取れていれば数秒で終わる）。
実際に取った時刻は `fetched_at_jst` と `delay_min` に残る。1ページごとに4秒あけて取る。

## データ

### data/rankings/YYYY/YYYY-MM-DD.csv（1行 = 1回の取得 × 1エリア × 1順位）

前日以前のファイルは `.csv.gz` に圧縮される（pandas はそのまま読める）。

| 列 | 内容 |
|---|---|
| slot_jst | 時間枠（例 `2026-11-27 13:00`）。エリア間・日付間を比べるときの時間の軸 |
| fetched_at_jst | 実際に取得した時刻 |
| delay_min | 時間枠の0分から何分遅れて取ったか |
| area_slug / area_name / prefecture | エリア |
| rank | 順位（PR枠は数えない） |
| shop_uuid | 店舗ID。店名が変わっても同じ |
| shop_name | 店名 |
| has_thumbnail | 店舗サムネイルがあるか（1=有料プランの目印、0=テキストのみ） |
| in_pr_slot | その回、PR枠にも出ていたか |
| today_staff / therapist_count | 「本日出勤N名」「セラピストN名」 |
| tab_total_shops | タブに出ているメンズエステ店の総数 |

### data/runs.csv（1行 = 1回の取得 × 1エリア）

取れたかどうかの記録。`ok=1` は少なくとも1〜20位がそろって取れたもの。`ranks_parsed` は保存した順位の数（通常30）。失敗した回の生HTMLは `data/raw/` に残る。

### data/shops.csv

店舗マスタ（UUID、店名、エリア、初めて見た時刻、最後に見た時刻）。

## 分析の例（pandas）

```python
import pandas as pd, glob
df = pd.concat(pd.read_csv(f) for f in glob.glob("data/rankings/*/*.csv*"))
df["slot"] = pd.to_datetime(df["slot_jst"])
df["hour"] = df["slot"].dt.hour

# 時間帯ごとに、前の時間から順位が変わった店舗の割合（更新・リセットの時刻探し）
df = df.sort_values(["area_slug", "shop_uuid", "slot"])
df["moved"] = df.groupby(["area_slug", "shop_uuid"])["rank"].diff().fillna(0).ne(0)
print(df.pivot_table(index="hour", columns="area_slug", values="moved", aggfunc="mean").round(2))

# ずっと上位にいる店舗（20位以内にいた割合と平均順位）
n_slots = df.groupby("area_slug")["slot"].nunique()
s = df.groupby(["area_slug", "shop_uuid", "shop_name"]).agg(times=("rank", "size"), avg_rank=("rank", "mean"))
s["share_in_top20"] = s["times"] / s.index.get_level_values(0).map(n_slots)
print(s.sort_values(["area_slug", "avg_rank"]))
```
