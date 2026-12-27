# 命令の一覧

[文書の一覧](../README.md#文書の一覧)

集める・仕分ける・精度を測る命令です。寄附・交付金・数字の読みと、画面と、確認の画面の命令は、それぞれの文書の始めにあります。

[uv](https://docs.astral.sh/uv/) が要ります。Python 3.13 と部品は uv が用意します。
下の命令は、このリポジトリのフォルダの中で動かします。Linux（WSL）で動かす前提です。

```bash
./check.sh   # 書き方・型・テスト・入れてはいけないファイルの検査

# 令和5〜7年分の報告書がそろっているかを、年と団体ごとの表で見る（つながない）
uv run python -m seiji_shikin.collect status

# 取るファイルの一覧を作る（PDF は取らない）→ 一覧にある PDF を、間をあけて1つずつ取る
# 手元にあるものは取らない。途中で止めても、もう一度動かせば続きから取る
uv run python -m seiji_shikin.collect list
uv run python -m seiji_shikin.collect fetch

# 報告書の出し直し（追加分・解散分）と、総務省のページの変わったところを知らせる
uv run python -m seiji_shikin.collect watch

# 精度を測る PDF だけを取る
uv run python -m seiji_shikin.fetch data/samples.toml

# 年と団体ごとに、読むページと「不明」のページが何ページあるかを表で見る（つながない）
uv run python -m seiji_shikin.sorting
# 読むページと「不明」のページを、総務省の URL と一緒に出す。all なら「読まない」ページも出す
uv run python -m seiji_shikin.sorting pages
uv run python -m seiji_shikin.sorting all

# 仕分けを作り直す：様式の番号を読む（全部で約50分。途中で止めても続きから）→ 寄附者の区分を読む
uv run python -m seiji_shikin.forms
uv run python -m seiji_shikin.donors

# 会社・団体の寄附の明細を、代表者の氏名の欄を塗りつぶした画像にする
# 仕分けで「読む」と決まったページのほか（個人の寄附・不明など）は、画像にせずに止まる
uv run python -m seiji_shikin.pages <PDF> <ページ> local/page.png --kind donation
# その他の収入のページを、金額の欄だけの画像にする（摘要と備考は写さない）
uv run python -m seiji_shikin.income <PDF> <ページ> local/page.png

# 文字読み取りソフトの準備（初めてのときだけ。約157MBのモデルを取る）
uv run python -m seiji_shikin.ocr

# 読み取りの精度を、手で作った正解と比べる
uv run python -m seiji_shikin.measure read packed
uv run python -m seiji_shikin.measure faults

# 続いた明細を読み、検算の結果だけを出す。会社・団体か政治団体と決まったページだけを読む
# 範囲はいくつでも渡せる。離れた範囲のあいだでは、前のページからの続きを切って検算する
uv run python -m seiji_shikin.measure section <PDF>:<始め>-<終わり> ...
```
