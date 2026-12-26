// 会社が1年に出せる寄附の上限。全部の政党と政治資金団体への合計で見る
import rules from './limits.json';

const OKU = 100_000_000;
const MAN = 10_000;

/** 上限の決まりの出どころと、この表で合っていると確かめた年 */
export const RULES = rules;

/** いちばん低い上限と、いちばん高い上限。会社でない団体も同じ */
export const LOWEST = 750 * MAN;
export const HIGHEST = 10_000 * MAN;

/** 資本金（円）から、上限（円）を決める。政治資金規正法21条の3 */
export function limitOf(capital: number): number {
  if (!Number.isSafeInteger(capital) || capital <= 0) throw new Error('資本金の額ではありません');
  if (capital < 10 * OKU) return LOWEST;
  if (capital < 50 * OKU) return 1500 * MAN;
  // 50億円を超える50億円ごとに500万円を足す。6,000万円に届いたあとは300万円ずつ
  const steps = Math.floor((capital - 50 * OKU) / (50 * OKU));
  const more = Math.min(steps, 6) * 500 * MAN + Math.max(steps - 6, 0) * 300 * MAN;
  return Math.min(3000 * MAN + more, HIGHEST);
}
