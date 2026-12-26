// @vitest-environment jsdom
// 会社の寄附の上限。金額も名前も資本金も作り物
import { describe, expect, test } from 'vitest';
import rawCapitals from '../src/capitals.json';
import { ANSWERS, type Concern } from '../src/concern';
import type { Group, Screen } from '../src/data';
import type { Company, DonationOrg, Gift } from '../src/donation';
import rawDonations from '../src/donations.json';
import { type Capital, limitConcerns } from '../src/limitConcern';
import { HIGHEST, LOWEST, limitOf } from '../src/limits';
import { mount } from '../src/mount';
import rawReports from '../src/reports.json';
import { partyAddress } from '../src/route';
import raw from '../src/screen.json';
import { donationsOf, group, reportsOf, screenOf } from './make';

const [YES, UNSURE, ALONE, NONE] = ANSWERS;
const OKU = 100_000_000;
const MAN = 10_000;

describe('上限の表', () => {
  test.each([
    [1, 750],
    [10 * OKU - 1, 750],
    [10 * OKU, 1500],
    [50 * OKU - 1, 1500],
    [50 * OKU, 3000],
    [100 * OKU - 1, 3000],
    [100 * OKU, 3500],
    [150 * OKU, 4000],
    [350 * OKU - 1, 5500],
    [350 * OKU, 6000],
    [400 * OKU - 1, 6000],
    [400 * OKU, 6300],
    [950 * OKU, 9600],
    [1000 * OKU, 9900],
    [1050 * OKU - 1, 9900],
    [1050 * OKU, 10_000],
    [30_000 * OKU, 10_000],
  ])('資本金%d円の上限は%d万円', (capital, limit) => {
    expect(limitOf(capital)).toBe(limit * MAN);
  });
  test.each([0, -1, Number.NaN, 1.5])('資本金でない数は止まる：%d', (bad) => {
    expect(() => limitOf(bad)).toThrow();
  });
});

const gift = (amount: number | null, page = 5): Gift => ({
  part: 1,
  page,
  amount,
  method: 'ソフト',
  status: '検算済み',
  date: '7-2-3',
});
const company = (
  name: string | null,
  amounts: (number | null)[],
  more: Partial<Company> = {},
): Company => ({
  name,
  names: [],
  status: '確認済み',
  similar: [],
  apart: false,
  gifts: amounts.map((a) => gift(a)),
  ...more,
});
const capital = (name: string, value: number | null, more: Partial<Capital> = {}): Capital => ({
  year: 'R7',
  name,
  capital: value,
  day: value === null ? '' : '1月1日の額',
  document: '作り物の資料',
  source: 'https://example.co.jp/a.pdf#page=3',
  checked: '2026-12-26',
  status: '未確認',
  note: value === null ? '資料が見つからない' : '',
  ...more,
});

type Orgs = Record<string, Partial<DonationOrg>>;
/** 党ごとの寄附。書かなければ、総括表の額は明細を足した額と同じ */
function world(given: Orgs) {
  const rows = (o: Partial<DonationOrg>) => [
    ...(o.others ?? []),
    ...(o.unnamed ?? []),
    ...(o.companies ?? []).flatMap((c) => c.gifts),
  ];
  const added = (o: Partial<DonationOrg>) => rows(o).reduce((all, x) => all + (x.amount ?? 0), 0);
  const orgs: Orgs = Object.fromEntries(
    Object.entries(given).map(([org, data]) => [org, { total: added(data), ...data }]),
  );
  const groups: Group[] = Object.entries(orgs).map(([org, data]) => {
    const total = data.total ?? 0;
    return group(org, total, 0, undefined, 'R7', [0, total, 0, 0, 0, 0, 0]);
  });
  const screen = screenOf(groups);
  const more = Object.entries(orgs).map(([org, data]) => ({ org, pages: 1, ...data }));
  return { screen, reports: reportsOf(screen), donations: donationsOf(screen, more) };
}
function judge(orgs: Orgs, capitals: Capital[] = [], party = '甲党', year = 'R7') {
  const { screen, reports, donations } = world(orgs);
  return limitConcerns(screen, reports, donations, capitals, party, year);
}
const own = (companies: Company[], more: Partial<DonationOrg> = {}) => ({
  甲党: { companies, ...more },
});
function only(all: Concern[], title = ''): Concern {
  const found = all.filter((c) => c.title.includes(title));
  if (found.length !== 1 || !found[0]) throw new Error(`${title} が${found.length}件`);
  return found[0];
}
const fact = (c: Concern, label: string) => c.facts.find((f) => f.label.includes(label));
const hrefs = (c: Concern) => c.facts.flatMap((f) => f.links.map((x) => x.href));
const A = '株式会社みほん';
const big = capital(A, 50 * OKU); // 上限は3,000万円

describe('資本金の分かる会社', () => {
  test('上限ちょうどは出さず、1円超えると「要確認」。根拠の場所が全部出る', () => {
    const at = only(judge(own([company(A, [3000 * MAN])]), [big]));
    expect(at.answer).toBe(NONE);
    expect(at.reason).toContain('このアプリにある分');
    expect(at.reason).toContain('支部の分は無い');
    const over = only(judge(own([company(A, [3000 * MAN, 1])]), [big]));
    expect(over.answer).toBe(YES);
    expect(over.reason).toContain('上限より1円多い');
    expect(over.reason).toContain('読み違い');
    expect(fact(over, '1年の上限')?.value).toBe('30,000,000円');
    expect(fact(over, '資本金')?.value).toBe('5,000,000,000円');
    expect(hrefs(over)).toEqual([
      'https://www.soumu.go.jp/R7-1.pdf#page=5',
      'https://example.co.jp/a.pdf#page=3',
      'https://www.soumu.go.jp/main_content/000994781.pdf#page=28',
    ]);
  });

  test('全部の党への分を足す。受けた党の画面だけに出る', () => {
    const orgs = {
      甲党: { companies: [company(A, [2000 * MAN])] },
      乙党: { companies: [company('株式会社　みほん', [1000 * MAN + 1])] },
      丙党: { companies: [company('ほか株式会社', [1])] },
    };
    for (const party of ['甲党', '乙党']) {
      const found = only(judge(orgs, [big], party));
      expect(found.answer).toBe(YES);
      expect(fact(found, '寄附の合計')?.value).toBe('30,000,001円');
      expect(found.facts.filter((f) => f.label.includes('への寄附'))).toHaveLength(2);
    }
    expect(JSON.stringify(judge(orgs, [big], '丙党'))).not.toContain('みほん');
  });

  test('人が1つにまとめた名前は、ほかの党の分も足す', () => {
    const orgs = {
      甲党: { companies: [company(A, [2000 * MAN], { names: ['株式会社みはん'] })] },
      乙党: { companies: [company('株式会社みはん', [1000 * MAN + 1])] },
    };
    expect(only(judge(orgs, [big])).answer).toBe(YES);
    // 始めは別々でも、あとの行の「まとめた名前」でつながる
    const three = {
      乙党: { companies: [company('株式会社みはん', [1000 * MAN + 1])] },
      丙党: { companies: [company(A, [1])] },
      甲党: { companies: [company(A, [2000 * MAN], { names: ['株式会社みはん'] })] },
    };
    expect(fact(only(judge(three, [big])), '寄附の合計')?.value).toBe('30,000,002円');
  });

  test('名前が変わったら、前の名前の資本金を使わない。年が違う記録も使わない', () => {
    const renamed = only(judge(own([company('株式会社みほん東', [3000 * MAN])]), [big]));
    expect(renamed.answer).toBe(UNSURE);
    expect(renamed.reason).toContain('まだ調べていません');
    const merged = company('株式会社新みほん', [3000 * MAN], { names: [A] });
    expect(only(judge(own([merged]), [big])).answer).toBe(UNSURE);
    const past = capital(A, 50 * OKU, { year: 'R6' });
    expect(only(judge(own([company(A, [3000 * MAN])]), [past])).answer).toBe(UNSURE);
  });

  test('未確認の名前・日付の無い資本金・離れた所の同じ名前は、そう添える', () => {
    const plainOne = only(judge(own([company(A, [2000 * MAN])]), [big]));
    expect(plainOne.reason).not.toMatch(/まだ人が|いつの額か|混ざって/);
    const row = company(A, [2000 * MAN], { status: '未確認', apart: true });
    const undated = { ...big, day: 'いつの額か書かれていない' };
    const found = only(judge(own([row]), [undated]));
    expect(found.answer).toBe(NONE);
    expect(found.reason).toContain('名前は、まだ人が確かめていません');
    expect(found.reason).toContain('いつの額かは書かれていません');
    expect(found.reason).toContain('同じ名前の別の会社');
    expect(fact(found, 'への寄附')?.state).toContain('名前は未確認');
    expect(fact(found, '資本金')?.state).toBe('いつの額か書かれていない、未確認');
  });

  test('読めない金額があれば「判定できない」。読めた分だけで超えれば「要確認」', () => {
    const lost = only(judge(own([company(A, [2000 * MAN, null])]), [big]));
    expect(lost.answer).toBe(UNSURE);
    expect(lost.reason).toContain('読めない金額');
    expect(only(judge(own([company(A, [3000 * MAN + 1, null])]), [big])).answer).toBe(YES);
  });

  test('ほかの党の明細に読めていないページがあっても「見つからなかった」と言わない', () => {
    for (const gap of [{ unread: [{ part: 1, page: 9 }] }, { unsorted: 1 }]) {
      const orgs = { ...own([company(A, [2000 * MAN]), company('小社株式会社', [1])]), 乙党: gap };
      const all = judge(orgs, [big]);
      expect(all.map((c) => c.answer)).toEqual([UNSURE, UNSURE]);
      if ('unread' in gap) {
        expect(all.every((c) => hrefs(c).some((x) => x.endsWith('#page=9')))).toBe(true);
      }
      const over = judge({ ...orgs, ...own([company(A, [3000 * MAN + 1])]) }, [big]);
      expect(only(over).answer).toBe(YES);
    }
  });
});

describe('明細の欠けと、名前の分からない寄附', () => {
  const full = company(A, [3000 * MAN]);
  const little = company('小社株式会社', [1]);
  test.each([
    ['ほかの党のページが見つからない', { total: 9 * OKU, pages: 0, result: '計算できない' }, false],
    ['ほかの党の明細が合わない', { total: 9 * OKU, result: '合わない' }, false],
    ['総括表の額だけが直された', { total: 9 * OKU }, true],
    ['名前も金額も読めない寄附がほかの党にある', { unnamed: [gift(null)] }, false],
  ])('%sとき、どの会社も「見つからなかった」と言わない', (_, other, stale) => {
    const { screen, reports, donations } = world({ ...own([full, little]), 乙党: other });
    if (stale) for (const o of donations.orgs) if (o.org === '乙党') o.total = 0;
    const all = limitConcerns(screen, reports, donations, [big], '甲党', 'R7');
    expect(all.map((c) => c.answer)).toEqual([UNSURE, UNSURE]);
    const over = { ...own([company(A, [3000 * MAN + 1])]), 乙党: other };
    expect(only(judge(over, [big])).answer).toBe(YES);
  });

  test('見ている党の明細が総括表と合わないときも、同じ', () => {
    const all = judge(own([full], { total: 9 * OKU, result: '合わない' }), [big]);
    expect(only(all).answer).toBe(UNSURE);
    expect(only(all).reason).toContain('総括表の額と合わない');
    expect(only(all).reason).not.toContain('読めていないページ');
  });

  test('欠けで「判定できない」になる行に、合わないページと、名前の分からない寄附の場所が出る', () => {
    const other = { result: '合わない', off: [{ part: 1, page: 8 }], unnamed: [gift(5, 9)] };
    const all = judge({ ...own([full, little]), 乙党: other }, [big]);
    expect(all).toHaveLength(2);
    for (const page of [8, 9]) {
      const missed = all.filter((c) => !hrefs(c).some((x) => x.endsWith(`#page=${page}`)));
      expect(missed).toEqual([]);
    }
  });

  test('寄附の一覧から、ほかの党の団体が1つでも抜けたら止まる', () => {
    const { screen, reports, donations } = world({ ...own([full]), 乙党: {} });
    const orgs = donations.orgs.filter((o) => o.org !== '乙党');
    expect(() =>
      limitConcerns(screen, reports, { ...donations, orgs }, [big], '甲党', 'R7'),
    ).toThrow('寄附の一覧にありません');
  });

  test('名前の分からない寄附と足すと超えるときは「判定できない」。超えなければ、足していないと添える', () => {
    const at = (amount: number) =>
      judge({ ...own([company(A, [amount]), little]), 乙党: { unnamed: [gift(500, 7)] } }, [big]);
    const [ok, small] = at(3000 * MAN - 500);
    expect([ok?.answer, small?.answer]).toEqual([NONE, NONE]);
    expect(ok?.reason).toContain('名前の分からない寄附（1件 500円）は、足していません');
    expect(small?.reason).toContain('名前の分からない寄附（1件 500円）は、足していません');
    const near = only(at(3000 * MAN - 499), A);
    expect(near.answer).toBe(UNSURE);
    expect(near.reason).toContain('名前の分からない寄附と足すと、上限を超えます');
    expect(hrefs(near)).toContain('https://www.soumu.go.jp/R7-1.pdf#page=7');
  });

  test('1字違いの名前と、名前の分からない寄附の両方を足すと超えるときも「判定できない」', () => {
    const at = (amount: number) =>
      only(
        judge(
          {
            ...own([company(A, [amount])]),
            乙党: { companies: [company('株式会社みはん', [60, 0])], unnamed: [gift(40, 7)] },
          },
          [big],
        ),
      );
    expect(at(3000 * MAN - 100).answer).toBe(NONE);
    const over = at(3000 * MAN - 99);
    expect(over.answer).toBe(UNSURE);
    expect(over.reason).toContain('1字だけ違う名前の寄附と、名前の分からない寄附の両方を足すと');
    expect(fact(over, '「株式会社みはん」')?.value).toBe('2件 60円');
    expect(hrefs(over)).toContain('https://www.soumu.go.jp/R7-1.pdf#page=7');
  });

  test('寄附の一覧にある団体が、数字の側に無いときも止まる', () => {
    const { screen, reports, donations } = world({ ...own([full]), 乙党: {} });
    const groups = screen.groups.filter((g) => g.org !== '乙党');
    expect(() =>
      limitConcerns({ ...screen, groups }, reports, donations, [big], '甲党', 'R7'),
    ).toThrow('数字がありません');
  });

  test('読めない金額があるとき、合計を0円や全部の額のように言わない', () => {
    const orgs = (a: number | null) => ({
      甲党: { companies: [company(A, [a])] },
      乙党: { companies: [company(A, [null])] },
      丙党: { companies: [company('株式会社みはん', [4000 * MAN])] },
    });
    expect(fact(only(judge(orgs(null), [big])), '寄附の合計')?.value).toBe(
      '読めない（うち読めない金額 2件）',
    );
    expect(fact(only(judge(orgs(2000 * MAN), [big])), '寄附の合計')?.value).toBe(
      '20,000,000円（うち読めない金額 1件）',
    );
  });

  test('読めない金額がほかの党の行でも、その場所を出す', () => {
    const orgs = {
      甲党: { companies: [company(A, [1])] },
      乙党: { companies: [company(A, [], { gifts: [gift(null, 8)] })] },
    };
    const found = only(judge(orgs));
    expect(found.answer).toBe(UNSURE);
    expect(hrefs(found)).toContain('https://www.soumu.go.jp/R7-1.pdf#page=8');
  });
});

describe('同じ団体の別々の行が、ほかの党のまとめで1つにつながるとき', () => {
  const B = '株式会社みはん';
  const C = '株式会社みはり';
  const apart = { companies: [company(A, [2000 * MAN]), company(B, [1500 * MAN])] };
  const joined = { companies: [company(A, [1], { names: [B] })] };
  test.each([
    ['甲党が先', { 甲党: apart, 乙党: joined }],
    ['乙党が先', { 乙党: joined, 甲党: apart }],
    [
      '3つがつながる',
      {
        甲党: { companies: [...apart.companies, company(C, [1])] },
        乙党: joined,
        丙党: { companies: [company(B, [1], { names: [C] })] },
      },
    ],
  ])('足して「要確認」にせず「判定できない」：%s', (_, orgs) => {
    const found = only(judge(orgs, [big]));
    expect(found.answer).toBe(UNSURE);
    expect(found.reason).toContain('まとめ方が、党によって違います');
    expect(fact(found, `「${B}」`)?.value).toBe('1件 15,000,000円');
  });

  test('全部を足しても750万円までなら、超えていない', () => {
    const orgs = { 甲党: { companies: [company(A, [1]), company(B, [2])] }, 乙党: joined };
    expect(only(judge(orgs)).answer).toBe(NONE);
  });
});

test('読み違えた名前が先に出る党の順でも、答えは同じ', () => {
  const wrong = '株式会杜みほん';
  const one = { companies: [company(wrong, [1])] };
  const two = { companies: [company(A, [4000 * MAN], { names: [wrong] })] };
  for (const orgs of [
    { 甲党: two, 乙党: one },
    { 乙党: one, 甲党: two },
  ]) {
    const found = only(judge(orgs, [big]));
    expect(found.answer).toBe(YES);
    expect(found.title).toContain(A);
  }
});

test('まとめて残した名前に「会社」が無くても、まとめた名前で会社だと分かる', () => {
  const row = company('みほん', [3000 * MAN + 1], { names: [A] });
  const found = only(judge(own([row]), [capital('みほん', 50 * OKU)]));
  expect(found.answer).toBe(YES);
});

test('空白の違う同じ名前は、人が確かめたほうの書き方で出す', () => {
  const orgs = {
    乙党: { companies: [company('株式会社　みほん', [1], { status: '未確認' })] },
    甲党: { companies: [company(A, [3000 * MAN])] },
  };
  expect(only(judge(orgs, [big])).title).toBe(`会社の寄附の上限：${A}`);
});

describe('資本金の分からない寄附者', () => {
  test.each([
    ['株式会社みほん', [], 'まだ調べていません'],
    ['株式会社みほん', [capital(A, null)], '資料が見つからない'],
    ['みほん生命保険相互会社', [], '相互会社には資本金が無く'],
    ['一般社団法人みほん協会', [], '前の年の経費や人数'],
    ['みほん連盟', [capital('みほん連盟', 1050 * OKU)], '前の年の経費や人数'],
  ])(
    '%s は、750万円まで・超えた所で答えが変わり、1億円を超えたらそう書く',
    (name, capitals, why) => {
      const at = (amount: number) => only(judge(own([company(name, [amount])]), capitals));
      expect(at(LOWEST).answer).toBe(NONE);
      expect(at(LOWEST).title).toContain('合計が750万円まで');
      expect(at(LOWEST + 1).answer).toBe(UNSURE);
      expect(at(LOWEST + 1).reason).toContain(why);
      expect(at(HIGHEST).answer).toBe(UNSURE);
      expect(at(HIGHEST).reason).not.toContain('1億円より');
      expect(at(HIGHEST + 1).answer).toBe(UNSURE);
      expect(at(HIGHEST + 1).reason).toContain('いちばん高い上限の1億円より1円多い');
      expect(at(HIGHEST + 1).reason).toContain(why);
    },
  );

  test('まとめた名前に違う資本金の記録があれば、どちらも使わない', () => {
    const orgs = {
      甲党: { companies: [company(A, [2000 * MAN])] },
      乙党: { companies: [company('株式会社みはん', [1], { names: [A] })] },
    };
    const found = only(judge(orgs, [big, capital('株式会社みはん', 10 * OKU)]));
    expect(found.answer).toBe(UNSURE);
    expect(found.reason).toContain('違う資本金の記録');
  });

  test('750万円までは1つにまとめて数だけ出す。読めない金額がある分は別', () => {
    const rows = [company('一社株式会社', [1]), company('二社株式会社', [LOWEST])];
    const sure = only(judge(own(rows)));
    expect([sure.answer, sure.facts[0]?.value]).toEqual([NONE, '2']);
    const all = judge(own([...rows, company('三社株式会社', [1, null])]));
    expect(all.map((c) => c.answer)).toEqual([NONE, UNSURE]);
    expect(hrefs(all[1] as Concern)).toHaveLength(1);
  });

  test('まとめた行にも、名前を人が確かめていない数を必ず添える', () => {
    const unseen = { status: '未確認' };
    const rows = [
      company('一社株式会社', [1], unseen),
      company('二社株式会社', [1]),
      company('三社株式会社', [1, null], unseen),
    ];
    const [sure, lost] = judge(own(rows));
    const note = '名前は、1の会社・団体をまだ人が確かめていません。';
    expect([sure?.answer, lost?.answer]).toEqual([NONE, UNSURE]);
    expect(sure?.reason).toContain(note);
    expect(lost?.reason).toContain(note);
    const waiting = only(judge({ ...own(rows.slice(0, 2)), 乙党: { unsorted: 1 } }));
    expect(waiting.answer).toBe(UNSURE);
    expect(waiting.reason).toContain(note);
    expect(only(judge(own([company('二社株式会社', [1])]))).reason).not.toContain('まだ人が');
  });
});

describe('1字だけ違う名前', () => {
  const B = '株式会社みはん';
  const pair = (a: number, b: number, similar = true) =>
    own([
      company(A, [a], similar ? { similar: [B] } : {}),
      company(B, [b], similar ? { similar: [A] } : {}),
    ]);

  test('足すと超えるときは、足さずに「判定できない」で知らせる', () => {
    const at = judge(pair(3000 * MAN - 1, 1), [big]);
    expect(at.map((c) => c.answer)).toEqual([NONE, NONE]);
    const over = judge(pair(3000 * MAN, 1), [big]);
    expect(over.map((c) => c.answer)).toEqual([UNSURE, UNSURE]);
    expect(only(over, A).reason).toContain('足すと、上限を超えます');
    expect(fact(only(over, A), `「${B}」`)?.value).toBe('1件 1円');
  });

  test('どちらも資本金が分からず、足すと750万円を超えるとき', () => {
    expect(judge(pair(LOWEST, 1)).map((c) => c.answer)).toEqual([UNSURE, UNSURE]);
    expect(only(judge(pair(LOWEST - 1, 1))).answer).toBe(NONE);
  });

  test('1字違いが2つ以上あり、1つだけ資本金が分かっても、ほかの組を見落とさない', () => {
    const C = '株式会社みほり';
    const orgs = own([
      company(A, [400 * MAN], { similar: [B, C] }),
      company(B, [LOWEST], { similar: [A, C] }),
      company(C, [900 * MAN], { similar: [A, B] }),
    ]);
    const all = judge(orgs, [capital(C, 400 * OKU)]); // C の上限は6,300万円
    expect(only(all, A).answer).toBe(UNSURE);
    expect(only(all, A).reason).toContain('いちばん低い上限の750万円を超えます');
    expect(only(all, B).answer).toBe(UNSURE);
    expect(only(all, C).answer).toBe(NONE);
  });

  test('1字違いの相手の名前が未確認なら、そう添える', () => {
    const orgs = own([
      company(A, [3000 * MAN], { similar: [B] }),
      company(B, [1], { similar: [A], status: '未確認' }),
    ]);
    expect(fact(only(judge(orgs, [big]), A), `「${B}」`)?.state).toBe('名前は未確認');
  });

  test('まとめた名前でつながった会社でも、人が決めていない1字違いは知らせる', () => {
    const orgs = {
      甲党: { companies: [company(A, [3000 * MAN]), company('株式会社みはり', [1])] },
      乙党: { companies: [company(B, [500 * MAN], { names: ['株式会社みはり'] })] },
    };
    expect(only(judge(orgs, [big]), A).answer).toBe(UNSURE);
  });

  test('まとめられた側の名前と1字違いでも、同じ団体で人が「別の会社」と決めたら知らせない', () => {
    const orgs = own([company('新みほん株式会社', [3000 * MAN], { names: [A] }), company(B, [1])]);
    const found = judge(orgs, [capital('新みほん株式会社', 50 * OKU)]);
    expect(found.map((c) => c.answer)).toEqual([NONE, NONE]);
  });

  test('人が「別の会社」と決めた組は、知らせない', () => {
    const found = judge(pair(3000 * MAN, 1, false), [big]);
    expect(found.map((c) => c.answer)).toEqual([NONE, NONE]);
  });

  test('1字違いの名前がほかの党にあるときも知らせる', () => {
    const orgs = (b: string) => ({
      甲党: { companies: [company(A, [3000 * MAN])] },
      乙党: { companies: [company(b, [1])] },
    });
    expect(only(judge(orgs(B), [big])).answer).toBe(UNSURE);
    expect(only(judge(orgs('株式会社みはり'), [big])).answer).toBe(NONE);
  });

  test('1字違いの名前の金額が読めなければ、超えていないと言わない', () => {
    const orgs = own([
      company(A, [1000 * MAN], { similar: [B] }),
      company(B, [null], { similar: [A] }),
    ]);
    expect(only(judge(orgs, [big]), A).answer).toBe(UNSURE);
    expect(only(judge(orgs, [big]), A).reason).toContain('読めない金額があります');
  });

  test('1字違いの相手に違う資本金の記録が2つあれば、その上限を使わない', () => {
    const orgs = (names: string[]) => ({
      甲党: { companies: [company(A, [LOWEST], { similar: [B] })] },
      乙党: { companies: [company(B, [1], { names, similar: [A] })] },
      丙党: { companies: [company('株式会社別名', [0], { names })] },
    });
    const two = [capital(B, 50 * OKU), capital('株式会社別名', 100 * OKU)];
    expect(only(judge(orgs([]), two)).answer).toBe(NONE);
    const found = only(judge(orgs(['共通株式会社']), two));
    expect(found.answer).toBe(UNSURE);
    expect(found.reason).toContain('いちばん低い上限の750万円を超えます');
  });
});

describe('一覧に出ない寄附と、比べられない年', () => {
  test('名前を伏せた寄附・読めない寄附は、名前を出さずに件数と額だけ', () => {
    const more = { unnamed: [gift(30), gift(0)], others: [gift(7)] };
    const all = judge(own([company(null, [20, null], { status: '未確認' })], more));
    const found = only(all, '名前の分からない');
    expect(found.answer).toBe(UNSURE);
    expect(found.facts.map((f) => f.value)).toEqual([
      '2件 20円（うち読めない金額 1件）',
      '1件 30円',
    ]);
  });

  test('0円の党と、明細を読んでいない年は「比べられない」。報告書の無い党は空', () => {
    expect(only(judge({ 甲党: { pages: 0 } })).answer).toBe(ALONE);
    const { screen, reports, donations } = world({ 甲党: {} });
    const past = { ...screen, groups: screen.groups.map((g) => ({ ...g, year: 'R6' })) };
    const found = limitConcerns(past, reports, donations, [], '甲党', 'R6');
    expect(only(found).answer).toBe(ALONE);
    expect(limitConcerns(screen, reports, donations, [], '乙党', 'R7')).toEqual([]);
  });

  test('上限の表を確かめていない年は「判定できない」', () => {
    const { screen, reports, donations } = world({ 甲党: {} });
    const next = { ...screen, groups: screen.groups.map((g) => ({ ...g, year: 'R8' })) };
    const found = limitConcerns(next, reports, { ...donations, years: ['R8'] }, [], '甲党', 'R8');
    expect(only(found).answer).toBe(UNSURE);
  });

  test('明細が読めていない・名前の載った寄附が無い党を、0円と言わない', () => {
    const unread = judge({
      甲党: { total: 5, result: '計算できない', unread: [{ part: 1, page: 8 }] },
    });
    expect(only(unread).answer).toBe(UNSURE);
    expect(hrefs(only(unread))).toEqual(['https://www.soumu.go.jp/R7-1.pdf#page=8']);
    const others = judge({ 甲党: { total: 7, others: [gift(7)] } });
    expect(only(others).answer).toBe(UNSURE);
    expect(only(others).facts[0]?.value).toBe('1件 7円');
  });

  test('党の名前を替えても、答えは同じ', () => {
    const orgs = (name: string) => ({ [name]: { companies: [company(A, [3000 * MAN + 1])] } });
    const answers = (name: string) => judge(orgs(name), [big], name).map((c) => c.answer);
    expect(answers('自由民主党')).toEqual(answers('甲党'));
  });
});

test('党の画面の「要確認」の一覧に、件数と理由が出る', () => {
  const { screen, reports, donations } = world(own([company(A, [3000 * MAN + 1])]));
  history.replaceState(null, '', partyAddress('R7', '甲党'));
  const root = document.createElement('main');
  document.body.replaceChildren(root);
  mount(root, screen, reports, donations, donationsOf(screen), [big]);
  const first = root.querySelector('section[aria-label="「要確認」のチェック"] .answer');
  expect(first?.textContent).toContain(`会社の寄附の上限：${A}`);
  expect(first?.textContent).toContain('上限より1円多い');
  expect(root.textContent).toContain('支部への寄附と、名前が載っていない寄附');
});

test('本物のデータ：どの答えにも理由があり、「要確認」には元の場所がある', () => {
  const [screen, capitals]: [Screen, Capital[]] = [raw, rawCapitals];
  let seen = 0;
  for (const party of rawReports.parties) {
    const all = limitConcerns(screen, rawReports, rawDonations, capitals, party, 'R7');
    expect(all.filter((c) => c.reason === '').length).toBe(0);
    expect(all.filter((c) => c.answer === YES && hrefs(c).length === 0).length).toBe(0);
    seen += all.length;
  }
  expect(seen).toBeGreaterThan(0);
});
