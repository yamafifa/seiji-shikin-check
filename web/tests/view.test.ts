// @vitest-environment jsdom
import { readdirSync, readFileSync } from 'node:fs';
import { describe, expect, test } from 'vitest';
import type { Screen } from '../src/data';
import { mount } from '../src/mount';
import raw from '../src/screen.json';
import { outside } from '../src/view';
import { donationsOf, group, num, reportsOf, screenOf } from './make';

const real: Screen = raw;

function open(screen: Screen) {
  const root = document.createElement('main');
  history.replaceState(null, '', location.pathname);
  mount(root, screen, reportsOf(screen), donationsOf(screen), donationsOf(screen), []);
  const all = (selector: string) => [...root.querySelectorAll<HTMLElement>(selector)];
  const click = (index: number) => all('nav button')[index]?.click();
  const names = (section: number) =>
    [...(all('section')[section]?.querySelectorAll('.name strong') ?? [])].map(
      (e) => e.textContent,
    );
  return { root, all, click, names };
}

const USE_PART = 'a.band .part'; // 支出の使い道の帯
const SOURCE_PART = 'div.band .part'; // 収入の内訳の帯

const wide = (e: HTMLElement | undefined) => Number(e?.style.getPropertyValue('--size'));

test('最初は一番新しい年で、切り替えると棒と帯の両方が変わる', () => {
  const page = open(
    screenOf([
      group('甲党', 400, 200, [100, 100, 0, 0, 0, 0, 0]),
      group('乙党', 100, 100),
      group('甲党', 50, 100, [25, 75, 0, 0, 0, 0, 0], 'R6'),
    ]),
  );
  expect(page.all('nav button').map((b) => b.getAttribute('aria-pressed'))).toEqual([
    'true',
    'false',
  ]);
  expect(page.names(0)).toEqual(['甲党', '乙党']);
  expect(wide(page.all('.fill')[0])).toBe(1);
  expect(wide(page.all('.fill')[2])).toBe(0.5); // 支出も、収入と同じものさし
  expect(page.all(USE_PART).map((p) => p.dataset.share)).toEqual(['50', '50', '100']);
  page.click(1);
  expect(page.all('nav button').map((b) => b.getAttribute('aria-pressed'))).toEqual([
    'false',
    'true',
  ]);
  expect(page.names(0)).toEqual(['甲党']); // 乙党は、その年に無い
  expect(page.names(1)).toEqual(['甲党']);
  expect(wide(page.all('.fill')[0])).toBe(0.5);
  expect(page.all(USE_PART).map((p) => p.dataset.share)).toEqual(['25', '75']);
});

test('0円と「読めない」は違って見え、読めない団体も消えない', () => {
  const page = open(
    screenOf([
      group('零党', 0, 0),
      group('難党', '読めない', '読めない', ['読めない', 1, 0, 0, 0, 0, 0]),
    ]),
  );
  expect(page.names(0)).toEqual(['零党', '難党']);
  expect(page.all('.fill')).toEqual([]);
  const amounts = page.all('.amount');
  expect(amounts.map((a) => a.textContent)).toEqual(['0円', '読めない', '0円', '読めない']);
  expect(amounts.map((a) => a.classList.contains('missing'))).toEqual([false, true, false, true]);
  expect(page.all('.noband').map((p) => p.textContent)).toEqual([
    '収入が0円なので、割合はありません',
    '計算できない（金額が分からない項目：本年の収入）',
    '支出が0円なので、割合はありません',
    '計算できない（金額が分からない項目：人件費・事務所など、支出の総額）',
  ]);
});

test('収入と支出は、それぞれの大きい順に並ぶ', () => {
  const page = open(screenOf([group('甲党', 9, 1), group('乙党', 1, 9)]));
  expect(page.names(0)).toEqual(['甲党', '乙党']);
  expect(page.names(1)).toEqual(['乙党', '甲党']);
});

test('棒と帯にさわると、1円までの金額が出て、離れると消える', () => {
  const page = open(screenOf([group('甲党', 123_456_789, 10, [4, 6, 0, 0, 0, 0, 0])]));
  const tip = page.all('.tip')[0];
  const over = (e: HTMLElement | undefined) =>
    e?.dispatchEvent(new MouseEvent('pointermove', { bubbles: true }));
  expect(tip?.hidden).toBe(true);
  over(page.all('.fill')[0]);
  expect([tip?.hidden, tip?.textContent]).toEqual([
    false,
    '本年の収入 123,456,789円\n押すと PDF の2ページを開く',
  ]);
  over(page.all(USE_PART)[1]);
  expect(tip?.textContent).toBe('組織活動\n6円（60.0%）');
  over(page.all('h2')[0]);
  expect(tip?.hidden).toBe(true);
});

test('総務省へのリンクの行き先と開き方は、呼ぶ側から上書きできない', () => {
  const link = outside('https://www.soumu.go.jp/a.pdf', {
    href: 'x',
    rel: 'opener',
    target: '_top',
  });
  expect(link.getAttribute('href')).toBe('https://www.soumu.go.jp/a.pdf');
  expect(link.getAttribute('rel')).toBe('noopener noreferrer');
  expect(link.getAttribute('target')).toBe('_blank');
});

test('団体が1つも無い年でも壊れない', () => {
  const page = open(screenOf([group('甲党', 1, 1)]));
  page.click(1);
  expect(page.all('.row')).toEqual([]);
});

test('項目の色は、0円の項目があっても、並び順が変わっても同じ', () => {
  const page = open(
    screenOf([
      group('甲党', 1, 30, [0, 10, 0, 0, 0, 0, 20]),
      group('乙党', 1, 60, [10, 10, 10, 10, 10, 0, 10]),
    ]),
  );
  const colors = page
    .all('a.band')
    .map((b) => [...b.children].map((c) => c.className.replace('part ', '')));
  expect(colors).toEqual([
    ['use1', 'use2', 'use3', 'use4', 'use5', 'use7'],
    ['use2', 'use7'],
  ]);
  expect(page.all('section:last-of-type .legend li').map((l) => l.textContent)).toEqual(
    screenOf([]).uses,
  );
});

describe('収入の内訳の帯', () => {
  const income = (sources: (number | string)[], name = '甲党', total: number | string = 100) =>
    group(name, total, 1, undefined, 'R7', sources);

  test('項目の色は、0円の項目があっても、どの党でも同じで、凡例と合う', () => {
    const page = open(
      screenOf([income([10, 20, 30, 20, 5, 5, 10]), income([0, 0, 50, 0, 20, 0, 30], '乙党')]),
    );
    const colors = page
      .all('div.band')
      .map((b) => [...b.children].map((c) => c.className.replace('part ', '')));
    expect(colors).toEqual([
      ['use3', 'use5', 'rest'], // 同じ額なので、名前の順で乙党が先
      ['use1', 'use2', 'use3', 'use4', 'use5', 'use6', 'rest'],
    ]);
    const legend = page.all('section:first-of-type .legend li');
    expect(legend.map((l) => l.textContent)).toEqual(screenOf([]).sources);
    expect(legend.map((l) => l.querySelector('.key')?.className)).toEqual(
      ['use1', 'use2', 'use3', 'use4', 'use5', 'use6', 'rest'].map((c) => `key ${c}`),
    );
  });

  test('項目ごとに、その数字が載っているページが開く', () => {
    const page = open(screenOf([income([10, 20, 30, 20, 10, 5, 5])]));
    const parts = page.all(SOURCE_PART);
    const shares = page.all('.row')[0]?.querySelectorAll('tbody td:nth-child(3)') ?? [];
    expect([...shares].map((c) => c.textContent)).toEqual([
      ...['10.0%', '20.0%', '30.0%', '20.0%', '10.0%', '5.0%', '5.0%', '100.0%', '—', '—'],
    ]);
    expect(parts.map((p) => p.getAttribute('href')?.split('=')[1])).toEqual([
      ...['2', '2', '2', '2', '3', '4', '2'],
    ]);
    expect(parts[4]?.dataset.tip).toBe('事業収入\n10円（10.0%）\n押すと PDF の3ページを開く');
  });

  test('残りは引き算と分かり、もとの数字と出典が全部ある', () => {
    const g = income([10, 0, 0, 0, 20, 0, 70]);
    g.rest.from = [
      { item: '本年の収入額', ...num(100, 2) },
      { item: '個人からの寄附', ...num(10, 2) },
      { item: '事業収入の合計', ...num(20, 3) },
    ];
    const page = open(screenOf([g]));
    const rest = page.all(SOURCE_PART).at(-1);
    expect(rest?.getAttribute('aria-label')).toContain('引き算');
    expect(rest?.dataset.tip).toContain('引いた残り');
    const list = page.all('.subtraction li');
    expect(list.map((l) => l.textContent)).toEqual([
      '本年の収入額 100円 PDF 2ページ',
      '− 個人からの寄附 10円 PDF 2ページ',
      '− 事業収入の合計 20円 PDF 3ページ',
    ]);
    expect(list.every((l) => l.querySelector('a'))).toBe(true);
    expect(page.all('.row')[0]?.textContent).toMatch(/残り（引き算）.*下の引き算/);
  });

  test('ページが無い0円は、読んだ0円と違って見える', () => {
    const g = income([50, 0, 0, 0, 0, 0, 50]);
    const business = g.sources[4];
    if (!business) throw new Error('事業収入が無い');
    expect(open(screenOf([g])).root.textContent).not.toContain('事業収入のページが無い');
    business.method = '事業収入のページが無い';
    expect(open(screenOf([g])).root.textContent).toContain('事業収入（事業収入のページが無い）');
    expect(open(screenOf([g])).root.textContent).toContain('本年の収入額の PDF 3ページ');
    business.method = '事業収入のページがあるか分からない';
    expect(open(screenOf([g])).root.textContent).toContain(
      '事業収入（事業収入のページがあるか分からない）',
    );
  });

  test('計算できない団体は、帯を出さずに理由を出す', () => {
    const page = open(
      screenOf([
        income([1, '不明', 1, 1, 1, 1, '計算できない']),
        income([90, 0, 0, 0, 20, 0, '数字の食い違い']),
      ]),
    );
    expect(page.all('div.band')).toEqual([]);
    expect(page.all('section:first-of-type .noband').map((p) => p.textContent)).toEqual([
      '計算できない（金額が分からない項目：会社・団体の寄附）',
      '内訳を足した額と収入の総額が合わないので、割合は出しません',
    ]);
  });
});

describe('政党交付金', () => {
  const name = '政党交付金と総務省の公表額';
  const note = (g: ReturnType<typeof group>) =>
    open(screenOf([g]))
      .all('.carried span')
      .at(-1)?.textContent;
  const withResult = (result: string, value: number | string = 30) => {
    const g = group('甲党', 100, 1, undefined, 'R7', [0, 0, 0, 0, 0, value, 70]);
    g.checks = [{ name, result, numbers: [] }];
    g.published = num(30, 1);
    return g;
  };

  test('公表額と合うかが、行の下に出る', () => {
    expect(note(withResult('合う'))).toBe('政党交付金と公表額（30円 総務省の表）：合う');
    expect(note(withResult('合わない'))).toContain('：合わない');
    const g = withResult('計算できない', '要確認');
    g.rest = { ...g.rest, value: null, state: '計算できない' };
    expect(note(g)).toContain('：計算できない（報告書の行を');
    expect(open(screenOf([g])).root.textContent).not.toContain('要確認');
    expect(open(screenOf([g])).all('.noband')[0]?.textContent).toBe(
      '計算できない（金額が分からない項目：政党交付金）',
    );
  });

  test('交付先の一覧に無い団体の0円は、読んだ0円と違って見える', () => {
    const g = withResult('総務省の交付先の一覧に無いので、比べていない', 0);
    g.published = null;
    const grant = g.sources[5];
    if (!grant) throw new Error('政党交付金が無い');
    grant.method = '交付先の一覧に無い';
    expect(note(g)).toBe('政党交付金：総務省の交付先の一覧に無いので、比べていない');
    expect(open(screenOf([g])).root.textContent).toContain('政党交付金（交付先の一覧に無い）');
  });

  test('2つのページにまたがる金額は、両方のページを開ける', () => {
    const g = withResult('合う');
    const grant = g.sources[5];
    if (!grant) throw new Error('政党交付金が無い');
    grant.more = [{ page: 5, source: 'https://www.soumu.go.jp/a.pdf#page=5' }];
    const page = open(screenOf([g]));
    const row = page.all('.row')[0]?.querySelectorAll('tbody tr')[5];
    expect([...(row?.querySelectorAll('a') ?? [])].map((a) => a.getAttribute('href'))).toEqual([
      'https://www.soumu.go.jp/a.pdf#page=4',
      'https://www.soumu.go.jp/a.pdf#page=5',
    ]);
    expect(page.all(SOURCE_PART)[0]?.dataset.tip).toContain('続きは 5ページ');
  });
});

test('食い違いの印と理由と、比べた数字の出典が出る', () => {
  const g = group('甲党', 1, 1);
  g.checks = [
    {
      name: '前の年からの繰越し',
      result: '合わない',
      numbers: [{ year: 'R6', item: '翌年への繰越額', ...num(1234, 3) }],
    },
  ];
  const page = open(screenOf([g]));
  expect(page.all('.mark').map((m) => m.textContent)).toEqual([
    '数字の食い違い',
    '未確認',
    '数字の食い違い',
    '未確認',
  ]);
  const reason = page.all('.reasons')[0];
  expect(reason?.textContent).toContain('令和6年分（2024年） 翌年への繰越額 1,234円');
  expect(reason?.querySelector('a')?.getAttribute('href')).toMatch(/a\.pdf#page=3$/);
});

test('本物のデータ：どの年でも、全部の団体が収入と支出に出て、出典が総務省の PDF のページ', () => {
  const page = open(real);
  expect(page.all('nav button')[0]?.textContent).toBe('令和7年分（2025年）');
  expect(page.root.textContent).toContain('政党本部と政治資金団体の分だけ。支部の分は含まない');
  real.years.forEach((year, i) => {
    page.click(i);
    const count = real.groups.filter((g) => g.year === year).length;
    expect(count).toBeGreaterThan(10);
    expect(page.all('.row')).toHaveLength(count * 2);
    expect(page.all('.band, .noband')).toHaveLength(count * 2);
    for (const band of page.all('.band')) {
      const total = [...band.querySelectorAll<HTMLElement>('.part')].reduce(
        (sum, p) => sum + Number(p.dataset.share),
        0,
      );
      expect(total).toBeCloseTo(100, 6);
    }
    for (const link of page.all('a:not(.party)')) {
      expect(link.getAttribute('href')).toMatch(/^https:\/\/www\.soumu\.go\.jp\/.+\.pdf#page=\d+$/);
      expect(link.getAttribute('rel')).toBe('noopener noreferrer');
    }
    expect(page.root.textContent).not.toMatch(/undefined|NaN|\[object/);
  });
});

test('画面とデータのどこにも、決めつける言葉が無い', () => {
  const words = new RegExp(['違' + '反', '不' + '正'].join('|'));
  const page = open(real);
  real.years.forEach((_, i) => {
    page.click(i);
    expect(page.root.innerHTML).not.toMatch(words);
  });
  // 寄附者の名前にたまたまこの字があってもよいので、データ（JSON）は見ない
  const own = (folder: string, end: string) =>
    readdirSync(folder)
      .filter((name) => name.endsWith(end))
      .map((name) => `${folder}/${name}`);
  const files = ['index.html', ...own('src', '.ts'), ...own('../src/seiji_shikin', '.py')];
  expect(files).toContain('src/concern.ts');
  expect(files).toContain('../src/seiji_shikin/screen.py');
  for (const file of files) expect(readFileSync(file, 'utf8'), file).not.toMatch(words);
  for (const word of ['違' + '反', '不' + '正']) expect(`前${word}後`).toMatch(words);
});
