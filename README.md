# メンズエステ順位の毎時計測

全国メンズエステランキング（https://www.esthe-ranking.jp/ ）のメンズエステ部門（`/{エリア}/ippan/`）について、
関東全域＋浜松の87エリア（areas.json）の掲載全店の順位を毎時6分ごろ（日本時間）に記録する（2026-12-12 18時枠ごろまでは1〜30位のみ。分析の主対象は1〜20位）。目的はエリア別・店舗別・時間帯別の比較から順位の決まり方を分析すること。

- 取得状況は [COVERAGE.md](COVERAGE.md)（毎回更新）で確認できる。
- 対象エリアは [areas.json](areas.json)。追加・削除はこのファイルを編集するだけ。

## 仮説の検証

- [個店の取得状況](data/analysis/DETAIL_COVERAGE.md) で直近24枠の対象店、ページごとの取得率、失敗・未着手を確認できます。反映直後は順次埋まります。
- [施策前後の比較](data/analysis/INTERVENTIONS.md) は [施策記録](interventions.csv) の推定実施時間を除き、前後24枠・72枠の同じ時刻を比較します。所沢の過去の変更を例として登録しました。
- [記録項目・観測上の限界・運用方法](OBSERVATIONS.md) を参照してください。データ取得は有料店の公開HTMLまでです。非公開のアクセス数、配点、利用者識別子は取得しません。

## 動き方

GitHub Actions（`.github/workflows/hourly.yml`）が毎時6分に動く。取れなかったエリアがあれば、同じ実行の中で5分ごと（10分、15分…50分）に、そのエリアだけ取り直す。
50分を過ぎても取れないエリアが残ったら、実行を「失敗」で終える。GitHub の通知設定が既定のままなら、失敗した実行はメールで届く。
GitHub 側の都合で6分の実行自体が起きなかったときのために、36分にも予備の実行がある（取れていれば数秒で終わる）。
実際に取った時刻は `fetched_at_jst` と `delay_min` に残る。1ページごとに2秒あけて取る。

## データ

日付は日本時間。前日以前の日別ファイルは `.csv.gz` に圧縮される（pandas はそのまま読める）。
順位の表は軽く保ち、付帯情報は別ファイルに分けている。どれも `slot_jst`・`area_slug`・`shop_uuid` でつなげる。

### data/rankings/YYYY/YYYY-MM-DD.csv（順位の表。1行 = 1回の取得 × 1エリア × 1順位。掲載全店（2026-12-12 の途中までは1〜30位））

| 列 | 内容 |
|---|---|
| slot_jst | 時間枠（例 `2026-11-27 13:00`）。エリア間・日付間を比べるときの時間の軸 |
| fetched_at_jst | 実際に取得した時刻 |
| delay_min | 時間枠の0分から何分遅れて取ったか |
| area_slug | エリア（名前と都道府県は areas.json） |
| rank | 順位（PR枠は数えない） |
| shop_uuid | 店舗ID。店名が変わっても同じ |
| shop_name | 店名 |
| has_thumbnail | 店舗サムネイルがあるか（1=有料プランの目印、0=テキストのみ） |
| in_pr_slot | その回、PR枠にも出ていたか |

### data/shop_stats/YYYY/YYYY-MM-DD.csv（順位の表と同じ行の付帯情報）

`slot_jst, area_slug, rank, shop_uuid` に加えて、一覧の店舗カードに出ている次の項目。

| 列 | 内容 |
|---|---|
| today_staff / therapist_count | 本日出勤 / 在籍セラピスト数 |
| coupon_count / video_count | クーポン枚数 / 動画件数 |
| tab_total_shops | タブの店舗総数 |
| pr_slot_after_rank | その回PR枠に出ていれば、何位の下の枠か（3 か 6） |
| business_type | 業態（店舗型 など） |
| net_reserve | ネット予約ボタンがあるか |
| tags / tag_count | こだわりタグ（`|` 区切り）とその数 |
| before_opening / new_icon | 「オープン前」/ 新着（NEW）アイコン |
| min_price_text / min_price_yen | 最安料金の表示（例 `60分 14,000円～`）と金額 |
| description_hash | 紹介文の指紋。値が変わったら紹介文を書き換えたということ |

### data/news/YYYY/YYYY-MM-DD.csv（エリアの新着ニュース）

一覧ページ右の「新着ニュース」。同じ投稿は初めて見た回だけ1行。`first_seen_slot_jst, area_slug, news_id, posted_at_jst, news_type, shop_uuid, shop_name, title`。

### data/pickup/YYYY/YYYY-MM-DD.csv（店長一押し・おすすめセラピスト）

毎回の並び順。`slot_jst, area_slug, position, shop_uuid, therapist_id, therapist_name, is_new`。

### data/area_stats/YYYY/YYYY-MM-DD.csv（エリア統計、1日1回）

一覧ページ下の統計欄。`date_jst, slot_jst, area_slug, label, value, value_num`（例: 全店舗数、登録セラピスト人数合計、1時間あたり平均額相場、コース料金相場60/90/120分）。

### data/runs.csv / data/shops.csv

`runs.csv` は1回の取得 × 1エリアごとの成否（`ok=1` は1〜20位がそろったもの）。`shops.csv` は店舗マスタ（UUID、店名、エリア、初めて/最後に見た時刻）。失敗した回の生HTMLは `data/raw/` に残る。

## 必要な列だけ取り出す

```
python scripts/extract.py --cols slot_jst,area_slug,rank,shop_name               # 順位と店名だけ
python scripts/extract.py --area shinjuku --from 2026-11-27 --to 2026-12-03 --max-rank 20 -o shinjuku.csv
python scripts/extract.py --kind shop_stats --cols slot_jst,shop_uuid,coupon_count,video_count
--kind は rankings（既定）/ shop_stats / news / pickup / area_stats
```

pandas なら `pd.read_csv(f, usecols=["slot_jst", "area_slug", "rank", "shop_name"])` のように列を指定して読む。

## 分析の例（pandas）

```python
import pandas as pd, glob
df = pd.concat(pd.read_csv(f) for f in glob.glob("data/rankings/*/*.csv*"))
df = df[df["rank"] <= 20]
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
