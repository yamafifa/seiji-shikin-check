# seiji-shikin-check

全政党の政治資金を見比べるアプリ

総務省が公表している政治資金収支報告書を読み取り、全政党を同じものさしで並べて、数字の食い違いを
自分の目で確かめられるようにします。いまは作り始めで、報告書の PDF（スキャン画像）を
どう読み取るかを決めている段階です。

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

[uv](https://docs.astral.sh/uv/) が要ります。Python 3.13 と部品は uv が用意します。

```bash
./check.sh   # 書き方・型・テスト・入れてはいけないファイルの検査

# 一覧に書いた PDF だけを、間をあけて取る。手元にあるものは取らない
uv run python -m seiji_shikin.fetch data/samples.toml

# 会社・団体の寄附の明細を、代表者の氏名の欄を塗りつぶした画像にする
# 個人の寄附のページには使わない（寄附した人の名前と住所は塗らない）
# 縦線が大きくとぎれた薄いページは、--kind table と band では名前の欄を見分けられないことがある
uv run python -m seiji_shikin.pages <PDF> <ページ> local/page.png --kind donation

# 文字読み取りソフトの準備（初めてのときだけ。約157MBのモデルを取る）
uv run python -m seiji_shikin.ocr

# 読み取りの精度を、手で作った正解と比べる
uv run python -m seiji_shikin.measure read packed
uv run python -m seiji_shikin.measure faults

# 続いた明細を読み、検算の結果だけを出す。会社・団体か政治団体と確かめたページだけに使う
# （個人の寄附のページは、名前と住所が塗られないまま読み取りソフトに渡ってしまう）
# 範囲はいくつでも渡せる。離れた範囲のあいだでは、前のページからの続きを切って検算する
uv run python -m seiji_shikin.measure section <PDF>:<始め>-<終わり> ...
```

取った PDF の元の URL・日・ハッシュ（中身の指紋）は `data/manifest.json` にあります。

## 読み取りの確かめ方

読み取った金額は、報告書にある小計や合計と式で比べます（検算）。結果は「合う・合わない・計算できない」の
3つで、読めない金額が1つでもあるページは「合う」にしません。打ち消し合う2つの誤りや、式の無い金額
（党費・会費など）、名前と日付の誤りは、検算では見つけられません。くわしくは
`src/seiji_shikin/check.py` の始めに書いています。

## 使っているもの

- 文字の読み取り：[NDLOCR-Lite](https://github.com/ndl-lab/ndlocr-lite)（国立国会図書館、
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/deed.ja)）。改変せずに、別のソフトとして動かしています
- 報告書：[総務省 政治資金収支報告書](https://www.soumu.go.jp/senkyo/seiji_s/seijishikin/)
