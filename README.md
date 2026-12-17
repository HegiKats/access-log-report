# access-log-report

Apache / Nginx のアクセスログを集計して、ステータスコード別・URL 別・時間帯別などのレポートを Markdown / CSV / JSON で出力する Python スクリプトです。

- Python 3.9 以上の**標準ライブラリだけ**で動作 (追加インストール不要)
- `.gz` に圧縮されたローテーション済みログもそのまま読める
- 期間の指定、静的ファイル (画像・CSS・JS) の除外ができる
- CSV は Excel でそのまま開ける (BOM 付き UTF-8)

## 出力される内容

| 集計 | 内容 |
|---|---|
| 概要 | リクエスト数、期間、ユニーク IP 数、転送量、5xx の割合、4xx の件数、解析できなかった行数 |
| ステータスコード別 | 200 / 301 / 404 / 500 … ごとの件数と割合 |
| メソッド別 | GET / POST … ごとの件数 |
| 時間帯別 | 1 時間ごとの件数 (ピーク時間の把握) |
| URL 別 | アクセスの多い URL (クエリ文字列は除いて集計) |
| 転送量の多い URL | 帯域を使っている URL |
| 404 の多い URL | リンク切れや不審なアクセスの発見 |
| 5xx の多い URL | エラーが出ている箇所の特定 |
| IP 別 | アクセスの多い IP (攻撃やクローラーの発見) |
| User-Agent 別 | ブラウザ・ボットの内訳 |

出力例は [samples/report-example.md](samples/report-example.md) を見てください (サンプルログから生成したものです)。

## 使い方

```bash
# Markdown で標準出力に表示
python3 access_log_report.py /var/log/nginx/access.log

# ローテーション済みのログ (.gz) もまとめて集計し、上位 20 件を表示
python3 access_log_report.py /var/log/nginx/access.log /var/log/nginx/access.log.*.gz --top 20

# 期間を指定して、画像や CSS を除いて集計し、ファイルに保存
python3 access_log_report.py access.log \
  --since 2026-12-01T00:00 --until 2026-12-02T00:00 \
  --exclude-static -o report.md

# CSV で出力 (report/ に summary.csv, status.csv, path.csv ... を作成)
python3 access_log_report.py access.log --format csv --output-dir report/

# JSON で出力 (他のツールに渡すとき)
python3 access_log_report.py access.log --format json > report.json

# 標準入力から読む
zcat access.log.*.gz | python3 access_log_report.py -
```

### オプション

| オプション | 説明 |
|---|---|
| `-f`, `--format` | `markdown` (既定) / `csv` / `json` |
| `-o`, `--output` | Markdown / JSON の出力先ファイル |
| `--output-dir` | CSV の出力先ディレクトリ (既定: `report`) |
| `-n`, `--top` | ランキングの件数 (既定: 10) |
| `--since` / `--until` | 集計する期間。`2026-12-01T09:00` や `2026-12-01T09:00+09:00` の形式。タイムゾーンを省略すると実行環境のローカル時刻 |
| `--exclude-static` | `.css` `.js` `.png` などの静的ファイルを除外 |

## 対応しているログ形式

Apache と Nginx の既定の形式に対応しています。

- **combined** (`LogFormat "%h %l %u %t \"%r\" %>s %b \"%{Referer}i\" \"%{User-Agent}i\""` / Nginx の `combined`)
- **common** (Referer と User-Agent が無い形式)

末尾に応答時間などの項目を追加しているログも、先頭が上の形式であれば読めます。形式に合わない行は「解析できなかった行」として数え、処理は止めません。

時間帯別の集計は、ログに記録された時刻 (サーバーのタイムゾーン) のまま行います。

## サンプルとテスト

```bash
# サンプルログで試す
python3 access_log_report.py samples/access.log

# テスト (pytest が必要)
pip install pytest
pytest -q
```

`samples/access.log` は `samples/generate_sample.py` で生成した架空のログです。IP アドレスはドキュメント用の予約範囲 (RFC 5737) だけを使っています。

## カスタマイズの例

案件に合わせて次のような変更ができます。

- 独自の LogFormat への対応 (正規表現 `LOG_PATTERN` の変更)
- 応答時間の集計 (遅い URL のランキング)
- 日別・曜日別の集計、グラフ画像の出力
- 毎日 cron で実行して、レポートをメールや Slack に送る

## ライセンス

Copyright (c) 2026 HegiKats. All rights reserved.

作品例として閲覧のみを目的に公開しています。許可なく使用・複製・改変・再配布することはできません。詳しくは [LICENSE](LICENSE) を参照してください。
