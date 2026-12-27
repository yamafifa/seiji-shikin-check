// @vitest-environment jsdom
import { describe, expect, test } from 'vitest';
import { type Group, type Screen, yen } from '../src/data';
import type { Company, DonationOrg, Donations } from '../src/donation';
import rawDonations from '../src/donations.json';
import { mount } from '../src/mount';
import type { Reports } from '../src/party';
import rawPolitical from '../src/political.json';
import rawReports from '../src/reports.json';
import { partyAddress } from '../src/route';
import raw from '../src/screen.json';
import { donationsOf, group, report, reportsOf, screenOf } from './make';

const real: Screen = raw;
const realReports: Reports = rawReports;
const realPolitical: Donations = rawPolitical;
const COMPANY = '会社・団体の寄附';
const POLITICAL = '政治団体からの寄附';

function open(
  screen: Screen,
  reports: Reports,
  political: Donations,
  party: string,
  { companies = donationsOf(screen), year = 'R7' } = {},
) {
  history.replaceState(null, '', partyAddress(year, party));
  const root = document.createElement('main');
  document.body.replaceChildren(root);
  mount(root, screen, reports, companies, political, []);
  const one = (title: string) => {
    const section = root.querySelector<HTMLElement>(`section[aria-label="${title}"]`);
    if (!section) throw new Error('区切りが無い');
    const all = (selector: string) => [...section.querySelectorAll<HTMLElement>(selector)];
    return { section, all, text: (selector: string) => all(selector).map((e) => e.textContent) };
  };
  return { root, company: one(COMPANY), political: one(POLITICAL) };
}

const givers = (name: string | null, amounts: number[], more: Partial<Company> = {}): Company => ({
  name,
  names: [],
  status: '未確認',
  similar: [],
  apart: false,
  gifts: amounts.map((amount) => ({
    ...{ amount, part: 1, page: 8, method: 'ソフト', status: '未確認', date: '7-12-1' },
  })),
  ...more,
});

/** 総括表の、会社・団体の寄附が company、政治団体からの寄附が political の団体 */
const giving = (company: number, political: number, year = 'R7'): Group =>
  group('甲党', company + political, 0, undefined, year, [0, company, political, 0, 0, 0, 0]);

function show(total: number, data: Partial<DonationOrg>, company = 0) {
  const screen = screenOf([giving(company, total)]);
  const reports = reportsOf(screen, [report('R7', '甲党', undefined, undefined, undefined, 2)]);
  const political = donationsOf(screen, [{ org: '甲党', total, pages: 3, ...data }]);
  const companies = donationsOf(screen, [
    { org: '甲党', total: company, pages: 1, companies: [givers('甲乙株式会社', [company])] },
  ]);
  return open(screen, reports, political, '甲党', { companies });
}

async function unfold(details: HTMLElement | undefined) {
  if (!(details instanceof HTMLDetailsElement)) throw new Error('開く所が無い');
  const done = new Promise((resolve) =>
    details.addEventListener('toggle', resolve, { once: true }),
  );
  details.open = true;
  await done;
  return details;
}

test('会社・団体とは別の一覧で、額も名前も混ざらず、足した額も無い', () => {
  const page = show(70, { companies: [givers('甲後援会', [70])], result: '合う' }, 8);
  expect(page.political.text('.giver')).toEqual(['甲後援会']);
  expect(page.political.text('.totals .total')).toEqual(['70円', '70円', '合う']);
  expect(page.company.text('.giver')).toEqual(['甲乙株式会社']);
  expect(page.company.text('.totals .total')).toEqual(['8円', '8円', '合う']);
  expect(page.political.section.textContent).not.toContain('78円');
  expect(page.company.section.textContent).not.toContain('78円');
});

test('開くと1件ずつの日付・金額・出典が出て、確かめていないと分かる', async () => {
  const page = show(70, { companies: [givers('甲後援会', [40, 30])], result: '合う' });
  expect(page.political.text('.state')).toEqual(['名前は未確認']);
  expect(page.political.text('.checks li')).toEqual([
    '金額：未確認',
    '名前：まだ人が見ていない（全部が未確認）',
    '日付：検算も確認もしていない',
  ]);
  const details = await unfold(page.political.all('.givers details')[0]);
  const rows = [...details.querySelectorAll('tbody tr')].map((tr) =>
    [...tr.children].map((td) => td.textContent),
  );
  expect(rows).toEqual([
    ['令和7年12月1日', '40円', '未確認', 'ソフト', '1番目の PDF の8ページ'],
    ['令和7年12月1日', '30円', '未確認', 'ソフト', '1番目の PDF の8ページ'],
  ]);
});

test('言葉は「社」「会社」でなく「団体」。ボタンと、30番目と同じ額の扱いは会社・団体と同じ', async () => {
  const sizes = [...Array.from({ length: 29 }, (_, i) => 1000 - i), 50, 50, 7];
  const companies = sizes.map((size, i) =>
    givers(`甲${i}会`, [size], i === 0 ? { similar: ['乙会'], apart: true, names: ['丙会'] } : {}),
  );
  const total = sizes.reduce((a, b) => a + b);
  const page = show(total, { companies, result: '合う', unsorted: 3 }).political;
  expect(page.all('.givers > li')).toHaveLength(31);
  const button = page.all('button.more')[0];
  expect(button?.textContent).toBe('全部の32団体を出す（今は上位の31団体）');
  button?.click();
  expect(button?.textContent).toBe('上位の31団体だけにする');
  expect(document.activeElement).toBe(page.all('.givers summary')[31]);
  await unfold(page.all('.givers details')[0]);
  const text = page.all('.org')[0]?.textContent ?? '';
  expect(text).toContain('別の団体かは分かりません。同じ団体なら、合計と順位が変わります');
  expect(text).toContain('同じ名前の別の団体かもしれません');
  expect(text).toContain('人が同じ団体と確かめて');
  expect(text).toContain('政治団体の明細かもしれない、種類の分からないページ：3ページ');
  expect(text).not.toMatch(/会社|\d社/);
});

test.each([
  [0, 'まだ人が見ていない（全部が未確認）'],
  [1, '上位1団体だけ人が見た。残りの1団体は未確認'],
  [2, '全部の2団体を人が見た'],
])('人が見た名前が%iのときの言葉', (count, words) => {
  const companies = ['甲会', '乙会'].map((name, i) =>
    givers(name, [9 - i], i < count ? { status: '確認済み' } : {}),
  );
  const page = show(17, { companies, result: '合う' }).political;
  expect(page.text('.checks li')[1]).toBe(`名前：${words}`);
});

test.each([
  [0, 'まだ人が見ていない'],
  [1, '上位1団体だけ人が見た'],
  [2, '全部の2団体を人が見た'],
])('始めの説明は、人が見た名前が%iでも本当の文', (count, words) => {
  const companies = ['甲会', '乙会'].map((name, i) =>
    givers(name, [9 - i], i < count ? { status: '確認済み' } : {}),
  );
  const page = show(17, { companies, result: '合う' }).political;
  const text = page.section.textContent;
  expect(text).toContain(words);
  expect(text).toContain('まだ人が元の PDF と見比べていないものは「未確認」と出します');
  expect(text).toContain('人が同じ団体と確かめたものは、1つの行です');
  expect(text).not.toContain('見比べていないので');
});

test.each([
  [
    '検算済み',
    '金額：検算済み（足した額が、総括表と1円まで合う。1件ずつ報告書と見比べてはいない）',
  ],
  ['未確認', '金額：未確認'],
])('名前の載った寄附が無い団体でも、金額が%sと分かる', (sum, words) => {
  const others = [{ amount: 9, part: 1, page: 3, method: '人', status: sum }];
  const page = show(9, { pages: 1, others, companies: [], sum, result: '合う' }).political;
  expect(page.text('.nothing')[0]).toBe('名前の分かる寄附が無いので、一覧は無い');
  expect(page.text('.checks li')).toEqual([words]);
});

test('名前に HTML の記号が入っても、文字のまま出る', () => {
  const name = '<img src=x onerror=alert(1)>後援会';
  const page = show(5, { companies: [givers(name, [5])] }).political;
  expect(page.text('.giver')).toEqual([name]);
  expect(page.all('img')).toEqual([]);
});

test('伏せた名前には、わけが出る', async () => {
  const page = show(5, { companies: [givers(null, [5])] }).political;
  expect(page.text('.giver')).toEqual(['団体の名前か確かめ中']);
  const details = await unfold(page.all('.givers details')[0]);
  expect(details.textContent).toContain('団体の名前だと確かめられていないので');
});

describe('5つの場合が、違って見える', () => {
  const screen = screenOf([giving(9, 0), giving(9, 8, 'R6')]);
  const reports = reportsOf(screen);

  test('0円の団体', () => {
    const page = open(screen, reports, donationsOf(screen), '甲党').political;
    expect(page.text('.nothing')[0]).toBe('0円。政治団体からの寄附は、総括表で0円');
    expect(page.text('.totals .total')).toEqual(['0円', '0円', '合う']);
  });

  test('読めていない団体と、一部だけ読めていない団体', () => {
    const unread = [{ part: 1, page: 4 }];
    const none = show(9, { pages: 1, unread, result: '計算できない' }).political;
    expect(none.text('.nothing')[0]).toBe('明細をまだ読めていない。総額だけが分かっている');
    expect(none.text('.totals .total')).toEqual(['9円', 'まだ読めていない', '計算できない']);
    expect(none.all('.starts a').map((a) => a.textContent)).toEqual(['1番目の PDF の4ページ']);
    const companies = [givers('甲会', [5])];
    const part = show(9, { pages: 2, unread, companies, result: '計算できない' }).political;
    expect(part.text('.nothing')[0]).toBe(
      '一部のページをまだ読めていない。下の一覧は、読めた分だけ',
    );
    expect(part.text('.totals .total')).toEqual(['9円', '5円', '計算できない']);
  });

  test('明細を読んでいない年と、報告書が無い年', () => {
    const old = open(screen, reports, donationsOf(screen), '甲党', { year: 'R6' }).political;
    expect(old.text('.nothing')[0]).toContain('明細は令和7年分（2025年）だけ読んでいる');
    const only = screenOf([giving(0, 8, 'R6')]);
    const page = open(only, reportsOf(only), donationsOf(only), '甲党').political;
    expect(page.text('.nothing')[0]).toBe('この年の収支報告書は一覧に無い');
  });

  test('一覧に団体が無ければ、だまって0円にせず止まる', () => {
    expect(() => open(screen, reports, { years: ['R7'], orgs: [] }, '甲党')).toThrow('寄附の一覧');
  });
});

describe('本物のデータ', () => {
  test('どの団体も、行を全部足すと、読めた額になる', () => {
    expect(realPolitical.orgs.map((x) => x.org)).toEqual(rawDonations.orgs.map((x) => x.org));
    for (const org of realPolitical.orgs) {
      // screen.json の額とは比べない。人が直すと変わるので、違えば画面が「合わない」と出す
      if (org.result !== '合う') continue;
      const rows = [...org.others, ...org.unnamed, ...org.companies.flatMap((c) => c.gifts)];
      expect(rows.reduce((all, row) => all + (row.amount ?? 0), 0)).toBe(org.total);
    }
  });

  test('全部開いても、リンクは総務省の PDF だけで、言い切る言葉は無い', async () => {
    const pdf = /^https:\/\/www\.soumu\.go\.jp\/[A-Za-z0-9_/-]+\.pdf#page=[1-9]\d*$/;
    const parties = [...new Set(real.groups.map((x) => x.party))];
    const years = [...new Set(real.groups.map((x) => x.year))];
    const all = years.flatMap((year) => parties.map((party) => ({ year, party })));
    expect(all).toHaveLength(39);
    for (const { year, party } of all) {
      const page = open(real, realReports, realPolitical, party, {
        year,
        companies: rawDonations,
      }).political;
      for (const button of page.all('button.more')) button.click();
      for (const one of page.all('details')) await unfold(one);
      const hrefs = page.all('a').map((a) => a.getAttribute('href') ?? '');
      expect(hrefs.filter((href) => !pdf.test(href))).toEqual([]);
      expect(page.section.textContent).not.toMatch(
        /undefined|NaN|null|違反|不正|違法|多すぎ|少なす/,
      );
    }
  }, 60_000);

  test('総額は、総括表の額と同じ字で出る', () => {
    const g = real.groups.find((x) => x.year === 'R7' && x.org === '自由民主党本部');
    const whole = g?.sources.find((s) => s.name === POLITICAL)?.value;
    if (whole === undefined || whole === null || !g) throw new Error('総括表の額が無い');
    const page = open(real, realReports, realPolitical, g.party).political;
    expect(page.text('.totals .total')[0]).toBe(yen(whole));
  });
});
