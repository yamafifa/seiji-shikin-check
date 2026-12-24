// @vitest-environment jsdom
import { readdirSync, readFileSync } from 'node:fs';
import { expect, test } from 'vitest';
import type { Screen } from '../src/data';
import raw from '../src/screen.json';
import { mount } from '../src/view';
import { group, num, screenOf } from './make';

const real: Screen = raw;

function open(screen: Screen) {
  const root = document.createElement('main');
  mount(root, screen);
  const all = (selector: string) => [...root.querySelectorAll<HTMLElement>(selector)];
  const click = (index: number) => all('nav button')[index]?.click();
  const names = (section: number) =>
    [...(all('section')[section]?.querySelectorAll('.name strong') ?? [])].map(
      (e) => e.textContent,
    );
  return { root, all, click, names };
}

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
  expect(page.all('.part').map((p) => p.dataset.share)).toEqual(['50', '50', '100']);
  page.click(1);
  expect(page.all('nav button').map((b) => b.getAttribute('aria-pressed'))).toEqual([
    'false',
    'true',
  ]);
  expect(page.names(0)).toEqual(['甲党']); // 乙党は、その年に無い
  expect(page.names(1)).toEqual(['甲党']);
  expect(wide(page.all('.fill')[0])).toBe(0.5);
  expect(page.all('.part').map((p) => p.dataset.share)).toEqual(['25', '75']);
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
  over(page.all('.part')[1]);
  expect(tip?.textContent).toBe('組織活動\n6円（60.0%）');
  over(page.all('h2')[0]);
  expect(tip?.hidden).toBe(true);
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
    .all('.band')
    .map((b) => [...b.children].map((c) => c.className.replace('part ', '')));
  expect(colors).toEqual([
    ['use1', 'use2', 'use3', 'use4', 'use5', 'use7'],
    ['use2', 'use7'],
  ]);
  expect(page.all('.legend li').map((l) => l.textContent)).toEqual(screenOf([]).uses);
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
    expect(page.all('.band, .noband')).toHaveLength(count);
    for (const band of page.all('.band')) {
      const total = [...band.querySelectorAll<HTMLElement>('.part')].reduce(
        (sum, p) => sum + Number(p.dataset.share),
        0,
      );
      expect(total).toBeCloseTo(100, 6);
    }
    for (const link of page.all('a')) {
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
  const files = ['index.html', ...readdirSync('src').map((name) => `src/${name}`)];
  for (const file of files) expect(readFileSync(file, 'utf8'), file).not.toMatch(words);
});
