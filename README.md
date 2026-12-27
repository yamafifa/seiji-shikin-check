# seiji-shikin-check

全政党の政治資金を見比べるアプリ

総務省が公表している政治資金収支報告書を読み取り、全政党を同じものさしで並べて、数字の食い違いを
自分の目で確かめられるようにします。いまは作り始めで、令和5〜7年分の
収入・支出の総額、収入の内訳（政党交付金は総務省の公表額とも比べます）、支出の使い道を見比べる画面と、
令和7年分の会社・団体の寄附と、政治団体の寄附を多い順に見る一覧、数字の食い違いや大きな増減、会社の寄附の上限を見る「要確認」のチェック、
読み取った数字を人が確かめて直す画面まであります。

## 未確認の数字と名前があります

ここにある数字と名前には、**人がまだ元の報告書と見比べていないもの（未確認）が多くあります**。
読み取りの誤りが残っているかもしれません。2026年12月27日の時点で、未確認は次のとおりです。

| データ | 未確認 |
|---|---|
| 収入・支出の総額と内訳の数字 | 1,419のうち891 |
| 寄附した会社・団体の名前 | 1,176のうち1,105 |
| 寄附した政治団体の名前 | 285のうち243 |
| 会社の資本金 | 63の全部 |

画面では、確かめていないものに「未確認」と出ます。使うときは、画面のリンクから総務省の PDF を開いて確かめてください。

## 言葉の決まり

- このアプリは「要確認」「数字の食い違い」を示すだけで、法律に反しているかは判断しません。
  画面・データ・コミットの文でも、言い切る言葉は使いません
- 「要確認」には必ず理由と、根拠になる PDF のページを付けます
- 全政党を同じルールで扱います。特定の党だけの例外をコードに書きません

## git に入れないもの

報告書の PDF には個人の名前と住所が載っています。次のものは手元の `local/` にだけ置きます。

- PDF、ページの画像、OCR（文字読み取りソフト）の生の出力、OCR のモデル

個人の寄附者の名前・住所と、会社や団体の代表者の名前は、データに保存しません。

## 動かし方

Linux（WSL）で動かす前提です。見比べる画面を開くだけなら、[Node](https://nodejs.org/) の 26.13.1 だけで動きます
（違う版では `npm ci` が止まります）。画面のデータは git に入っているので、報告書は集めなくてかまいません。

```bash
git clone https://github.com/yamafifa/seiji-shikin-check.git
cd seiji-shikin-check/web
npm ci        # 始めの1回だけ
npm run dev   # http://127.0.0.1:5173/ をブラウザで開く。止めるときは Ctrl+C
```

報告書を集めて読む命令と検査には、[uv](https://docs.astral.sh/uv/) も要ります。Python 3.13 と部品は uv が用意します。
人が確かめる画面は、先に[報告書を集めて](docs/collect.md)から使います。

コードを変えたら、リポジトリのフォルダで `./check.sh`（書き方・型・テスト・入れてはいけないファイルの検査）を動かします。

## 文書の一覧

| 知りたいこと | 文書 |
|---|---|
| **使う** | |
| 命令の一覧 | [commands](docs/commands.md) |
| 画面の見方 | [screen](docs/screen.md) |
| 「要確認」と、会社の寄附の上限の見方 | [concerns](docs/concerns.md) |
| **集めて読む** | |
| 報告書を集める | [collect](docs/collect.md) |
| 読むページの決め方 | [sorting](docs/sorting.md) |
| 総額・収入の内訳・使い道の数字 | [figures](docs/figures.md) |
| 政党交付金 | [grants](docs/grants.md) |
| 会社・団体の寄附 | [donations](docs/donations.md)・[読みの決まり](docs/donations-rules.md) |
| 政治団体の寄附 | [political](docs/political.md) |
| **人が確かめる** | |
| 数字を確認して直す | [confirm/figures](docs/confirm/figures.md) |
| ページが無い数字と、画面の守り | [confirm/missing](docs/confirm/missing.md) |
| 会社・団体の名前と金額 | [confirm/names](docs/confirm/names.md) |
| 政治団体の名前と金額 | [confirm/names-political](docs/confirm/names-political.md) |
| **コードの構成** | |
| 全体の流れ | [code/overview](docs/code/overview.md) |
| Python の部品 | [code/python](docs/code/python.md) |
| 画面の部品 | [code/web](docs/code/web.md) |
| データのファイル | [code/data](docs/code/data.md) |

## 使っているもの

- 文字の読み取り：[NDLOCR-Lite](https://github.com/ndl-lab/ndlocr-lite)（国立国会図書館、
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/deed.ja)）。改変せずに、別のソフトとして動かしています
- 報告書：[総務省 政治資金収支報告書](https://www.soumu.go.jp/senkyo/seiji_s/seijishikin/)

## ライセンス

[MIT](LICENSE)。文字読み取りソフトと、元の報告書は含みません。それぞれの決まりに従ってください。
