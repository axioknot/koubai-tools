# koubai-tools

国税庁「公売情報サイト」（koubai.nta.go.jp）の公売物件情報と、期間入札の入札結果（売却価額）を取得して、見積価額に対する売却価額の倍率を集計し、グラフと通知文を作る道具です。Python の標準ライブラリだけで動きます。

## ファイル

- `koubai_collect.py`：公式サイトの公開ページ（物件一覧→物件詳細、入札結果一覧→結果詳細）から、物件情報と期間入札の結果を取得して JSON で保存します。保存ファイルは listings_YYYYMMDD.json と results_YYYYMMDD.json で、取得時はリクエストの間隔を1秒空けます。保存するのは物件と価額に関する構造化項目だけで、自由記述（使用状況・その他事項など）や物件写真は保存しません
- `koubai_aggregate.py`：全期間の収集 JSON をマージし、実施局署・公売年度・公告番号・公売種別・売却区分番号の組み合わせで物件と結果を名寄せして、結果1件ごとの CSV（見積価額・売却価額・倍率）と、財産種別×都道府県などの集計 CSV を出力します
- `koubai_report.py`：集計 CSV から、倍率の分布グラフと種別ごとの倍率中央値の表の HTML と、通知文を作ります。環境変数 `DISCORD_WEBHOOK_URL` が設定されていれば、通知文を Discord にも送ります

## 使い方

```sh
# 1. 物件情報と入札結果を取得する
python3 koubai_collect.py data/

# 2. 集計する
python3 koubai_aggregate.py data/ koubai_sales_results.csv koubai_ratio_summary.csv

# 3. グラフと通知文を作る
python3 koubai_report.py koubai_sales_results.csv koubai_ratio_summary.csv koubai_report.html koubai_notify.txt
```

## 集計の読み方

倍率は「売却価額 ÷ 見積価額」です。見積価額は、税務署長が財産の評価額に基づいて決定し、原則として公売に先立って公告する価額です。売却は見積価額以上の入札の中から決まるため、売却成立分の倍率は1以上になります。入札結果は期間入札分のみが対象で、インターネット公売の結果は含みません。物件と結果の名寄せは、実施局署・公売年度・公告番号・公売種別・売却区分番号の組み合わせで行います。名寄せできなかった結果は、種別・地域を「不明」として集計します。入札がなかった結果は倍率が空欄になり、集計 CSV では入札なし件数に数えます。

## データの出典

国税庁公売情報サイト（国税庁）（https://www.koubai.nta.go.jp/）をもとに、Axioknot が作成。

データの利用条件は、公共データ利用規約（第1.0版）に準拠します。利用の際は出典の記載が必要です。編集・加工して利用する場合は、その旨も記載してください。

## ライセンス

MIT License です。詳しくは LICENSE を見てください。
