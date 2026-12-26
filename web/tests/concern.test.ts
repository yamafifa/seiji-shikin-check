// @vitest-environment jsdom
// 「要確認」のチェック。金額も名前も作り物
import { describe, expect, test } from 'vitest';
import { ANSWERS, type Answer, type Concern, concernsOf, oneOff } from '../src/concern';
import type { Check, Group, Screen } from '../src/data';
import type { Company, DonationOrg, Donations, Gift } from '../src/donation';
import rawDonations from '../src/donations.json';
import { mount } from '../src/mount';
import type { Report, Reports } from '../src/party';
import rawPolitical from '../src/political.json';
import rawReports from '../src/reports.json';
import { partyAddress } from '../src/route';
import { isBigChange } from '../src/rules';
import raw from '../src/screen.json';
import { donationsOf, group, num, report, reportsOf, screenOf } from './make';

const [YES, UNSURE, ALONE, NONE] = ANSWERS;
const SUMS = [
  '総括表の中の足し算',
  '支出の表の中の足し算',
  '事業収入の表の中の足し算',
  '政党交付金と総務省の公表額',
  '収入の内訳と本年の収入額',
  '使い道の合計と支出総額',
  '2つの表の支出の額',
];
const CARRIED = '前の年からの繰越し';
const good = (): Check[] =>
  [...SUMS, CARRIED].map((name) => ({ name, result: '合う', numbers: [] }));
const withResult = (name: string, result: string, numbers: Check['numbers'] = []) =>
  good().map((c) => (c.name === name ? { name, result, numbers } : c));

const base = (org: string, more: Partial<Group> = {}): Group => ({
  ...group(org, 100, 100),
  checks: good(),
  ...more,
});
type Data = { political?: Donations; companies?: Donations; reports?: Report[] };
function judge(groups: Group[], data: Data = {}, year = 'R7') {
  const screen = screenOf(groups);
  const none = donationsOf(screen);
  const party = groups[0]?.party ?? '';
  const reports = reportsOf(screen, data.reports);
  const [companies, political] = [data.companies ?? none, data.political ?? none];
  return concernsOf(screen, reports, companies, political, party, year);
}
function only(all: Concern[], title: string): Concern {
  const found = all.filter((c) => c.title.includes(title));
  if (found.length !== 1 || !found[0]) throw new Error(`${title} が${found.length}件`);
  return found[0];
}
const hrefs = (c: Concern) => c.facts.flatMap((f) => f.links.map((x) => x.href));

function open(groups: Group[], data: Data = {}, year = 'R7', party = groups[0]?.party ?? '') {
  const screen = screenOf(groups);
  const none = donationsOf(screen);
  history.replaceState(null, '', partyAddress(year, party));
  const root = document.createElement('main');
  document.body.replaceChildren(root);
  const reports = reportsOf(screen, data.reports);
  mount(root, screen, reports, data.companies ?? none, data.political ?? none);
  const section = root.querySelector<HTMLElement>('section[aria-label="「要確認」のチェック"]');
  const button = root.querySelector<HTMLElement>('.jump button');
  if (!section || !button) throw new Error('一覧が無い');
  return { root, section, button, top: root.querySelector('.jump')?.textContent ?? '' };
}
const heads = (section: HTMLElement) =>
  [...section.querySelectorAll('h3')].map((e) => e.textContent);

describe('チェック1：数字の合計', () => {
  const numbers = [
    { year: 'R7', item: '支出総額', ...num(100, 2) },
    { year: 'R7', item: '合計', ...num(99, 9), status: '確認済み' },
  ];

  test('食い違うと、理由・比べた数字・確認の状態・PDF のページが画面に出る', () => {
    const { section } = open([
      base('甲党', { checks: withResult('2つの表の支出の額', '合わない', numbers) }),
    ]);
    const part = section.querySelector('.answer');
    expect(part?.querySelector('h3')?.textContent).toBe('要確認：1件');
    expect(part?.querySelector('h4')?.textContent).toBe('政党本部（甲党）');
    expect(part?.querySelector('p:not(.note)')?.textContent).toContain('比べた数字が合いません');
    expect([...(part?.querySelectorAll('li li') ?? [])].map((e) => e.textContent)).toEqual([
      '令和7年分（2025年） 支出総額：100円（未確認） PDF 2ページ',
      '令和7年分（2025年） 合計：99円（確認済み） PDF 9ページ',
    ]);
    expect(part?.querySelector('a')?.getAttribute('href')).toBe(
      'https://www.soumu.go.jp/a.pdf#page=2',
    );
  });

  test.each<[string, Answer]>([
    ['合わない', YES],
    ['合う', NONE],
    ['計算できない', UNSURE],
    ['残りを引き算で出しているので、必ず合う。確かめたことにはならない', ALONE],
    ['支出の表が無いので、確かめていない（総括表の支出は0円）', ALONE],
    ['総務省の交付先の一覧に無いので、比べていない', ALONE],
    ['事業収入のページが無い', ALONE],
    ['事業収入のページがあるか分からない', UNSURE],
    ['合うかもしれない', UNSURE],
    ['', UNSURE],
  ])('結果が「%s」なら「%s」', (result, answer) => {
    const all = judge([base('甲党', { checks: withResult('総括表の中の足し算', result) })]);
    expect(only(all, '総括表の中の足し算').answer).toBe(answer);
  });

  test('検算が1つ消えても、増えても、だまって捨てない', () => {
    const before = judge([base('甲党')]).length;
    for (const name of SUMS) {
      const lost = judge([base('甲党', { checks: good().filter((c) => c.name !== name) })]);
      expect(only(lost, name).answer).toBe(UNSURE);
      expect(lost).toHaveLength(before);
    }
    const more = [...good(), { name: '新しい検算', result: '合わない', numbers: [] }];
    expect(only(judge([base('甲党', { checks: more })]), '新しい検算').answer).toBe(YES);
  });

  test('本物のデータに、知らない結果の言葉は無い', () => {
    const { groups } = raw as Screen;
    const all = groups.flatMap((g) => judge([g], { reports: ownReports(g) }, g.year));
    expect(all.filter((c) => c.reason.includes('知らない言葉')).length).toBe(0);
    expect(all.filter((c) => c.reason.includes('データにありません')).length).toBe(0);
  });
});
const ownReports = (g: Group) => [report(g.year, g.party, '収支報告書', g.role, g.org)];

describe('チェック2：繰越しのつながり', () => {
  const numbers = [
    { year: 'R6', item: '翌年への繰越額', ...num(50, 3) },
    { year: 'R7', item: '前年からの繰越額', ...num(51, 4) },
  ];

  test('1円違いで「要確認」になり、2つの年の PDF へ行ける。チェック1には入れない', () => {
    const all = judge([base('甲党', { checks: withResult(CARRIED, '合わない', numbers) })]);
    expect(all.filter((c) => c.answer === YES).map((c) => c.title)).toEqual(['繰越しのつながり']);
    const found = only(all, '繰越しのつながり');
    expect(hrefs(found).map((x) => x.split('=')[1])).toEqual(['3', '4']);
    expect(found.facts[0]?.label).toContain('令和6年分');
    expect(all.filter((c) => c.title.includes(CARRIED))).toEqual([]);
  });

  test.each<[string, Answer]>([
    ['前の年の数字がこのアプリに無いので、比べていない', ALONE],
    ['計算できない', UNSURE],
    ['合う', NONE],
  ])('%s', (result, answer) => {
    const all = judge([base('甲党', { checks: withResult(CARRIED, result) })]);
    expect(only(all, '繰越しのつながり').answer).toBe(answer);
  });

  test('結果がデータに無ければ「判定できない」', () => {
    const all = judge([base('甲党', { checks: good().filter((c) => c.name !== CARRIED) })]);
    expect(only(all, '繰越しのつながり').answer).toBe(UNSURE);
  });
});

describe('チェック3：大きな増減', () => {
  const OKU = 100_000_000;
  test.each<[number, number, boolean]>([
    [2 * OKU, 3 * OKU, true],
    [3 * OKU, 2 * OKU, true],
    [2 * OKU, 3 * OKU - 1, false],
    [10 * OKU, 14 * OKU, false],
    [14 * OKU, 10 * OKU, false],
    [OKU / 10, OKU, false],
    [0, OKU, true],
    [OKU, 0, true],
    [0, OKU - 1, false],
    [0, 0, false],
    // 小数で割ると境目がずれる大きさ
    [200_000_001, 300_000_001, false],
    [200_000_001, 300_000_002, true],
  ])('%i → %i', (before, now, big) => {
    expect(isBigChange(before, now)).toBe(big);
    const past = base('甲党', { year: 'R6', income: num(before, 7) });
    const found = only(
      judge([base('甲党', { income: num(now, 8) }), past]),
      '大きな増減：本年の収入',
    );
    expect(found.answer).toBe(big ? YES : NONE);
    expect(found.reason).not.toContain('倍');
    expect(hrefs(found).map((x) => x.split('=')[1])).toEqual(['7', '8']);
  });

  test.each<[number | string, number | string]>([
    ['読めない', 5 * OKU],
    [5 * OKU, '空欄'],
    ['不明', '不明'],
    [-1, 5 * OKU],
    [5 * OKU, -1],
  ])('%s → %s は「判定できない」', (before, now) => {
    const past = base('甲党', { year: 'R6', expense: num(before) });
    const found = only(judge([base('甲党', { expense: num(now) }), past]), '大きな増減：支出');
    expect(found.answer).toBe(UNSURE);
  });

  test('増えたか減ったかと差が書かれ、わけは分からないと書く', () => {
    const past = base('甲党', { year: 'R6', next: num(3 * OKU) });
    const found = only(judge([base('甲党', { next: num(OKU) }), past]), '次の年への繰越し');
    expect(found.reason).toContain('前の年より200,000,000円減りました');
    expect(found.reason).toContain('わけはこの数字からは分かりません');
  });

  test('前の年が無い・別の団体しか無いときは「比べられない」', () => {
    const other = base('甲党', { year: 'R6', org: '別の団体', role: '政治資金団体' });
    const older = base('甲党', { year: 'R5' });
    for (const groups of [[base('甲党')], [base('甲党'), other], [base('甲党'), older]]) {
      const all = judge(groups).filter((c) => c.title.startsWith('大きな増減'));
      expect(all.map((c) => c.answer)).toEqual([ALONE, ALONE, ALONE]);
    }
  });
});

const gift = (amount: number | null, page = 8): Gift => ({
  ...{ amount, part: 1, page, method: 'ソフト', status: '未確認', date: '7-12-1' },
});
const giver = (name: string | null, amounts: (number | null)[], more: Partial<Company> = {}) => ({
  ...{ name, names: [], status: '未確認', similar: [], apart: false },
  gifts: amounts.map((a) => gift(a)),
  ...more,
});

describe.each(['会社・団体の寄附', '政治団体からの寄附'])(
  'チェック4：明細と集計表（%s）',
  (item) => {
    const at = item === '会社・団体の寄附' ? 1 : 2;
    const receiving = (total: number | string, year = 'R7') => {
      const sources = [0, 0, 0, 0, 0, 0, 0].map((x, i) => (i === at ? total : x));
      return { ...group('甲党', 100, 100, undefined, year, sources), checks: good() };
    };
    const check = (data: Partial<DonationOrg>, whole: number | string = 5, year = 'R7') => {
      const g = receiving(whole, year);
      const own = donationsOf(screenOf([g]), [{ org: '甲党', total: 5, pages: 3, ...data }]);
      const all = judge([g], at === 1 ? { companies: own } : { political: own }, year);
      return only(all, `明細と集計表：${item}`);
    };
    const companies = [giver('甲組合', [5])];

    test('合えば「見つからなかった」', () => {
      expect(check({ companies }).answer).toBe(NONE);
    });

    test('合わなければ「要確認」で、総括表のページと、合わない明細のページへ行ける', () => {
      const off = [{ part: 1, page: 77 }];
      const found = check({ companies, result: '合わない', off });
      expect(found.answer).toBe(YES);
      expect(hrefs(found)).toEqual([
        'https://www.soumu.go.jp/a.pdf#page=2',
        'https://www.soumu.go.jp/R7-1.pdf#page=77',
      ]);
    });

    test('総括表だけが直されて、明細の「合う」が古いときも「要確認」', () => {
      expect(check({ companies }, 6).answer).toBe(YES);
    });

    test('読めていないページ・種類の分からないページがあれば「判定できない」', () => {
      const unread = [{ part: 1, page: 78 }];
      const found = check({ companies, unread, result: '計算できない' }, 9);
      expect(found.answer).toBe(UNSURE);
      expect(hrefs(found)).toContain('https://www.soumu.go.jp/R7-1.pdf#page=78');
      expect(check({ companies, unsorted: 1, result: '計算できない' }).answer).toBe(UNSURE);
      // 結果の言葉が「合う」でも、欠けがあれば「見つからなかった」にしない
      expect(check({ companies, unread }).answer).toBe(UNSURE);
      expect(check({ companies, unsorted: 1 }).answer).toBe(UNSURE);
    });

    test('読めていないページがあっても、読めた分の食い違いは隠さない', () => {
      const unread = [{ part: 1, page: 78 }];
      const found = check({ companies, unread, result: '合わない' });
      expect(found.answer).toBe(YES);
      expect(found.reason).toContain('読めていないページ');
      // 読めた分だけで、総括表の額を超えている
      expect(check({ companies, unread, result: '計算できない' }, 4).answer).toBe(YES);
    });

    test('1ページも読めていないとき・総括表の額が分からないときは「判定できない」', () => {
      const unread = [1, 2, 3].map((page) => ({ part: 1, page }));
      const found = check({ unread, result: '計算できない' });
      expect(found.answer).toBe(UNSURE);
      expect(found.facts.map((f) => f.label)).not.toContain('読めた明細を足した額');
      expect(check({ companies }, '読めない').answer).toBe(UNSURE);
    });

    test.each<[(number | null)[], string]>([
      [[null, null], '読めない（うち読めない金額 2件）'],
      [[4, null], '4円（うち読めない金額 1件）'],
    ])('金額が読めない行があれば、足した額にそう書く：%s', (amounts, value) => {
      const lost = [giver('甲の会', amounts)];
      const found = check({ companies: lost, result: '計算できない' }, 9);
      expect(found.facts.find((f) => f.label === '読めた明細を足した額')?.value).toBe(value);
    });

    test('2つの額が同じで「合わない」ときは、額が合わないと書かない', () => {
      const differ = '総括表の額が合いません';
      const same = check({ companies, result: '合わない' });
      expect(same.answer).toBe(YES);
      expect(same.reason).toContain('2つの額は同じですが');
      expect(same.reason).not.toContain(differ);
      const other = check({ companies, result: '合わない' }, 9);
      expect(other.reason).toContain(differ);
      expect(other.reason).not.toContain('2つの額は同じ');
    });

    test('明細を読んでいない年と、0円でページも無い団体は「比べられない」', () => {
      expect(check({}, 5, 'R6').answer).toBe(ALONE);
      expect(check({ total: 0, pages: 0 }, 0).answer).toBe(ALONE);
      expect(check({ total: 0, pages: 0, result: '計算できない' }, 0).answer).toBe(UNSURE);
    });
  },
);

describe('チェック6：本部と政治資金団体の突き合わせ', () => {
  const FUND = '甲の会協会';
  const given = (n: number | string) => [0, 0, 0, 0, 0, n, 0];
  /** 政治資金団体が out を出し、本部が data の行を受けた */
  function pair(out: number | string, data: Partial<DonationOrg>, year = 'R7') {
    const main = { ...group('甲党', 100, 0, given(0), year), checks: good() };
    const whole = data.total ?? 0;
    main.sources = main.sources.map((s, i) => (i === 2 ? { ...s, ...num(whole, 6) } : s));
    const fund: Group = {
      ...group('甲党', 100, out, given(out), year),
      ...{ org: FUND, role: '政治資金団体', checks: good() },
    };
    const paper: Report = {
      ...report(year, '甲党', '収支報告書', '政治資金団体', FUND),
      ...{ transfers: [{ part: 1, page: 31 }], activities: [{ part: 1, page: 32 }] },
    };
    const pages = data.companies || data.others || data.unnamed ? 1 : 0;
    const groups = [main, fund];
    const political = donationsOf(screenOf(groups), [{ org: '甲党', pages, ...data }]);
    return { groups, data: { political, reports: [paper] } };
  }
  const check = (out: number | string, data: Partial<DonationOrg>, year = 'R7') => {
    const made = pair(out, data, year);
    return only(judge(made.groups, made.data, year), '政治資金団体から政党本部へ');
  };
  const rows = (...companies: Company[]) => ({
    companies,
    total: companies.flatMap((c) => c.gifts).reduce((all, g) => all + (g.amount ?? 0), 0),
  });

  test('受けた側が多ければ「要確認」。1円でも', () => {
    const found = check(9, rows(giver(FUND, [4, 6])));
    expect(found.answer).toBe(YES);
    expect(found.reason).toContain('受けた側のほうが1円多く');
  });

  test('同じ額なら「見つからなかった」。行き先は読んでいないと書く', () => {
    const found = check(10, rows(giver(FUND, [4, 6]), giver('ほかの連盟', [3])));
    expect(found.answer).toBe(NONE);
    expect(found.reason).toContain('行き先は、読んでいません');
  });

  test('出した側が多ければ「判定できない」で、差と、3つの所の PDF へ行ける', () => {
    const found = check(12, rows(giver(FUND, [4, 6])));
    expect(found.answer).toBe(UNSURE);
    expect(found.reason).toContain('出した側のほうが2円多い');
    expect(found.reason).toContain('別の相手への分かもしれません');
    expect(hrefs(found)).toEqual([
      'https://www.soumu.go.jp/a.pdf#page=9',
      'https://www.soumu.go.jp/R7-1.pdf#page=31',
      'https://www.soumu.go.jp/R7-1.pdf#page=32',
      'https://www.soumu.go.jp/R7-1.pdf#page=8',
    ]);
  });

  test('空白と全角・半角の違いは同じ名前。人がまとめた名前の行も入れる', () => {
    expect(check(5, rows(giver('甲の会 協会', [5]))).answer).toBe(NONE);
    expect(check(5, rows(giver('ほかの名前', [5], { names: [FUND] }))).answer).toBe(NONE);
    // 全角の英字・数字、半角のカタカナ
    const { groups, data } = pair(5, rows(giver('ＡＢ１ｶﾞ会', [5])));
    const renamed = groups.map((g) => (g.org === FUND ? { ...g, org: 'AB1ガ会' } : g));
    const reports = data.reports.map((r) => ({ ...r, org: 'AB1ガ会' }));
    const political = donationsOf(screenOf(renamed), data.political.orgs.slice(0, 1));
    const found = judge(renamed, { political, reports });
    expect(only(found, '政治資金団体から政党本部へ').answer).toBe(NONE);
    const other = check(5, rows(giver('ほかの名前', [5])));
    expect(other.answer).toBe(UNSURE);
    expect(other.reason).toContain('同じ名前の行はありません');
  });

  test.each<[string, Partial<DonationOrg>]>([
    ['1字だけ違う名前', rows(giver('甲の会協曾', [5]))],
    ['1字だけ違う名前', rows(giver('甲の会協', [5]))],
    ['1字だけ違う名前', rows(giver('ほかの名前', [5], { names: ['甲の会協曾'] }))],
    ['名前を伏せている行', rows(giver(null, [5]))],
    ['名前が読めない行', { unnamed: [gift(5)], total: 5 }],
    ['その他の寄附（名前が載っていない分）', { others: [gift(5)], total: 5 }],
  ])('%s は足さずに、件数と額を別に出す。出した側と同じ額でも「判定できない」', (label, data) => {
    const found = check(5, data);
    expect(found.answer).toBe(UNSURE);
    const fact = found.facts.find((f) => f.label.endsWith(label));
    expect([fact?.label, fact?.value]).toEqual([`相手の分かもしれない額：${label}`, '1件 5円']);
    expect(fact?.links).toHaveLength(1);
  });

  test('団体の名前ではないと人が確かめた行と、別の団体と人が決めた行は、相手の分に数えない', () => {
    const labels = (data: Partial<DonationOrg>) =>
      check(9, data).facts.filter((f) => f.label.startsWith('相手の分')).length;
    expect(labels(rows(giver(null, [5], { status: '確認済み' })))).toBe(0);
    expect(labels({ others: [gift(0)] })).toBe(0);
    expect(labels({ others: [gift(null)] })).toBe(1);
    const near = giver('甲の会協曾', [5]);
    expect(labels(rows(giver(FUND, [4]), near))).toBe(0);
    expect(labels(rows(giver(FUND, [4], { similar: ['甲の会協曾'] }), near))).toBe(1);
    // 人がまとめた名前のほうが1字違いで、似た名前には残した名前が載っているとき
    const joined = giver('ほかの名前', [5], { names: ['甲の会協曾'] });
    expect(labels(rows(giver(FUND, [4], { similar: ['ほかの名前'] }), joined))).toBe(1);
    expect(labels(rows(giver(FUND, [4], { similar: ['甲の会協曾'] }), joined))).toBe(1);
    expect(labels(rows(giver(FUND, [4]), joined))).toBe(0);
  });

  test('読めない金額・読めていないページがあれば、同じ額でも「見つからなかった」と言わない', () => {
    expect(check(5, rows(giver(FUND, [5, null]))).answer).toBe(UNSURE);
    const unread = [{ part: 1, page: 9 }];
    const lost = { ...rows(giver(FUND, [5])), pages: 2, unread, result: '計算できない' };
    expect(check(5, lost).answer).toBe(UNSURE);
    expect(check(5, { ...rows(giver(FUND, [5])), result: '合わない' }).answer).toBe(UNSURE);
    // 読めた分だけで超えていれば「要確認」
    expect(check(4, rows(giver(FUND, [5, null]))).answer).toBe(YES);
    expect(check(4, lost).answer).toBe(YES);
  });

  test.each<[(number | null)[], string]>([
    [[4, 1], '2件 5円'],
    [[4, null], '2件 4円（うち読めない金額 1件）'],
    [[null], '1件（うち読めない金額 1件）'],
  ])('件数は、読めない金額の行も入れた全部の数：%s', (amounts, value) => {
    const found = check(9, rows(giver(FUND, amounts)));
    expect(found.facts.find((f) => f.label.endsWith('同じ名前の行'))?.value).toBe(value);
  });

  test('受けた側が読めていなければ、「行はありません」と言い切らず、読めていないページを出す', () => {
    const unread = [{ part: 1, page: 9 }];
    const row = (data: Partial<DonationOrg>) => {
      const found = check(5, { ...data, unread, result: '計算できない' });
      expect(found.answer).toBe(UNSURE);
      expect(hrefs(found)).toContain('https://www.soumu.go.jp/R7-1.pdf#page=9');
      return [found.facts.find((f) => f.label.endsWith('同じ名前の行'))?.value, found.reason];
    };
    const [none, all] = row({ pages: 1, total: 5 });
    expect(none).toBe('まだ読めていない');
    expect(all).toContain('まだ1ページも読めていません');
    expect(all).not.toContain('行はありません');
    const [some, part] = row({ ...rows(giver('ほかの連盟', [3])), pages: 2 });
    expect(some).toBe('読めた分では0件');
    expect(part).toContain('読めた分に、出した側と同じ名前の行はありません');
    expect(part).toContain('読めていないページ');
    const [found, less] = row({ ...rows(giver(FUND, [4])), pages: 2 });
    expect(found).toBe('1件 4円');
    expect(less).toContain('読めていないページ');
    const over = check(3, { ...rows(giver(FUND, [4])), pages: 2, unread });
    expect(over.reason).toContain('読めていないページ');
  });

  test('同じ名前の行の金額が読めなければ、差をそのまま言い切らない', () => {
    const reason = (...amounts: (number | null)[]) => check(9, rows(giver(FUND, amounts))).reason;
    expect(reason(null)).toContain('金額が1つも読めません');
    expect(reason(null)).not.toContain('多いです');
    expect(reason(4, null)).toContain('5円多いです');
    expect(reason(4, null)).toContain('読めない金額が1件あるので、差はその分かもしれません');
    expect(reason(4)).not.toContain('読め');
    expect(check(9, {}).reason).not.toContain('金額が1つも');
  });

  test('行き先のページが見つからない報告書では、そのページを見るようには書かない', () => {
    const made = pair(9, rows(giver(FUND, [5])));
    const reports = made.data.reports.map((r) => ({ ...r, transfers: [], activities: [] }));
    const found = only(judge(made.groups, { ...made.data, reports }), '政治資金団体から政党本部へ');
    expect(found.answer).toBe(UNSURE);
    expect(found.reason).not.toContain('行き先のページに');
  });

  test('「その他の寄附」しか手がかりが無ければ、そのページではなく行き先のページを案内する', () => {
    const clue = '行がこの相手からかを';
    const same = '同じ額が受けた側の「その他の寄附」に';
    const reason = (data: Partial<DonationOrg>) => check(5, data).reason;
    const only = reason({ others: [gift(5)], total: 5 });
    expect(only).toContain(same);
    expect(only).toContain('行き先のページに');
    expect(only).not.toContain(clue);
    expect(reason({ others: [gift(3)], total: 3 })).not.toContain(same);
    expect(reason({ ...rows(giver(FUND, [2])), others: [gift(3)] })).toContain(same);
    const hidden = reason(rows(giver(null, [3])));
    expect(hidden).toContain(clue);
    expect(hidden).toContain('行き先のページに');
  });

  test('同じ額でも、だれからか決まっていない寄附が残っていれば、理由に件数を書く', () => {
    const found = check(10, rows(giver(FUND, [4, 6]), giver(null, [3, 0])));
    expect(found.answer).toBe(NONE);
    expect(found.reason).toContain('だれからか決まっていない寄附が1件');
    expect(check(10, rows(giver(FUND, [4, 6]))).reason).not.toContain('決まっていない');
  });

  test('出した側の額が分からなければ「判定できない」', () => {
    expect(check('読めない', rows(giver(FUND, [5]))).answer).toBe(UNSURE);
    expect(check('空欄', {}).answer).toBe(UNSURE);
  });

  test('どちらも0円と、明細を読んでいない年は「比べられない」', () => {
    expect(check(0, {}).answer).toBe(ALONE);
    expect(check(0, rows(giver('ほかの連盟', [3]))).answer).toBe(ALONE);
    expect(check(0, { others: [gift(0)] }).answer).toBe(ALONE);
    expect(check(0, { others: [gift(3)], total: 3 }).answer).toBe(UNSURE);
    expect(check(5, { total: 5 }, 'R6').answer).toBe(ALONE);
  });

  test('本部から政治資金団体への向きは、別に出る', () => {
    const made = pair(5, rows(giver(FUND, [5])));
    const all = judge(made.groups, made.data);
    expect(only(all, '政治資金団体から政党本部へ').answer).toBe(NONE);
    expect(only(all, '政党本部から政治資金団体へ').answer).toBe(ALONE);
  });

  test('政治資金団体が無い党・その年だけ無い党では、無いと分かる', () => {
    const [main, fund] = pair(5, {}).groups;
    if (!main || !fund) throw new Error('団体が無い');
    expect(only(judge([main]), '突き合わせ')).toMatchObject({
      answer: ALONE,
      reason: 'この党の政治資金団体は、どの年の一覧にもありません。',
    });
    const past = judge([main, { ...fund, year: 'R6' }]);
    expect(only(past, '突き合わせ').reason).toContain('この年の一覧にありません');
    expect(only(judge([fund]), '突き合わせ').reason).toContain('この党の政党本部は');
  });

  test('名前の確認が進むと答えが変わり、取り消すと戻る', () => {
    const before = rows(giver(FUND, [4]), giver(null, [6]));
    const after = rows(giver(FUND, [4, 6], { status: '確認済み' }));
    expect(check(10, before).answer).toBe(UNSURE);
    expect(check(10, after).answer).toBe(NONE);
    expect(check(10, before).answer).toBe(UNSURE);
  });

  test('画面に、伏せた行の名前のかわりに件数だけが出る', () => {
    const hidden = giver(null, [5], { names: ['伏せた見本'], similar: ['似た見本'] });
    const made = pair(9, rows(hidden, giver('甲の会協曾', [1])));
    const { section } = open(made.groups, made.data);
    expect(section.textContent).not.toMatch(/見本|協曾/);
    expect(section.textContent).toContain('相手の分かもしれない額：名前を伏せている行：1件 5円');
  });
});

test.each([
  ['甲乙丙', '甲乙丙', false],
  ['甲乙丙', '甲丁丙', true],
  ['甲乙丙', '甲乙', true],
  ['甲乙', '丙甲乙', true],
  ['甲乙丙', '甲丙乙', false],
  ['甲乙丙', '甲', false],
  ['甲甲', '甲甲甲', true],
  ['𠮷乙', '吉乙', true],
])('1字違い：%s と %s', (a, b, near) => {
  expect([oneOff(a, b), oneOff(b, a)]).toEqual([near, near]);
});

describe('一覧の枠', () => {
  const numbersIn = (texts: (string | null)[]) =>
    texts.map((t) => Number(t?.match(/(\d+)件/)?.[1]));

  test('4つの答えが別の見出しと数で出て、足すと全部の数になる', () => {
    const { section } = open([base('甲党', { checks: withResult(CARRIED, '合わない') })]);
    expect(heads(section).map((t) => t?.split('：')[0])).toEqual([...ANSWERS]);
    const parts = numbersIn(heads(section));
    const whole = Number(section.textContent?.match(/全部で(\d+)件/)?.[1]);
    expect(parts.reduce((a, b) => a + b, 0)).toBe(whole);
    expect(section.querySelectorAll('.concerns > li')).toHaveLength(whole);
  });

  test('「要確認」が0件でも「問題なし」と言わず、確かめきれていない数を出す', () => {
    const { section, top } = open([base('甲党')]);
    const [found, unsure, alone] = numbersIn(heads(section));
    expect(found).toBe(0);
    expect(top).toContain('この比べ方では見つかりませんでした');
    expect(top).toContain(`確かめきれていないものが${(unsure ?? 0) + (alone ?? 0)}件あります`);
    expect(section.textContent).not.toMatch(/問題な|問題は|正しいです/);
    expect(section.textContent).toContain('正しいと確かめたわけではありません');
    expect(section.textContent).toContain(
      '1つの読み違いが、いくつものチェックに出ることがあります',
    );
    expect(section.textContent).toContain('差が1億円以上で、大きいほうの額が小さいほうの1.5倍以上');
    expect(section.textContent).toContain('会社の寄附の上限を超えていないかは、まだ調べていません');
  });

  test('同じ団体の分はひとまとまりで、別の団体とは混ざらない', () => {
    const checks = SUMS.map((name) => ({ name, result: '合わない', numbers: [] }));
    const fund = base('甲党', { org: '甲の会', role: '政治資金団体', checks });
    const { section } = open([base('甲党', { checks }), fund]);
    const part = section.querySelector('.answer');
    expect([...(part?.querySelectorAll('h4') ?? [])].map((e) => e.textContent)).toEqual([
      '政党本部（甲党）',
      '政治資金団体（甲の会）',
    ]);
    expect(part?.querySelectorAll('.org:first-of-type .concerns > li')).toHaveLength(7);
  });

  test('ボタンを押すと、番地を変えずに一覧の見出しへ移る', () => {
    const { button, section } = open([base('甲党')]);
    const [address, steps] = [location.href, history.length];
    button.click();
    expect(document.activeElement).toBe(section.querySelector('h2'));
    expect([location.href, history.length]).toEqual([address, steps]);
  });

  test('年を替えると、その年の分だけになる', () => {
    const past = base('甲党', { year: 'R6', checks: withResult(CARRIED, '合わない') });
    expect(heads(open([base('甲党'), past]).section)[0]).toBe('要確認：0件');
    expect(heads(open([base('甲党'), past], {}, 'R6').section)[0]).toBe('要確認：1件');
  });

  test('報告書が無い年でも開き、チェックしたように見えない', () => {
    const { section, top } = open([base('甲党')], {}, 'R6');
    expect(top).toContain('チェックしていません');
    expect(heads(section)).toEqual([]);
    expect(section.textContent).not.toMatch(/\d件/);
  });

  test('党や団体の名前を替えても、答えは同じ', () => {
    const answers = (name: string) => {
      const g = base(name, { checks: withResult(CARRIED, '合わない') });
      return judge([g]).map((c) => c.answer);
    };
    expect(answers('自由民主党')).toEqual(answers('甲党'));
  });
});

describe('本物のデータ', () => {
  const [screen, reports, companies, political]: [Screen, Reports, Donations, Donations] = [
    ...([raw, rawReports, rawDonations, rawPolitical] as const),
  ];
  test('39通りの党と年で、どの答えにも理由があり、数字のある答えにはリンクがある', () => {
    let count = 0;
    for (const year of screen.years) {
      for (const party of reports.parties) {
        const all = concernsOf(screen, reports, companies, political, party, year);
        const groups = screen.groups.filter((g) => g.party === party && g.year === year);
        // 団体ごとに13（合計7・繰越し1・増減3・明細2）と、突き合わせ1か2
        expect(all).toHaveLength(groups.length * 13 + groups.length);
        expect(all.filter((c) => c.reason === '').length).toBe(0);
        expect(all.filter((c) => c.answer === YES && hrefs(c).length === 0).length).toBe(0);
        count += 1;
      }
    }
    expect(count).toBe(39);
  });
});
