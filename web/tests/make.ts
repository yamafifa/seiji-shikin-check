import type { Group, Num, Screen } from '../src/data';

export const USES = [
  '人件費・事務所など',
  '組織活動',
  '選挙',
  '機関紙・事業',
  '調査研究',
  '寄附',
  'その他',
];

export const num = (value: number | string, page = 2): Num => ({
  value: typeof value === 'number' ? value : null,
  state: typeof value === 'number' ? '' : value,
  source: `https://www.soumu.go.jp/a.pdf#page=${page}`,
  page,
  method: '会話で2回',
  status: '未確認',
  checked: '合う',
});

/** 作り物の団体。uses は使い道7つの金額 */
export function group(
  org: string,
  income: number | string,
  expense: number | string,
  uses: (number | string)[] = [expense, 0, 0, 0, 0, 0, 0],
  year = 'R7',
): Group {
  return {
    year,
    org,
    party: org,
    role: '政党本部',
    income: num(income),
    carried: num(5),
    expense: num(expense),
    next: num(6),
    uses: uses.map((u, i) => ({ name: USES[i] ?? '', ...num(u, 9) })),
    usesTotal: num(expense, 9),
    checks: [{ name: '2つの表の支出の額', result: '合う', numbers: [] }],
  };
}

export const screenOf = (groups: Group[], years = ['R7', 'R6']): Screen => ({
  years,
  uses: USES,
  groups,
});
