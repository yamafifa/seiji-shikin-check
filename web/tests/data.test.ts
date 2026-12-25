import { describe, expect, test } from 'vitest';
import {
  amount,
  marks,
  oku,
  percent,
  ranked,
  sourceShares,
  useShares,
  yearName,
} from '../src/data';
import { group, num } from './make';

describe('億円の見せ方', () => {
  test.each([
    [0, '0円'],
    [1, '0.00000001億円'],
    [4_360_000, '0.04億円'],
    [5_000_000, '0.1億円'],
    [96_000_000, '1.0億円'],
    [123_456_789_012, '1,234.6億円'],
    [-250_000_000, '−2.5億円'],
  ])('%i 円', (value, text) => {
    expect(oku(value)).toBe(text);
  });

  test('0円でない額は、0.0億円にならない', () => {
    for (let value = 1; value < 1e12; value = Math.ceil(value * 1.7)) {
      expect(Number(oku(value).replace(/[,億円]/g, ''))).toBeGreaterThan(0);
    }
  });
});

test('大きい順に並び、読めない団体は消えずに0円の後ろに来る', () => {
  const groups = [
    group('不明党', '読めない', 1),
    group('零党', 0, 1),
    group('大党', 9, 1),
    group('小党', 2, 1),
  ];
  expect(ranked(groups, 'income').map((g) => g.org)).toEqual(['大党', '小党', '零党', '不明党']);
});

describe('使い道の割合', () => {
  const of = (...uses: (number | string)[]) => {
    const total = uses.reduce<number>((sum, u) => sum + (typeof u === 'number' ? u : 0), 0);
    return useShares(group('党', 1, total, uses));
  };

  test.each([
    [[1, 1, 1, 0, 0, 0, 0]],
    [[1, 1, 1, 1, 1, 1, 1]],
    [[999_999_999, 1, 0, 0, 0, 0, 0]],
    [[33, 33, 34, 7, 11, 13, 17]],
  ])('足すと必ず100%%：%j', (uses) => {
    const result = of(...uses);
    if (result.kind !== 'ok') throw new Error(result.kind);
    expect(result.tenths.reduce((a, b) => a + b)).toBe(1000);
    expect(result.exact.reduce((a, b) => a + b)).toBeCloseTo(100, 9);
  });

  test('支出0円', () => {
    expect(of(0, 0, 0, 0, 0, 0, 0)).toEqual({ kind: 'zero' });
  });

  test.each(['読めない', '不明', 'ページが無い'])(
    '「%s」が1つあれば、残りだけで100%%にしない',
    (state) => {
      expect(of(5, state, 5, 0, 0, 0, 0)).toEqual({ kind: 'unknown', names: ['組織活動'] });
    },
  );

  test('項目が全部分かっても、支出の総額が不明なら割合を出さない', () => {
    const g = group('党', 1, '不明', [1, 1, 0, 0, 0, 0, 0]);
    expect(useShares(g)).toEqual({ kind: 'unknown', names: ['支出の総額'] });
  });

  test('足した額が、どちらかの総額と違えば割合を出さない', () => {
    const g = group('党', 1, 10, [5, 5, 0, 0, 0, 0, 0]);
    expect(useShares(g).kind).toBe('ok');
    expect(useShares({ ...g, expense: num(11) }).kind).toBe('different');
    expect(useShares({ ...g, usesTotal: num(11) }).kind).toBe('different');
    expect(useShares(group('党', 1, 10, [0, 0, 0, 0, 0, 0, 0])).kind).toBe('different');
  });

  test('空欄は0円として扱い、マイナスは割合にしない', () => {
    expect(of(5, '空欄', 5, 0, 0, 0, 0).kind).toBe('ok');
    expect(of(5, -1, 5, 0, 0, 0, 0).kind).toBe('unknown');
  });

  test('小さくて0.0%になる項目は、そう書く', () => {
    expect(percent(0, 1)).toBe('0.1%未満');
    expect(percent(0, 0)).toBe('0.0%');
  });
});

describe('収入の内訳の割合', () => {
  const of = (income: number | string, ...sources: (number | string)[]) =>
    sourceShares(group('党', income, 1, undefined, 'R7', sources));

  test('足すと必ず100%で、空欄は0円', () => {
    for (const parts of [
      [1, 1, 1, 0, 0, 0, 0],
      [1, '空欄', 1, 0, 0, 0, 1],
      [0, 0, 0, 0, 0, 0, 3],
    ]) {
      const result = of(3, ...parts);
      if (result.kind !== 'ok') throw new Error(result.kind);
      expect(result.tenths.reduce((a, b) => a + b)).toBe(1000);
    }
  });

  test('収入が0円なら、割合は無い', () => {
    expect(of(0, 0, 0, 0, 0, 0, 0, 0)).toEqual({ kind: 'zero' });
  });

  test('分からない項目だけを名指しし、引き算の残りは理由に数えない', () => {
    expect(of(9, 1, '不明', 1, 1, '読めない', '要確認', '計算できない')).toEqual({
      kind: 'unknown',
      names: ['会社・団体の寄附', '事業収入', '政党交付金'],
    });
    expect(of(9, 1, '空欄', 1, 1, '空欄', 1, '計算できない')).toEqual({
      kind: 'unknown',
      names: ['事業収入'],
    });
    expect(of('不明', 1, 1, 1, 1, 1, 1, '計算できない')).toEqual({
      kind: 'unknown',
      names: ['本年の収入'],
    });
  });

  test('内訳が収入より多いか、足した額が違えば、割合を出さない', () => {
    expect(of(4, 1, 1, 1, 1, 1, 0, '数字の食い違い')).toEqual({ kind: 'different' });
    expect(of(4, 1, 1, 1, 1, 1, 0, 1)).toEqual({ kind: 'different' });
  });
});

describe('印', () => {
  const labels = (result: string) => {
    const g = group('党', 1, 1);
    g.checks = [{ name: '前の年からの繰越し', result, numbers: [] }];
    return marks(g);
  };

  test('合わない・計算できないには、理由つきの印が付く', () => {
    expect(labels('合わない').map((m) => m.label)).toEqual(['数字の食い違い', '未確認']);
    expect(labels('合わない')[0]?.reason).toContain('前の年からの繰越し');
    expect(labels('計算できない').map((m) => m.label)).toEqual(['計算できない', '未確認']);
    expect(labels('合う').map((m) => m.label)).toEqual(['未確認']);
    expect(labels('前の年の数字がこのアプリに無いので、比べていない').map((m) => m.label)).toEqual([
      '未確認',
    ]);
  });

  test('未確認が消えるのは、全部の数字を確認したときだけ', () => {
    const g = group('党', 1, 1);
    const all = [
      g.income,
      g.carried,
      g.expense,
      g.next,
      g.usesTotal,
      ...g.uses,
      ...g.sources,
      g.rest,
    ];
    for (const n of all) n.status = '確認済み';
    expect(marks(g)).toEqual([]);
    // 直した数字も、人が見た数字
    for (const [i, n] of all.entries()) n.status = i % 2 ? '直した' : '確認済み';
    expect(marks(g)).toEqual([]);
    g.income.status = '知らない言葉';
    expect(marks(g).map((m) => m.label)).toEqual(['未確認']);
    for (const n of all) n.status = '確認済み';
    for (const n of all) {
      n.status = '未確認';
      expect(marks(g).map((m) => m.label)).toEqual(['未確認']);
      n.status = '確認済み';
    }
  });
});

test('「不明」は、報告書にそう書いてあると分かる言葉にする', () => {
  expect(['不明', '読めない', '空欄', 0].map((v) => amount(num(v)))).toEqual([
    '報告書に「不明」とある',
    '読めない',
    '空欄',
    '0円',
  ]);
});

test('年の名前', () => {
  expect(yearName('R7')).toBe('令和7年分（2025年）');
});
