# 画面の部品

[文書の一覧](../../README.md#文書の一覧)

`web/src/` は TypeScript だけで書き、React などの画面の部品集は使っていません。Vite で動かし、
Vitest で試し、Biome で書き方をそろえます。画面の見方は [画面](../screen.md) にあります。

| ファイル | すること |
|---|---|
| `main.ts` | 始まり。JSON を読んで `mount` に渡す |
| `mount.ts` | 番地に合う画面を出す。年の切りかえと「戻る」もここ |
| `route.ts` | 番地の形。`#R7` は比べる画面、`#R7/党の名前` は党の詳しい画面 |
| `data.ts` | JSON の形と、数字の見せ方 |
| `view.ts` | 比べる画面。HTML の要素を作る `h` もここ |
| `party.ts` | 党の詳しい画面 |
| `donation.ts` | 寄附の多い順の一覧。会社・団体と政治団体で同じものを使う |
| `concern.ts` | 「要確認」のチェックを決める |
| `limitConcern.ts` | 「要確認」のうち、会社の寄附の上限を決める |
| `concernView.ts` | 「要確認」の一覧を出す |
| `rules.ts` | 大きな増減のものさし |
| `limits.ts`・`limits.json` | 資本金から決まる上限の表と、その出どころ |
| `style.css` | 見た目 |

ほかの JSON は Python が作ります（[データのファイル](data.md)）。手で直しません。

## 決まり

- 総額と内訳のまとめ方・検算は Python が決める。画面を開くたびに今のデータから計算するのは、次の3つ
  - 内訳の割合と、内訳を足した額が合計と同じか（`data.ts` の `shares`）
  - 寄附：会社・団体ごとの合計と順位、総括表の額と「合う」か（`donation.ts`）。Python の検算を変えたら、ここも見る
  - 「要確認」のチェック（`concern.ts`・`limitConcern.ts`）
- 外のサイトと通信しない。`index.html` の Content-Security-Policy（読み込んでよい所の決まり）でも止める
- 公開用に作ったものに、報告書の PDF・画像・確認の画面が混ざらないことを、`web/tests/public.test.ts` で確かめる
