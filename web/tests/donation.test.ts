// @vitest-environment jsdom
import { describe, expect, test } from 'vitest';
import { type Group, type Screen, yen } from '../src/data';
import type { Company, DonationOrg, Donations, Gift } from '../src/donation';
import rawDonations from '../src/donations.json';
import { mount } from '../src/mount';
import type { Reports } from '../src/party';
import rawReports from '../src/reports.json';
import { partyAddress } from '../src/route';
import raw from '../src/screen.json';
import { donationsOf, group, report, reportsOf, screenOf } from './make';

const real: Screen = raw;
const realReports: Reports = rawReports;
const realDonations: Donations = rawDonations;
const TITLE = '会社・団体の寄附';

function open(screen: Screen, reports: Reports, donations: Donations, party: string, year = 'R7') {
  history.replaceState(null, '', partyAddress(year, party));
  const root = document.createElement('main');
  document.body.replaceChildren(root);
  mount(root, screen, reports, donations, donationsOf(screen), []);
  const section = root.querySelector<HTMLElement>(`section[aria-label="${TITLE}"]`);
  if (!section) throw new Error('区切りが無い');
  const all = (selector: string) => [...section.querySelectorAll<HTMLElement>(selector)];
  return {
    root,
    section,
    all,
    text: (selector: string) => all(selector).map((e) => e.textContent),
  };
}

const gift = (amount: number | null, more: Partial<Gift> = {}): Gift => ({
  amount,
  part: 1,
  page: 8,
  method: 'ソフト',
  status: '未確認',
  date: '7-12-1',
  ...more,
});
const company = (name: string | null, amounts: (number | null)[], more: Partial<Company> = {}) => ({
  name,
  names: [],
  status: '未確認',
  similar: [],
  apart: false,
  gifts: amounts.map((a) => gift(a)),
  ...more,
});

/** 総括表の、会社・団体の寄附が total の団体 */
const giving = (total: number, org = '甲党', year = 'R7'): Group =>
  group(org, total, 0, undefined, year, [0, total, 0, 0, 0, 0, 0]);

function show(total: number, data: Partial<DonationOrg>, g = giving(total)) {
  const screen = screenOf([g]);
  const reports = reportsOf(screen, [report('R7', '甲党', undefined, undefined, undefined, 2)]);
  const donations = donationsOf(screen, [{ org: g.org, total, pages: 3, ...data }]);
  return open(screen, reports, donations, '甲党');
}

/** 開いて、中身ができるのを待つ */
async function unfold(details: HTMLElement | undefined) {
  if (!(details instanceof HTMLDetailsElement)) throw new Error('開く所が無い');
  const done = new Promise((resolve) =>
    details.addEventListener('toggle', resolve, { once: true }),
  );
  details.open = true;
  await done;
  return details;
}

describe('一覧', () => {
  test('1行に順位・名前・合計・件数・確認の状態があり、開くと1件ずつの日付・金額・ページが出る', async () => {
    const rows = [gift(300), gift(100, { part: 2, page: 1, date: '' }), gift(null)];
    const page = show(900, {
      companies: [company('甲株式会社', [500]), company('乙組合', [], { gifts: rows })],
      result: '計算できない',
    });
    const row = page.all('.givers > li')[1];
    const parts = ['.rank', '.giver', '.count', '.state'];
    expect(parts.map((x) => row?.querySelector(x)?.textContent)).toEqual([
      '2位',
      '乙組合',
      '3件',
      '名前は未確認',
    ]);
    // 読めない金額があるときは、読めた分だけの合計と分かる
    expect(page.text('.sum')).toEqual(['500円', '400円読めた分の合計（読めない金額 1件）']);
    expect(row?.querySelector('table')).toBeNull();
    const details = await unfold(row?.querySelector('details') ?? undefined);
    const cells = [...details.querySelectorAll('tbody tr')].map((tr) =>
      [...tr.children].map((td) => td.textContent),
    );
    expect(cells).toEqual([
      ['令和7年12月1日', '300円', '未確認', 'ソフト', '1番目の PDF の8ページ'],
      ['読めない', '100円', '未確認', 'ソフト', '2番目の PDF の1ページ'],
      ['令和7年12月1日', '読めない', '未確認', 'ソフト', '1番目の PDF の8ページ'],
    ]);
    const links = [...details.querySelectorAll('a')].map((a) => a.getAttribute('href'));
    expect(links[1]).toBe('https://www.soumu.go.jp/R7-2.pdf#page=1');
    // 閉じて開き直しても、中身は増えない
    details.open = false;
    await new Promise((resolve) => setTimeout(resolve));
    await unfold(details);
    expect(details.querySelectorAll('table')).toHaveLength(1);
  });

  const many = (sizes: number[]) => sizes.map((size, i) => company(`会社${i}`, [size]));

  test('始めは上位30。30番目と同じ額は切らず、ボタンで全部が出て、また戻せる', () => {
    const sizes = [...Array.from({ length: 28 }, (_, i) => 1000 - i), 50, 50, 50, 50, 7, 6];
    const total = sizes.reduce((a, b) => a + b);
    const page = show(total, { companies: many(sizes), result: '合う' });
    expect(page.all('.givers > li')).toHaveLength(32);
    expect(page.text('.rank').slice(27)).toEqual(['28位', '29位', '29位', '29位', '29位']);
    const button = page.all('button.more')[0];
    expect(button?.textContent).toBe('全部の34社を出す（今は上位の32社）');
    expect(button?.getAttribute('aria-expanded')).toBe('false');
    button?.click();
    expect(page.text('.rank').slice(31)).toEqual(['29位', '33位', '34位']);
    expect(document.activeElement).toBe(page.all('.givers summary')[32]);
    expect(button?.textContent).toBe('上位の32社だけにする');
    expect(button?.getAttribute('aria-expanded')).toBe('true');
    button?.click();
    expect(page.all('.givers > li')).toHaveLength(32);
  });

  test.each([1, 29, 30])('%i社なら、ボタンは無い', (count) => {
    const page = show(count, { companies: many(Array(count).fill(1)), result: '合う' });
    expect(page.all('.givers > li')).toHaveLength(count);
    expect(page.all('button')).toEqual([]);
  });

  test('似た名前・離れた所・確かめ中の名前には、理由が出る', async () => {
    const page = show(6, {
      companies: [
        company('甲乙組合', [3], { similar: ['甲己組合'] }),
        company('丙組合', [2], { apart: true }),
        company(null, [1]),
      ],
      result: '合う',
    });
    expect(page.text('.giver')).toEqual([
      '甲乙組合 似た名前がある',
      '丙組合 離れた所にも出る',
      '団体の名前か確かめ中',
    ]);
    const notes = [];
    for (const details of page.all('.givers details')) {
      notes.push((await unfold(details)).querySelector('p')?.textContent);
    }
    expect(notes[0]).toContain('甲己組合');
    expect(notes[1]).toContain('離れた所');
    expect(notes[2]).toContain('名前を出していません');
  });

  test('名前に HTML の記号が入っても、文字のまま出る', async () => {
    const name = '<img src=x onerror=alert(1)>&amp;"組合';
    const page = show(1, { companies: [company(name, [1], { similar: [name] })], result: '合う' });
    expect(page.all('.giver')[0]?.textContent).toContain(name);
    expect((await unfold(page.all('.givers details')[0])).textContent).toContain(name);
    expect(page.all('img')).toEqual([]);
  });
});

describe('どこまで確かめたか', () => {
  const checks = (page: ReturnType<typeof show>) => page.text('.checks > li');
  const seen = (count: number, rest: number, more = 0) => [
    ...Array.from({ length: count }, (_, i) =>
      company(`見た${i}`, [100 - i], { status: i % 2 ? '直した' : '確認済み' }),
    ),
    ...Array.from({ length: rest }, (_, i) => company(`まだ${i}`, [50 - i])),
    ...Array.from({ length: more }, (_, i) => company(`下${i}`, [9 - i], { status: '確認済み' })),
  ];

  test.each([
    [seen(0, 3), '名前：まだ人が見ていない（全部が未確認）'],
    [seen(2, 3), '名前：上位2社だけ人が見た。残りの3社は未確認'],
    [seen(2, 3, 1), '名前：上位2社だけ人が見た。ほかに1社も見た。残りの3社は未確認'],
    [seen(0, 3, 1), '名前：人が見たのは1社だけ（1位はまだ）。残りの3社は未確認'],
    [seen(3, 0), '名前：全部の3社を人が見た'],
  ])('名前は、見た会社の数だけを言う', (companies, told) => {
    const page = show(5, { companies, result: '合う' });
    expect(checks(page)).toEqual(['金額：未確認', told, '日付：検算も確認もしていない']);
    expect(page.text('.state').filter((x) => x === '名前は未確認')).toHaveLength(
      companies.filter((c) => c.status === '未確認').length,
    );
  });

  test.each([{ unnamed: [gift(1)] }, { unread: [{ part: 1, page: 9 }] }, { unsorted: 1 }])(
    '名前の分からない寄附が残っていれば、全部とは言わない',
    (more) => {
      const page = show(5, { companies: seen(3, 0), result: '計算できない', ...more });
      expect(checks(page)[1]).toBe('名前：名前の分かる3社を人が見た');
    },
  );

  test('人が見たあとに、「人はまだ見ていません」と書かない', () => {
    const page = show(5, { companies: seen(3, 0), result: '合う' });
    expect(page.section.textContent).toContain('会話で2回');
    expect(page.section.textContent).not.toContain('まだ見ていません');
  });

  const summed = {
    companies: [company('甲組合', [], { gifts: [gift(5, { status: '検算済み' })] })],
    sum: '検算済み',
  };
  const cell = async (page: ReturnType<typeof show>) =>
    (await unfold(page.all('.givers details')[0])).querySelectorAll('tbody td')[2]?.textContent;

  test('金額だけが検算済みになり、名前は未確認のまま', async () => {
    const page = show(5, { ...summed, result: '合う' });
    expect(checks(page)[0]).toContain('金額：検算済み');
    expect(checks(page)[0]).toContain('見比べてはいない');
    expect(checks(page)[1]).toContain('まだ人が見ていない');
    expect(page.section.textContent).not.toContain('確認済み');
    expect(await cell(page)).toBe('検算済み');
  });

  test.each([
    ['総括表の額だけが直された', '合う', giving(6)],
    ['明細が合わない', '合わない', giving(5)],
  ])('作り直していなくても、%sなら「検算済み」と言わない', async (_, result, g) => {
    const page = show(5, { ...summed, result }, g);
    expect(checks(page)[0]).toBe('金額：未確認');
    expect(await cell(page)).toBe('未確認');
    expect(page.section.textContent).not.toContain('検算済み');
  });

  test('まとめた名前と、団体の名前ではないものが分かる', async () => {
    const page = show(8, {
      companies: [
        company('甲乙組合', [5], { names: ['甲己組合'], status: '確認済み' }),
        company(null, [3], { status: '確認済み' }),
      ],
    });
    expect(page.text('.giver')).toEqual(['甲乙組合 まとめた名前がある', '団体の名前ではない']);
    const [first, second] = page.all('.givers details');
    expect((await unfold(first)).textContent).toContain('まとめた名前：甲己組合');
    expect((await unfold(second)).textContent).toContain('団体の名前ではないと人が確かめた');
  });
});

describe('閉じていても見えるもの', () => {
  const companies = [company('甲組合', [5, null])];

  test('その他の寄附・金額が読めない行・読めていないページ・名前が読めない寄附', async () => {
    const page = show(100, {
      companies,
      others: [gift(20, { page: 9 }), gift(null)],
      unnamed: [gift(3), gift(null)],
      unread: [
        { part: 1, page: 4 },
        { part: 2, page: 7 },
      ],
      unsorted: 2,
      result: '計算できない',
    });
    const told = page.text('.starts > li');
    expect(told.slice(0, 5)).toEqual([
      'その他の寄附（名前が載っていない分）：20円 1番目の PDF の9ページ',
      'その他の寄附（名前が載っていない分）：読めない 1番目の PDF の8ページ',
      '金額が読めない行：3件',
      'まだ読めていないページ：2ページ（全部で3ページ）：1番目の PDF の4ページ、2番目の PDF の7ページ',
      '会社・団体の明細かもしれない、種類の分からないページ：2ページ',
    ]);
    expect(told[5]).toBe('名前が読めない寄附：2件 3円');
    const details = await unfold(page.all('.starts details')[0]);
    expect(details.querySelectorAll('tbody tr')).toHaveLength(2);
    expect(page.text('.nothing')).toEqual([
      '一部のページをまだ読めていない。下の一覧は、読めた分だけ',
      '政治資金団体は一覧に無い',
    ]);
  });

  test('0件でも、0件と出る', () => {
    const page = show(5, {
      companies: [company('甲組合', [5])],
      others: [gift(0)],
      result: '合う',
    });
    expect(page.text('.starts > li')).toEqual([
      'その他の寄附（名前が載っていない分）：0円 1番目の PDF の8ページ',
      '金額が読めない行：0件',
      'まだ読めていないページ：0ページ（全部で3ページ）',
    ]);
    expect(page.text('.nothing')).toEqual(['政治資金団体は一覧に無い']);
  });

  test.each([
    ['合う', 5, '差は0円', '1円まで同じ'],
    ['合わない', 7, '総括表の額との差 2円', '数字の食い違い'],
    ['計算できない', 9, '総括表の額との差 4円', 'まだ確かめられません'],
  ])('総括表の額と、足した額と、結果が並ぶ：%s', (result, total, gap, meaning) => {
    const page = show(total, { companies, result });
    expect(page.text('.totals .total')).toEqual([yen(total), '5円', result]);
    expect(page.section.textContent).toContain(gap);
    expect(page.section.textContent).toContain(meaning);
  });

  test('総括表の額だけが直されて、一覧の作り直しを忘れていれば、「合う」と言わない', () => {
    const page = show(5, { companies, result: '合う' }, giving(6));
    expect(page.text('.totals .total')).toEqual(['6円', '5円', '合わない']);
  });
});

const companies = [company('甲組合', [5])];

test('金額が1つも読めない会社には、「読めた分の合計」と出さない', () => {
  const sums = show(5, { companies: [company('甲組合', [5, null]), company('乙組合', [null])] });
  expect(sums.text('.givers .sum')).toEqual(['5円読めた分の合計（読めない金額 1件）', '読めない']);
});

describe('総括表の額が、あとから変わったとき', () => {
  const unknown = (total: number) => {
    const g = giving(total);
    const sources = g.sources.map((s) =>
      s.name === TITLE ? { ...s, value: null, state: '読めない' } : s,
    );
    return { ...g, sources };
  };

  test('読めないページが残る団体の額が直されても、「計算できない」のまま', () => {
    const unread = [{ part: 1, page: 9 }];
    const page = show(5, { companies, unread, result: '計算できない' }, giving(6));
    expect(page.text('.totals .total')).toEqual(['6円', '5円', '計算できない']);
  });

  test('額が読めなければ、「差は0円」とも「合わない」とも言わない', () => {
    const page = show(5, { companies, result: '合う' }, unknown(5));
    expect(page.text('.totals .total')).toEqual(['読めない', '5円', '計算できない']);
    expect(page.section.textContent).toContain('比べられない');
    expect(page.section.textContent).not.toContain('差は0円');
  });

  test.each([
    ['直された', giving(6), '6円', '明細をまだ読めていない。総額だけが分かっている'],
    ['読めない', unknown(0), '読めない', '明細をまだ読めていない'],
  ])('0円だった団体の額が%sなら、「0円」と言わない', (_, g, shown, state) => {
    const page = show(0, { pages: 0, result: '合う' }, g);
    expect(page.section.textContent).not.toContain('総括表で0円');
    expect(page.text('.totals .total')).toEqual([shown, 'まだ読めていない', '計算できない']);
    expect(page.text('.nothing')[0]).toBe(state);
  });
});

test('全部読めていて会社が無い団体は、「読めていない」と言わない', () => {
  const page = show(5, { companies: [], others: [gift(5)], result: '合う' });
  expect(page.text('.nothing')[0]).toBe('名前の分かる寄附が無いので、一覧は無い');
  expect(page.text('.totals .total')).toEqual(['5円', '5円', '合う']);
  const partly = show(5, { companies: [], others: [gift(5)], unread: [{ part: 1, page: 9 }] });
  expect(partly.text('.nothing')[0]).toContain('一部のページをまだ読めていない');
  expect(partly.text('.nothing')[0]).toContain('名前の分かる寄附が無い');
});

test('金額が1つも読めない団体は、足した額を0円と言わない', () => {
  const page = show(9, { unnamed: [gift(null), gift(null)], result: '計算できない' });
  expect(page.text('.totals .total')).toEqual(['9円', '読めない', '計算できない']);
  expect(page.section.textContent).toContain('名前が読めない寄附：2件 読めない');
  expect(page.section.textContent).not.toContain('0円');
  expect(page.section.textContent).not.toContain('総括表の額との差');
});

test('その他の寄附の行が無いとき、全部読めていれば「まだ読めていない」と言わない', () => {
  const first = (data: Partial<DonationOrg>) =>
    show(5, { companies, others: [], ...data }).text('.starts > li')[0];
  expect(first({})).toContain('読んだページに載っていない');
  expect(first({ unread: [{ part: 1, page: 9 }] })).toContain('まだ読めていない');
  expect(first({ unsorted: 1 })).toContain('まだ読めていない');
});

describe('5つの場合が、違って見える', () => {
  const screen = screenOf([giving(0), giving(8, '甲党', 'R6')]);
  const reports = reportsOf(screen);

  test('0円の団体', () => {
    const page = open(screen, reports, donationsOf(screen), '甲党');
    expect(page.text('.nothing')).toEqual([
      '0円。会社・団体からの寄附は、総括表で0円',
      '政治資金団体は一覧に無い',
    ]);
    expect(page.text('.totals .total')).toEqual(['0円', '0円', '合う']);
  });

  test('明細を読めていない団体は、0円に見えない', () => {
    const unread = [{ part: 1, page: 4 }];
    for (const data of [
      { pages: 1, unread },
      { pages: 0, unread: [] },
    ]) {
      const page = show(9, { ...data, result: '計算できない' });
      expect(page.text('.nothing')[0]).toBe('明細をまだ読めていない。総額だけが分かっている');
      expect(page.text('.totals .total')).toEqual(['9円', 'まだ読めていない', '計算できない']);
      expect(page.text('.starts > li')[0]).toContain('まだ読めていない');
      expect(page.text('.starts > li')[1]).toBe('金額が読めない行：まだ分からない');
      expect(page.all('.givers')).toEqual([]);
    }
  });

  test('明細を読んでいない年', () => {
    const page = open(screen, reports, donationsOf(screen), '甲党', 'R6');
    expect(page.text('.nothing')[0]).toBe(
      '明細は令和7年分（2025年）だけ読んでいる。この年は、内訳の総額だけを上で見られる',
    );
    expect(page.all('.totals')).toEqual([]);
  });

  test('報告書が無い年', () => {
    const only = screenOf([giving(8, '甲党', 'R6')]);
    const page = open(only, reportsOf(only), donationsOf(only), '甲党');
    expect(page.text('.nothing')).toEqual([
      'この年の収支報告書は一覧に無い',
      '政治資金団体は一覧に無い',
    ]);
  });

  test('寄附の一覧に団体が無ければ、だまって0円にせず止まる', () => {
    expect(() => open(screen, reports, { years: ['R7'], orgs: [] }, '甲党')).toThrow('寄附の一覧');
  });
});

test('本部と政治資金団体は別の一覧で、足した額は無い', () => {
  const fund = { ...giving(40, '甲協会'), party: '甲党', role: '政治資金団体' };
  const screen = screenOf([giving(7), fund]);
  const donations = donationsOf(screen, [
    { org: '甲党', total: 7, pages: 1, companies: [company('乙組合', [7])] },
    { org: '甲協会', total: 40, pages: 1, companies: [company('乙組合', [40])] },
  ]);
  const page = open(screen, reportsOf(screen), donations, '甲党');
  expect(page.text('h3')).toEqual(['政党本部（甲党）', '政治資金団体（甲協会）']);
  expect(page.text('.givers .sum')).toEqual(['7円', '40円']);
  expect(page.section.textContent).not.toContain('47円');
});

describe('本物のデータ', () => {
  const parties = realDonations.orgs.map((x) => x.party);

  test('どの団体も、行を全部足すと、読めた額になる', () => {
    expect(realDonations.orgs).toHaveLength(15);
    // screen.json の額とは比べない。確認の画面で人が直すと変わるので、違えば画面が「合わない」と出す
    for (const org of realDonations.orgs) {
      if (org.result !== '合う') continue;
      const rows = [...org.others, ...org.unnamed, ...org.companies.flatMap((c) => c.gifts)];
      expect(rows.reduce((total, row) => total + (row.amount ?? 0), 0)).toBe(org.total);
    }
  });

  test('一覧を全部出して全部開いても、リンクは総務省の PDF だけで、言い切る言葉は無い', async () => {
    const pdf = /^https:\/\/www\.soumu\.go\.jp\/[A-Za-z0-9_/-]+\.pdf#page=[1-9]\d*$/;
    for (const party of new Set(parties)) {
      const page = open(real, realReports, realDonations, party);
      for (const button of page.all('button.more')) button.click();
      // 全部を開くと数千の表になるので、10社ごとに見る
      const details = page.all('details').filter((_, i) => i % 10 === 0);
      for (const one of details) await unfold(one);
      const hrefs = page.all('a').map((a) => a.getAttribute('href') ?? '');
      expect(hrefs.filter((href) => !pdf.test(href))).toEqual([]);
      expect(page.section.textContent).not.toMatch(
        /undefined|NaN|null|違反|不正|違法|多すぎ|少なす/,
      );
    }
  }, 60_000);
});
