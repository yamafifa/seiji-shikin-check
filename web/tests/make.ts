import type { Group, Num, Screen } from '../src/data';
import type { DonationOrg, Donations } from '../src/donation';
import rawDonations from '../src/donations.json';
import type { Report, Reports } from '../src/party';
import rawPolitical from '../src/political.json';

export const USES = [
  '人件費・事務所など',
  '組織活動',
  '選挙',
  '機関紙・事業',
  '調査研究',
  '支部などへの寄附・交付金',
  'その他',
];

export const SOURCES = [
  '個人の寄附',
  '会社・団体の寄附',
  '政治団体からの寄附',
  '党費・会費',
  '事業収入',
  '政党交付金',
  '残り',
];

export const num = (value: number | string, page = 2): Num => ({
  value: typeof value === 'number' ? value : null,
  state: typeof value === 'number' ? '' : value,
  source: `https://www.soumu.go.jp/a.pdf#page=${page}`,
  page,
  more: [],
  method: '会話で2回',
  status: '未確認',
  checked: '合う',
});

/** 作り物の団体。uses は使い道7つの金額、sources は収入の内訳6つと残りの金額 */
export function group(
  org: string,
  income: number | string,
  expense: number | string,
  uses: (number | string)[] = [expense, 0, 0, 0, 0, 0, 0],
  year = 'R7',
  sources: (number | string)[] = [0, 0, 0, 0, 0, 0, income],
): Group {
  const parts = sources.map((s, i) => ({
    name: SOURCES[i] ?? '',
    ...num(s, i === 4 ? 3 : i === 5 ? 4 : 2),
  }));
  const rest = parts[6];
  if (!rest) throw new Error('残りが無い');
  return {
    year,
    org,
    party: org,
    role: '政党本部',
    income: num(income),
    carried: num(5),
    expense: num(expense),
    next: num(6),
    sources: parts.slice(0, 6),
    rest: { ...rest, method: '引き算', from: [{ item: '本年の収入額', ...num(income) }] },
    published: num(sources[5] ?? 0, 1),
    uses: uses.map((u, i) => ({ name: USES[i] ?? '', ...num(u, 9) })),
    usesTotal: num(expense, 9),
    checks: [
      { name: '2つの表の支出の額', result: '合う', numbers: [] },
      { name: '政党交付金と総務省の公表額', result: '合う', numbers: [] },
    ],
  };
}

export const screenOf = (groups: Group[], years = ['R7', 'R6']): Screen => ({
  years,
  uses: USES,
  sources: SOURCES,
  groups,
});

export const report = (
  year: string,
  party: string,
  kind = '収支報告書',
  role = '政党本部',
  org = party,
  count = 1,
): Report => ({
  year,
  party,
  role,
  org,
  kind,
  files: Array.from({ length: count }, (_, i) => ({
    url: `https://www.soumu.go.jp/${year}-${i + 1}.pdf`,
    contents: count === 1 ? '' : `支出(${i + 1})`,
  })),
  transfers: [],
  activities: [],
});

/** 画面にある団体の全部に、PDF が1つの収支報告書がある一覧 */
export const reportsOf = (screen: Screen, more: Report[] = []): Reports => {
  const own = screen.groups.map((g) => report(g.year, g.party, '収支報告書', g.role, g.org));
  const same = (a: Report, b: Report) =>
    a.year === b.year && a.party === b.party && a.kind === b.kind && a.role === b.role;
  const reports = [...own.filter((a) => !more.some((b) => same(a, b))), ...more];
  return { years: screen.years, parties: [...new Set(reports.map((r) => r.party))], reports };
};

/** 令和7年分の団体の全部がある、会社・団体の寄附の一覧。書かなければ、明細の無い0円の団体 */
export const donationsOf = (
  screen: Screen,
  more: (Partial<DonationOrg> & { org: string })[] = [],
): Donations => ({
  years: ['R7'],
  orgs: screen.groups
    .filter((g) => g.year === 'R7')
    .map((g) => ({
      year: g.year,
      party: g.party,
      role: g.role,
      org: g.org,
      total: 0,
      result: '合う',
      sum: '未確認',
      pages: 0,
      unread: [],
      unsorted: 0,
      others: [],
      unnamed: [],
      companies: [],
      ...more.find((x) => x.org === g.org),
    })),
});

/** 本物の寄附者の名前を除いた文。アプリが書いた文だけを調べるとき、名前の中の字に反応しないようにする */
export function withoutNames(text: string): string {
  const data: Donations[] = [rawDonations, rawPolitical];
  const names = data
    .flatMap((d) => d.orgs.flatMap((o) => o.companies))
    .flatMap((c) => [...(c.name === null ? [] : [c.name]), ...c.names])
    .filter((name) => /[違不反正]/.test(name));
  return names.reduce((rest, name) => rest.replaceAll(name, ''), text);
}
