// 画面が読むデータの形と、数字の見せ方。項目のまとめ方は Python の screen.py が決める

export type Num = {
  value: number | null;
  state: string;
  source: string;
  page: number;
  /** 同じ金額がまたがっている、ほかのページ */
  more: { source: string; page: number }[];
  method: string;
  status: string;
  checked: string;
};
export type Part = Num & { name: string };
/** 本年の収入額から、分かっている内訳を引いた残り。from は、引き算に使った数字 */
export type Rest = Part & { from: (Num & { item: string })[] };
export type Check = {
  name: string;
  result: string;
  numbers: (Num & { year: string; item: string })[];
};
export type Group = {
  year: string;
  org: string;
  party: string;
  role: string;
  income: Num;
  carried: Num;
  expense: Num;
  next: Num;
  sources: Part[];
  rest: Rest;
  /** 総務省が公表した政党交付金の額。交付先の一覧に無ければ null */
  published: Num | null;
  uses: Part[];
  usesTotal: Num;
  checks: Check[];
};
export type Screen = { years: string[]; uses: string[]; sources: string[]; groups: Group[] };

const OKU = 100_000_000;

/** 億円で小数1桁。0.0 になってしまう小さい額は、0 でない数字が出るまで桁を増やす */
export function oku(yen: number): string {
  if (yen === 0) return '0円';
  const size = Math.abs(yen);
  let digits = 1;
  while (Number((size / OKU).toFixed(digits)) === 0) digits += 1;
  const text = (size / OKU).toLocaleString('ja-JP', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
  return `${yen < 0 ? '−' : ''}${text}億円`;
}

export const yen = (value: number): string => `${value.toLocaleString('ja-JP')}円`;

/** 数字が無いわけの、画面での言い方。データの「要確認」（政党交付金が公表額と同じにならない）は、
 * 党の画面の「要確認」のチェックと意味が違うので、別の言葉にする */
const STATES: Record<string, string> = {
  不明: '報告書に「不明」とある',
  要確認: '計算できない',
};

/** 金額が無いときは、0円と取り違えないように、理由の言葉を出す */
export const amount = (n: Num, show: (value: number) => string = oku): string =>
  n.value !== null ? show(n.value) : (STATES[n.state] ?? n.state);

export function yearName(year: string): string {
  const number = Number(year.slice(1));
  return `令和${number}年分（${2018 + number}年）`;
}

/** 大きい順。金額の無い団体も消さずに、最後に置く */
export function ranked(groups: Group[], key: 'income' | 'expense'): Group[] {
  const size = (g: Group) => g[key].value ?? Number.NEGATIVE_INFINITY;
  return groups.toSorted((a, b) =>
    size(a) === size(b) ? a.org.localeCompare(b.org, 'ja') : size(b) - size(a),
  );
}

export type Shares =
  | { kind: 'ok'; tenths: number[]; exact: number[] }
  | { kind: 'zero' }
  | { kind: 'different' }
  | { kind: 'unknown'; names: string[] };

/** 支出の使い道の割合。支出の総額は、総括表と支出の表の両方と比べる */
export const useShares = (g: Group): Shares =>
  shares(g.uses, [g.expense, g.usesTotal], '支出の総額');

/** 収入の内訳の割合。残りは引き算なので、分かっている内訳だけで足りない・多すぎるときは出さない */
export function sourceShares(g: Group): Shares {
  if (g.rest.state === '数字の食い違い') return { kind: 'different' };
  const result = shares([...g.sources, g.rest], [g.income], '本年の収入');
  if (result.kind !== 'unknown') return result;
  const names = result.names.filter((name) => name !== g.rest.name);
  if (names.length > 0) return { kind: 'unknown', names };
  // 残っているのは、事業収入の表の合計が空欄で、0円とは言えないとき（screen.py の _left_over）
  return { kind: 'unknown', names: ['事業収入'] };
}

/**
 * 割合。金額の分からない項目があるか、総額が分からなければ、残りだけで100%にせず「分からない」にする。
 * 空欄は、報告書に何も書いていない項目なので、0円として扱う（screen.py の検算と同じ）。
 * tenths は 0.1% を1とした整数で、足すと必ず 1000 になる
 */
function shares(parts: Part[], totals: Num[], totalName: string): Shares {
  const amounts = parts.map((u) => (u.state === '空欄' ? 0 : u.value));
  const bad = parts.filter((_, i) => {
    const value = amounts[i];
    return value === null || value === undefined || value < 0;
  });
  const names = bad.map((u) => u.name);
  if (totals.some((t) => t.value === null)) names.push(totalName);
  if (names.length > 0) return { kind: 'unknown', names };
  const known = amounts.map((a) => a ?? 0);
  const total = known.reduce((sum, a) => sum + a, 0);
  // 足した額が総額と違えば、何を100%とするか決まらない
  if (totals.some((t) => t.value !== total)) return { kind: 'different' };
  if (total === 0) return { kind: 'zero' };
  const exact = known.map((a) => (a / total) * 1000);
  const tenths = exact.map(Math.floor);
  const left = 1000 - tenths.reduce((sum, t) => sum + t, 0);
  exact
    .map((e, i) => ({ i, rest: e - Math.floor(e) }))
    .sort((a, b) => b.rest - a.rest)
    .slice(0, left)
    .forEach(({ i }) => {
      tenths[i] = (tenths[i] ?? 0) + 1;
    });
  return { kind: 'ok', tenths, exact: exact.map((e) => e / 10) };
}

export function percent(tenths: number, value: number): string {
  if (tenths === 0 && value > 0) return '0.1%未満';
  return `${(tenths / 10).toFixed(1)}%`;
}

/** 人が元の PDF を見た数字の状態。知らない言葉は、見ていないものとして扱う */
const SEEN = ['確認済み', '直した'];

export type Mark = { label: string; reason: string; strong: boolean };

/** 団体・年に付ける印と理由 */
export function marks(g: Group): Mark[] {
  const found: Mark[] = [];
  const names = (result: string) =>
    g.checks.filter((c) => c.result === result).map((c) => `「${c.name}」`);
  const different = names('合わない');
  if (different.length > 0) {
    found.push({
      label: '数字の食い違い',
      reason: `${different.join('')}が合いません。読み違いのことも、報告書の数字がもともと合っていないこともあります。`,
      strong: true,
    });
  }
  const unknown = names('計算できない');
  if (unknown.length > 0) {
    found.push({
      label: '計算できない',
      reason: `${unknown.join('')}を確かめられません。報告書に「不明」と書いてあるか、読み取れない数字か、空欄の合計か、載っているページを決められない数字か、行を読み取れていないか、足しても公表額と同じにならない政党交付金があります。`,
      strong: true,
    });
  }
  const numbers = [
    g.income,
    g.carried,
    g.expense,
    g.next,
    g.usesTotal,
    ...g.uses,
    ...g.sources,
    g.rest,
  ];
  if (numbers.some((n) => !SEEN.includes(n.status))) {
    found.push({
      label: '未確認',
      reason: '人が元の PDF と見比べていない数字があります。',
      strong: false,
    });
  }
  return found;
}
