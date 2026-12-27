# 全体の流れ

[文書の一覧](../../README.md#文書の一覧)

サーバーもデータベースも使いません。Python が報告書を読んで JSON を作り、画面（TypeScript）はその JSON だけを見ます。

```text
総務省の PDF
  │  集める（collect・fetch）
  ▼
local/pdf/（手元だけ。git に入れない）
  │  仕分ける（forms・donors・unsorted）
  ▼
data/forms.json・data/donors.json（どのページを読んでよいか。sorting が見る）
  │  読む（readings・grants・donations・political）
  ▼
data/readings/（読んだ金額と名前。人が見比べた記録も、confirm_server がここに書く）
  │  検算して作る（readings build・screen・donations build・political build）
  ▼
web/src/*.json（元の報告書のリンクは reports、資本金は capitals が作る）
  │  Vite
  ▼
画面（web/）
```

## 置き場所

| 場所 | 入っているもの | git |
|---|---|---|
| `src/seiji_shikin/` | 集める・読む・確かめる Python。[Python の部品](python.md) | 入れる |
| `web/` | 見比べる画面。[画面の部品](web.md) | 入れる |
| `data/` | 一覧・読んだ数字・人の確認の記録。[データのファイル](data.md) | 入れる |
| `local/` | PDF・画像・名前を伏せる前の読み | 入れない |

テストは、Python が `tests/`、画面が `web/tests/` です。

## 画面は2つある

- **見比べる画面**（`web/`、5173番）：党ごとのお金を見る。JSON を読むだけで、何も書きかえない
- **確認の画面**（`confirm_server`、5180番）：人が報告書と見比べて直す。Python が HTML を作り、`data/` に記録を書く。
  報告書の画像が出るので、このパソコンの中だけで使い、公開用に作る画面には入れない

## どこを直すときも守っていること

- **確かめていないページの中身は読まない**：中身の読み取りと画像作りは、入口の `sorting.require_readable` で断る。
  確かめる前に触れるのは、様式の番号・寄附者の区分・金額の欄だけを読む `forms`・`donors`・`unsorted` だけ
- **読みと人の記録を分ける**：画面の数字は、いつも読みと人の記録から作り直す。作り直しても、人の「確認済み」は消えない
- **PDF の指紋（sha256）と結ぶ**：PDF が替わったら、古い読みと「確認済み」は使わずに知らせる
- **欠けたものを「合う」にしない**：読めない数字があれば「計算できない」にする

コードを変えるときの細かい決まりは [CLAUDE.md](../../CLAUDE.md) にあります。
