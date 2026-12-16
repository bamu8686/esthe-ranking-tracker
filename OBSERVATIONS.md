# 公開情報と順位変動の検証

## 何を何時に記録するか

1. 既存の hourly-ranking は毎時6分と予備36分。通常のエリア一覧を再利用し、87エリアの公開順位と表示内容を比較する。追加の一覧リクエストはない。
2. public-details は main の順位収集が正常終了した時点と、毎時18分の定刻に未収集の時間枠を確認する。同じ時間枠の実行は直列化し、既に保存済みなら追加の取得はしない。[detail_hours.json](detail_hours.json) の配列の添字は日本時間の0〜23時。87エリアを1日1巡するように割り振り、各エリアの最新取得枠にサムネイルがある全店を対象とする。店舗の入れ替わりは取得時に反映。所沢・入間は1時台。エリア変更時は [areas.json](areas.json) と時間割を合わせる。
3. 各店で店舗トップ、在籍、動画、ニュースの公開HTML各1ページを直接読む。画像・動画本体、個人詳細、計測用バナー、ログイン、クリック操作は使わない。外部の解析タグは実行しない。robots.txtを確認し、1件ずつ2.5秒以上の間隔で取得。拒否や制限・繰り返す障害で停止。38分の上限以降は budget。取得元の仕様や利用条件変更時は public-details を停止して再確認する。
4. 本番は順位取得後の自動起動、定期実行、手動の scheduled。初回の導入時は data/detail_runs がなければ main の更新を機に本番1枠を開始する。その後のコード変更時は1店の4ページだけを data_test に保存し、エリア採取も所沢のみのテスト。PRは読み取り専用で、同一リポジトリのPRに限り所沢の一覧と1店の検証も行う。試験も実リクエストになる。GitHub側の混雑や制限で抜けた枠は未取得として扱う。
5. 対象規模の目安は有料2,112店で8,448ページ/日。待機だけでも約350分/日を追加する。非公開リポジトリの実行時間枠とストレージを確認する。課金設定は変更しない。公開HTML取得自体がアクセス指標に影響する可能性がある。観測開始日と各リクエスト時刻を解析に残す。

## 取得テーブル

結合キーは area_slug と shop_uuid。順位の時間枠は slot_jst。日次測定の slot_jst は収集開始枠で、ranking_slot_jst は対象選定に使った順位枠。因果の前後判断には fetched_at_jst を使う。GitHub実行IDは github_run_id。

| 保存先 | 読み方 |
|---|---|
| data/listing_signals/YYYY/YYYY-MM-DD.csv(.gz) | 毎時の一覧。thumbnail_keys はサムネイルのパス指紋。pickup_positions / pickup_keys / pickup_new は表示順、店舗内の識別用ハッシュ、NEW。news_positions / news_ids / news_title_keys / news_posted_jst は見えている投稿の順番、ID、先頭120文字の見出し指紋、表示時刻。複数値は同じ並びで縦棒区切り。空欄や行なしは未観測。 |
| data/detail_runs/YYYY/YYYY-MM-DD/HH.csv | 1店舗・ページ種別ごとの取得結果。status が ok の行だけを分析。item_count は解析できた対象数。shop はトップの構造確認1件。image_count はDOMにある対象の画像パス数でアルバム総数ではない。age_or_time_count と status_label_count は表示情報を拾えた項目数。 |
| data/detail_items/YYYY/YYYY-MM-DD/HH.csv.gz | 観測順 position、ページ内の item_key と image_keys、表示日時 display_time または相対時間 display_age、確認できた出勤ラベル schedule_label。個人名、画像本体、Cookieは追加収集しない。 |
| data/analysis/DETAIL_COVERAGE.md | 直近24時間枠で公開4ページすべて取得できた店と、未着手・未確認の内訳。分母は取得済みランキングの最新有料店。 |
| data/analysis/INTERVENTIONS.md | 施策前後の同時刻比較と重複施策、欠測、観測待ちの記録。 |

- 在籍は一覧の対象コードを店舗ごとにハッシュ化したもの。人物写真は公開カード上の代表画像だけ。待機中などの表示がない場合の勤務状態は未確認。動画とニュースはサムネイルのパスを識別の手掛かりとする。素材そのものや投稿者の同一性は保証できない。
- added／removed は同じ時刻帯の過去3日以内で直近の解析成功時との差。両方正なら件数が同じでも入れ替わりの候補。order_changed は共通項目の相対順の変化、image_changed は画像集合の変化。前回値なしや情報不足は空欄。previous_jst から今回までの間に変わったことだけが分かる。
- HTTP成功でも未解析なら unparsed。掲載ゼロと区別できない。画像パスのクエリやWebPの差はできるだけ正規化する。表示件数制限・ページ分割・動的読み込み・名前の再利用で過小計測や見かけの変化が生じる。
- 観測時点で上位だから閲覧が増える方向もあり、順位だけから得点上限・業者の効果・ペナルティ・IPやCookieの利用は判定できない。おすすめ欄と店舗の順位は分けて扱う。

## 施策記録と再計算

[interventions.csv](interventions.csv) に一意の event_id、area_slug、shop_uuid、開始時刻の下限 start_jst、上限 end_jst、kind、note を記入する。時刻は YYYY-MM-DD HH:MM、日本時間。確定なら上限を空にする。時刻が幅を持つ場合はその区間全体を除外。申告、初観測、分析上の仮説を区別し、複数施策の同時期実施は記録する。未確認の業者施策や投稿を実績として数えない。Slackの原文や秘密情報は置かない。

```bash
python -B -m unittest discover -s tests
python scripts/analysis_report.py --data-dir data --events interventions.csv --output data/analysis/INTERVENTIONS.md
python scripts/detail_coverage.py --data-dir data --output data/analysis/DETAIL_COVERAGE.md
```

個店収集は1日1回が目標。写真・動画の正確な変更時刻は分からない。更新時点を直前の成功から今回の初観測までの区間として比較し、変化前後の同時刻・同じ店・同じ順位帯や、直近の同一エリア競合を併記する。特定の店だけ測定を増やさない。
