# データのファイル

[文書の一覧](../../README.md#文書の一覧)

「人」は人か AI が手で書くファイル、ほかは命令が作るファイルです。命令の名前は
[Python の部品](python.md)の名前です。「確認の画面」は `confirm_server` です。

## 集める・仕分ける

| ファイル | 作るもの | 中身 |
|---|---|---|
| `data/sources.toml` | 人 | どのページから集めるかと、団体と党のつながり |
| `data/samples.toml` | 人 | 精度を測る PDF の一覧 |
| `data/files.json` | `collect list` | 取るファイルの一覧 |
| `data/manifest.json` | `collect fetch`・`fetch` | 取った PDF の URL・日・指紋（sha256）・ページ数 |
| `data/watch.json` | `collect watch` | 出し直しを見た記録 |
| `data/forms.json` | `forms` | ページごとの様式の番号 |
| `data/seen_forms.tsv` | 人 | ソフトが読めなかった番号を、目で見て決めたもの |
| `data/donor_totals.tsv` | 人 | 寄附者の区分を決めるときに比べる、総括表の金額 |
| `data/donors.json` | `donors` | 寄附の明細のページの区分 |
| `data/seen_donors.tsv` | 人だけ | 区分が不明のページの答え。個人の名前が載っているかもしれないので、AI はページを開かない |
| `data/unsorted_amounts.tsv` | `unsorted read` | 区分が不明のページの金額 |

## 読んだもの（`data/readings/`）

| ファイル | 作るもの | 中身 |
|---|---|---|
| `talk1.tsv`・`talk2.tsv` | `readings add` | 総括表などの、会話の1回目と2回目の読み |
| `soft.tsv` | `readings soft` | 同じページの、ソフトの読み（照らし合わせだけ） |
| `decided.tsv` | 人 | 2回が違ったときの3回目の読み（いまは無い） |
| `grants.tsv` | `grants soft`・`grants add`・確認の画面 | 政党交付金の読みと、人が入れた合計 |
| `donations.tsv` | `donations read`・`add` | 会社・団体の寄附 |
| `political.tsv` | `political read`・`add`・`enter` | 政治団体の寄附 |

## 人が確かめた記録（`data/readings/`）

確認の画面が書きます。コミットするまで控えがありません。

| ファイル | 中身 |
|---|---|
| `reviews.tsv` | 数字を見比べた記録 |
| `donation_names.tsv`・`donation_pairs.tsv`・`donation_sums.tsv` | 会社・団体の名前・似た名前の組・金額 |
| `political_names.tsv`・`political_pairs.tsv`・`political_sums.tsv` | 政治団体の同じもの |

`grants.tsv` の `person` の行も、人の記録です。

## 画面に出すもの

| ファイル | 作るもの | 中身 |
|---|---|---|
| `data/grants.tsv`・`data/grants_manifest.json` | `grants fetch` | 政党交付金の公表額と、取った記録 |
| `data/capitals.tsv` | 人 | 会社の資本金と出典 |
| `data/figures.tsv` | `readings build`・確認の画面 | 総額と内訳の数字の全部 |
| `web/src/screen.json` | `screen`・確認の画面 | `figures.tsv` を画面の形にしたもの |
| `web/src/reports.json` | `reports` | 元の報告書のリンク |
| `web/src/donations.json` | `donations build`・確認の画面 | 会社・団体の寄附の一覧 |
| `web/src/political.json` | `political build`・確認の画面 | 政治団体の寄附の一覧 |
| `web/src/capitals.json` | `capitals` | 会社の資本金 |

## 精度を測るもの

| ファイル | 中身 |
|---|---|
| `data/truth_pages.tsv` | 正解を作った28ページ |
| `data/truth/` | 手で作った正解。`measure` が使う |
