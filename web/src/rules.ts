// 「要確認」にするものさし。どの党・どの団体・どの年でも同じものを使う

/** 前の年からの大きな増減。差がこの額（円）以上で、大きいほうが小さいほうの times 倍以上 */
export const CHANGE = { least: 100_000_000, times: { top: 3, bottom: 2 } };

const { top, bottom } = CHANGE.times;
export const CHANGE_TEXT = `差が${CHANGE.least / 100_000_000}億円以上で、大きいほうの額が小さいほうの${top / bottom}倍以上`;

/** 割り算の端数で境目がずれないように、整数のかけ算で比べる */
export const isBigChange = (before: number, now: number): boolean =>
  Math.abs(now - before) >= CHANGE.least &&
  Math.max(before, now) * bottom >= Math.min(before, now) * top;
