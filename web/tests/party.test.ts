// @vitest-environment jsdom
import { beforeEach, describe, expect, test, vi } from 'vitest';
import rawCapitals from '../src/capitals.json';
import { amount, type Group, type Screen, yearName, yen } from '../src/data';
import rawDonations from '../src/donations.json';
import { mount } from '../src/mount';
import type { Report, Reports } from '../src/party';
import rawPolitical from '../src/political.json';
import rawReports from '../src/reports.json';
import { partyAddress, placeOf } from '../src/route';
import raw from '../src/screen.json';
import { donationsOf, group, num, report, reportsOf, screenOf, withoutNames } from './make';

const real: Screen = raw;
const realReports: Reports = rawReports;
const YEARS = ['R7', 'R6', 'R5'];

beforeEach(() => history.replaceState(null, '', location.pathname));

function open(screen: Screen, reports: Reports, address = '') {
  history.replaceState(null, '', address || location.pathname);
  const root = document.createElement('main');
  document.body.replaceChildren(root);
  const [companies, political] = screen === real ? [rawDonations, rawPolitical] : [];
  const none = donationsOf(screen);
  const capitals = screen === real ? rawCapitals : [];
  mount(root, screen, reports, companies ?? none, political ?? none, capitals);
  const all = (selector: string) => [...root.querySelectorAll<HTMLElement>(selector)];
  const text = (selector: string) => all(selector).map((e) => e.textContent);
  const section = (index: number) => {
    const found = all('section')[index];
    if (!found) throw new Error(`${index}番目の区切りが無い`);
    return found;
  };
  return { root, all, text, section };
}
const texts = (root: HTMLElement, selector: string) =>
  [...root.querySelectorAll(selector)].map((e) => e.textContent);
const links = (root: HTMLElement) =>
  [...root.querySelectorAll('a')].map((a) => a.getAttribute('href'));

/** リンクを押すか、前後に移って、画面が変わるのを待つ */
async function move(act: () => void) {
  const moved = new Promise((resolve) =>
    window.addEventListener('hashchange', resolve, { once: true }),
  );
  act();
  await moved;
}

const fundOf = (g: Group, org: string): Group => ({ ...g, org, role: '政治資金団体' });

describe('番地', () => {
  const years = ['R7', 'R6'];
  const parties = ['甲党', '乙/丙党', '100%党'];

  test('党の名前と年だけで決まり、記号のある名前も元に戻る', () => {
    for (const party of parties) {
      expect(placeOf(partyAddress('R6', party), years, parties)).toEqual({
        kind: 'party',
        year: 'R6',
        party,
      });
    }
    expect(placeOf('#R6/甲党', years, parties)).toEqual({
      kind: 'party',
      year: 'R6',
      party: '甲党',
    });
    const place = placeOf('#R7/%E7%94%B2%E5%85%9A', years, parties.toReversed());
    expect(place).toEqual({ kind: 'party', year: 'R7', party: '甲党' });
  });

  test('番地が無ければ、一番新しい年の比べる画面', () => {
    expect(placeOf('', years, parties)).toEqual({ kind: 'compare', year: 'R7' });
    expect(placeOf('#', years, parties)).toEqual({ kind: 'compare', year: 'R7' });
    expect(placeOf('#R6', years, parties)).toEqual({ kind: 'compare', year: 'R6' });
  });

  test.each([
    '#R9',
    '#R9/甲党',
    '#R7/丁党',
    '#R7/',
    '#R7/甲党/',
    '#/甲党',
    '#R7/%E7%94',
    '#R7/100%党',
    '#R7/%',
    '#R7/constructor',
    '#__proto__',
    '#R7/<img src=x onerror=alert(1)>',
  ])('知らない番地・壊れた番地は「見つからない」と戻るリンク：%s', (address) => {
    expect(placeOf(address, years, parties)).toEqual({ kind: 'missing' });
    const screen = screenOf([group('甲党', 1, 1)]);
    const page = open(screen, reportsOf(screen), address);
    expect(page.text('h1')).toEqual(['見つからない']);
    expect(links(page.root)).toEqual(['#R7']);
    expect(page.all('img, section')).toEqual([]);
  });
});

describe('行き来', () => {
  const screen = screenOf([
    group('甲党', 10, 10),
    group('乙党', 90, 90),
    group('甲党', 30, 30, undefined, 'R6'),
    group('乙党', 20, 20, undefined, 'R6'),
  ]);
  const pressed = (page: ReturnType<typeof open>) => page.text('nav [aria-pressed="true"]');

  test('比べる画面→党→年の切り替え→戻る、で前に見ていた年に戻る', async () => {
    const page = open(screen, reportsOf(screen));
    page.all('nav button')[1]?.click();
    expect(location.hash).toBe('#R6');
    expect(page.text('section:first-of-type .name strong')).toEqual(['甲党', '乙党']);

    const link = page.all('section:last-of-type a.party')[1];
    link?.focus();
    await move(() => link?.click());
    expect(page.text('h1')).toEqual(['乙党']);
    expect(document.title).toContain('乙党 令和6年分');
    expect(document.activeElement?.tagName).toBe('H1');
    expect(pressed(page)).toEqual(['令和6年分（2024年）']);

    page.all('nav button')[0]?.click();
    expect(decodeURIComponent(location.hash)).toBe('#R7/乙党');
    expect(page.text('h1')).toEqual(['乙党']);
    expect(document.activeElement?.textContent).toBe('令和7年分（2025年）');
    expect(page.text('.totals .total')[0]).toBe(amount(num(90)));

    await move(() => history.back());
    expect([page.text('h1'), pressed(page)]).toEqual([['乙党'], ['令和6年分（2024年）']]);
    await move(() => history.back());
    expect(page.text('h1')).toEqual(['政党のお金を見比べる']);
    expect(pressed(page)).toEqual(['令和6年分（2024年）']);
    // 押した所（支出の側の乙党）に戻る
    expect(document.activeElement).toBe(page.all('section:last-of-type a.party')[1]);
    await move(() => history.forward());
    expect(page.text('h1')).toEqual(['乙党']);
  });

  test('再読み込みしても同じ党・同じ年が出て、戻るリンクは同じ年の比べる画面', async () => {
    const page = open(screen, reportsOf(screen), partyAddress('R6', '甲党'));
    expect(page.text('h1')).toEqual(['甲党']);
    const back = page.all('header a')[0];
    expect(back?.getAttribute('href')).toBe('#R6');
    await move(() => back?.click());
    expect(page.text('h1')).toEqual(['政党のお金を見比べる']);
    expect(pressed(page)).toEqual(['令和6年分（2024年）']);
  });

  test('党の画面で再読み込みしてから戻っても、押した所に戻る', async () => {
    const page = open(screen, reportsOf(screen));
    // 令和7年分は、収入も支出も乙党・甲党の順。支出の側の甲党を押す
    const link = page.all('a.party')[3];
    await move(() => link?.click());
    const again = open(screen, reportsOf(screen), location.hash);
    await move(() => history.back());
    expect(document.activeElement).toBe(again.all('a.party')[3]);
  });

  test.each(['', '#R7', partyAddress('R7', '甲党')])(
    '今見ている年をもう一度押しても、履歴は増えない：%s',
    (address) => {
      const page = open(screen, reportsOf(screen), address);
      const push = vi.spyOn(history, 'pushState');
      page.all('nav button')[0]?.click();
      page.all('nav button')[0]?.click();
      expect(push).not.toHaveBeenCalled();
      page.all('nav button')[1]?.click();
      expect(push).toHaveBeenCalledTimes(1);
      push.mockRestore();
    },
  );

  test('戻って年だけが替わると年のボタン、党だけが替わると見出しに、キーボードの位置が移る', async () => {
    const page = open(screen, reportsOf(screen), '#R7');
    page.all('nav button')[1]?.click();
    await move(() => history.back());
    expect(document.activeElement).toBe(page.all('nav button')[0]);
    location.hash = partyAddress('R7', '甲党');
    await move(() => {});
    await move(() => {
      location.hash = partyAddress('R7', '乙党');
    });
    expect(document.activeElement).toBe(page.all('h1')[0]);
    expect(page.text('h1')).toEqual(['乙党']);
  });

  test('画面が替わると、前の画面の吹き出しは消える', async () => {
    const page = open(screen, reportsOf(screen), '#R7');
    const over = () =>
      page.all('.bar')[0]?.dispatchEvent(new MouseEvent('pointermove', { bubbles: true }));
    const tip = page.all('.tip')[0];
    over();
    expect(tip?.hidden).toBe(false);
    await move(() => {
      location.hash = '#R6';
    });
    expect(tip?.hidden).toBe(true);
  });

  test('党の画面は一番上から、戻ると押した党の名前が見える所から始まる', async () => {
    const page = open(screen, reportsOf(screen));
    const seen: (string | null)[] = [];
    Element.prototype.scrollIntoView = function (this: Element) {
      if (this.isConnected) seen.push(this.textContent); // 前の試しの画面は数えない
    };
    try {
      document.documentElement.scrollTop = 900;
      await move(() => page.all('a.party')[1]?.click());
      expect(document.documentElement.scrollTop).toBe(0);
      expect(seen).toEqual([]);
      await move(() => history.back());
      expect(seen).toEqual(['甲党']);
    } finally {
      Reflect.deleteProperty(Element.prototype, 'scrollIntoView');
    }
  });

  test('金額が変わって並びがずれても、戻った先は同じ党', async () => {
    const page = open(screen, reportsOf(screen)); // 乙党・甲党の順
    await move(() => page.all('a.party')[1]?.click());
    const changed = screenOf([group('甲党', 99, 99), group('乙党', 90, 90)]);
    const again = open(changed, reportsOf(changed), location.hash);
    await move(() => history.back());
    expect(again.text('a.party').slice(0, 2)).toEqual(['甲党', '乙党']);
    expect(document.activeElement).toBe(again.all('a.party')[0]);
  });

  test('「見つからない」から別の「見つからない」に移ると、見出しに位置が移る', async () => {
    const page = open(screen, reportsOf(screen), '#R9');
    await move(() => {
      location.hash = '#R8';
    });
    expect(document.activeElement).toBe(page.all('h1')[0]);
  });

  test('党の画面で年だけが戻ると、年のボタンに位置が移る', async () => {
    const page = open(screen, reportsOf(screen), partyAddress('R7', '甲党'));
    page.all('nav button')[1]?.click();
    await move(() => history.back());
    expect(document.activeElement).toBe(page.all('nav button')[0]);
  });

  test('「比べる画面へ」のリンクで戻ると、見ていた党の名前の所に出る', async () => {
    const page = open(screen, reportsOf(screen), partyAddress('R7', '甲党'));
    await move(() => page.all('header a')[0]?.click());
    expect(document.activeElement).toBe(page.all('a.party')[1]);
  });

  test('党の名前は、キーボードで押せるリンク', () => {
    const page = open(screen, reportsOf(screen));
    const names = page.all('a.party');
    expect(names).toHaveLength(4);
    for (const name of names) {
      expect(name.getAttribute('href')).toBe(partyAddress('R7', name.textContent ?? ''));
      expect(name.hasAttribute('tabindex')).toBe(false);
      expect(name.hasAttribute('target')).toBe(false);
    }
  });
});

describe('その年のお金', () => {
  test('本部と政治資金団体は別々に出て、足した数字は無い', () => {
    const screen = screenOf([
      group('甲党', 1_000_000_000, 700_000_000),
      { ...fundOf(group('甲協会', 230_000_000, 110_000_000), '甲協会'), party: '甲党' },
    ]);
    const page = open(screen, reportsOf(screen), partyAddress('R7', '甲党'));
    const money = page.section(0);
    expect(texts(money, 'h3')).toEqual(['政党本部（甲党）', '政治資金団体（甲協会）']);
    expect(texts(money, 'dt').slice(0, 4)).toEqual([
      '本年の収入',
      '支出',
      '前の年からの繰越し',
      '次の年への繰越し',
    ]);
    expect(texts(money, '.total')).toEqual([
      ...['10.0億円', '7.0億円', amount(num(5)), amount(num(6))],
      ...['2.3億円', '1.1億円', amount(num(5)), amount(num(6))],
    ]);
    expect(money.textContent).toContain('1,000,000,000円 PDF 2ページ');
    for (const sum of ['12.3億円', '1,230,000,000', '8.1億円', '810,000,000']) {
      expect(page.root.textContent).not.toContain(sum);
    }
    // 2つの団体の棒は、同じものさし
    const sizes = [...money.querySelectorAll<HTMLElement>('.fill')].map((f) =>
      Number(f.style.getPropertyValue('--size')),
    );
    expect(sizes).toEqual([1, 0.7, 0.23, 0.11]);
  });

  test('政治資金団体が無い党では、一覧に無いと出る', () => {
    const screen = screenOf([group('甲党', 1, 1), fundOf(group('乙協会', 1, 1), '乙協会')]);
    const page = open(screen, reportsOf(screen), partyAddress('R7', '甲党'));
    expect(texts(page.section(0), '.nothing')).toEqual(['政治資金団体は一覧に無い']);
    expect(texts(page.section(4), '.nothing')).toContain('政治資金団体は、どの年の一覧にも無い');
    expect(page.text('.scope')).toEqual(['政党本部と政治資金団体の分だけ。支部の分は含まない']);
    expect(page.root.textContent).not.toContain('乙協会');
  });

  test.each([
    ['不明', '報告書に「不明」とある'],
    ['読めない', '読めない'],
    ['空欄', '空欄'],
  ])('「%s」は0円と違って見え、割合を出せない理由が出る', (state, shown) => {
    const screen = screenOf([group('甲党', state, 0)]);
    const money = open(screen, reportsOf(screen), partyAddress('R7', '甲党')).section(0);
    const totals = [...money.querySelectorAll('.total')];
    expect(totals.map((t) => t.textContent).slice(0, 2)).toEqual([shown, '0円']);
    expect(totals.map((t) => t.classList.contains('missing')).slice(0, 2)).toEqual([true, false]);
    expect(texts(money, '.noband')).toEqual([
      expect.stringContaining('計算できない（金額が分からない項目：'),
      '支出が0円なので、割合はありません',
    ]);
    expect(money.textContent).not.toContain('null');
  });

  test('印と理由は、その年のその団体の分だけ出る', () => {
    const bad = (name: string, result: string) => [{ name, result, numbers: [] }];
    const screen = screenOf([
      { ...group('甲党', 1, 1), checks: bad('今年の検算', '合わない') },
      { ...group('甲党', 1, 1, undefined, 'R6'), checks: bad('前の年の検算', '計算できない') },
      { ...group('乙党', 1, 1), checks: bad('ほかの党の検算', '合わない') },
    ]);
    const page = open(screen, reportsOf(screen), partyAddress('R7', '甲党'));
    expect(texts(page.section(0), '.mark')).toEqual(['数字の食い違い', '未確認']);
    expect(texts(page.section(0), '.why')[0]).toContain('「今年の検算」が合いません');
    expect(page.root.textContent).not.toMatch(/前の年の検算|ほかの党の検算/);
  });
});

describe('寄附・交付金', () => {
  const donation = (value: number | string, own: Partial<Report>, count = 3) => {
    const screen = screenOf([group('甲党', 100, 100, [0, 0, 0, 0, 0, value, 0])]);
    const main = { ...report('R7', '甲党', undefined, undefined, undefined, count), ...own };
    return open(screen, reportsOf(screen, [main]), partyAddress('R7', '甲党')).section(3);
  };

  test('いくつかの PDF にまたがっても、始まりのページが全部出る', () => {
    const section = donation(123_456_789, {
      transfers: [
        { part: 2, page: 73 },
        { part: 3, page: 1 },
      ],
      activities: [{ part: 1, page: 5 }],
    });
    expect(texts(section, 'h2')).toEqual(['寄附・交付金（支部のほか、別の団体への寄附も入る）']);
    expect(texts(section, '.total')).toEqual(['1.2億円 123,456,789円 PDF 9ページ']);
    expect(links(section)).toEqual([
      'https://www.soumu.go.jp/a.pdf#page=9',
      'https://www.soumu.go.jp/R7-2.pdf#page=73',
      'https://www.soumu.go.jp/R7-3.pdf#page=1',
      'https://www.soumu.go.jp/R7-1.pdf#page=5',
    ]);
    expect(section.textContent).not.toContain('見つからない');
  });

  test('その16が無いと、見つからないと出て、その15へのリンクがある', () => {
    const section = donation(500, { activities: [{ part: 1, page: 30 }] });
    expect(texts(section, '.starts li')).toEqual([
      '本部・支部への交付金の行き先（その16）：このページは見つからない',
      '政治活動費の内訳（その15）：1番目の PDF の30ページ',
    ]);
  });

  test('だれに渡したかは読んでいないと言い、様式の番号の意味と、帯と同じ額だと分かる', () => {
    const text = donation(500, {}).textContent;
    expect(text).toContain('だれに渡したかは、このアプリでは読んでいません');
    expect(text).toContain('「その16」「その15」は、報告書の様式の番号です');
    expect(text).toContain('その15には、寄附のほかの政治活動費も載っています');
    expect(text).toContain('それぞれの PDF の中で、その様式が始まるページ');
    expect(text).toContain('「支部などへの寄附・交付金」と同じ額');
  });

  test('0円の団体では、ページが無くても、欠けたようには言わない', () => {
    const rows = texts(donation(0, {}), '.starts li');
    expect(rows).toEqual([
      '本部・支部への交付金の行き先（その16）：0円で、このページも無い',
      // 寄附が0円でも、ほかの政治活動費があれば、その15は欠けているかもしれない
      '政治活動費の内訳（その15）：このページは見つからない',
    ]);
    for (const value of [1, '読めない', '空欄']) {
      expect(texts(donation(value, {}), '.starts li')[0]).toContain('このページは見つからない');
    }
    const linked = donation(0, { activities: [{ part: 1, page: 7 }] });
    expect(texts(linked, '.starts li')[1]).toContain('1番目の PDF の7ページ');
  });

  test('その15は、支出の全部が0円のときだけ「0円で、無い」と言う', () => {
    const last = (expense: number | string) => {
      const screen = screenOf([group('甲党', 0, expense, [expense, 0, 0, 0, 0, 0, 0])]);
      const page = open(screen, reportsOf(screen), partyAddress('R7', '甲党'));
      return texts(page.section(3), '.starts li')[1];
    };
    expect(last(0)).toBe('政治活動費の内訳（その15）：支出が0円で、このページも無い');
    for (const expense of [1, '読めない', '空欄']) {
      expect(last(expense)).toBe('政治活動費の内訳（その15）：このページは見つからない');
    }
  });

  test('0円と、金額が分からないのを分ける', () => {
    expect(texts(donation(0, {}), '.total')).toEqual(['0円 0円 PDF 9ページ']);
    const unknown = donation('読めない', {});
    expect(texts(unknown, '.total')).toEqual(['読めない PDF 9ページ']);
    expect(unknown.querySelector('.total .missing')).not.toBeNull();
    expect(donation(0, {}).querySelector('.total .missing')).toBeNull();
  });
});

describe('3年分の移り変わり', () => {
  test('古い年から並び、同じものさしで、無い年と分からない金額に棒は無い', () => {
    const g = (income: number | string, expense: number, year: string) =>
      group('甲党', income, expense, undefined, year);
    const screen = screenOf([g(400, 100, 'R7'), g('読めない', 200, 'R6')], YEARS);
    const section = open(screen, reportsOf(screen), partyAddress('R7', '甲党')).section(4);
    const [income, expense] = [...section.querySelectorAll<HTMLElement>('.trend')];
    if (!income || !expense) throw new Error('棒が無い');
    expect(texts(income, 'li')).toEqual([
      '令和5年分（2023年）一覧に無い',
      '令和6年分（2024年）読めない',
      `令和7年分（2025年）${amount(num(400))}`,
    ]);
    const sizes = (root: HTMLElement) =>
      [...root.querySelectorAll('li')].map(
        (li) => li.querySelector<HTMLElement>('.fill')?.style.getPropertyValue('--size') ?? null,
      );
    expect(sizes(income)).toEqual([null, null, '1']);
    expect(sizes(expense)).toEqual([null, '0.5', '0.25']);
    expect(texts(section, 'tbody tr').map((t) => t?.replace(' 未確認', ''))).toEqual([
      '令和5年分（2023年）一覧に無い一覧に無い一覧に無い',
      '令和6年分（2024年）読めない PDF 2ページ200円 PDF 2ページ6円 PDF 2ページ',
      '令和7年分（2025年）400円 PDF 2ページ100円 PDF 2ページ6円 PDF 2ページ',
    ]);
    expect(section.textContent).not.toContain('0円 PDF 0');
  });

  test('表の年ごとに、その年の印が付く', () => {
    const now = group('甲党', 1, 1);
    const before = group('甲党', 1, 1, undefined, 'R6');
    before.checks = [{ name: '検算', result: '計算できない', numbers: [] }];
    const screen = screenOf([now, before], YEARS);
    const section = open(screen, reportsOf(screen), partyAddress('R7', '甲党')).section(4);
    const rows = [...section.querySelectorAll<HTMLElement>('tbody tr')];
    expect(rows.map((r) => texts(r, '.mark'))).toEqual([
      [],
      ['計算できない', '未確認'],
      ['未確認'],
    ]);
    expect(section.textContent).toContain('印の理由は、その年に替えると');
  });

  test('本部と政治資金団体は別のグラフで、ものさしも別', () => {
    const screen = screenOf([
      group('甲党', 1000, 1000),
      { ...fundOf(group('甲協会', 10, 5), '甲協会'), party: '甲党' },
    ]);
    const section = open(screen, reportsOf(screen), partyAddress('R7', '甲党')).section(4);
    const orgs = [...section.querySelectorAll<HTMLElement>('.org')];
    expect(orgs.map((o) => texts(o, 'h3')[0])).toEqual([
      '政党本部（甲党）',
      '政治資金団体（甲協会）',
    ]);
    const first = orgs.map((o) =>
      o.querySelector<HTMLElement>('.fill')?.style.getPropertyValue('--size'),
    );
    expect(first).toEqual(['1', '1']);
  });
});

describe('元の報告書', () => {
  test('何番目かと中身の説明が並び、説明の無い1つだけの PDF も出る', () => {
    const screen = screenOf([group('甲党', 1, 1)]);
    const more = [report('R7', '甲党', '使途等報告書', '政党本部', '甲党', 2)];
    const page = open(screen, reportsOf(screen, more), partyAddress('R7', '甲党'));
    const section = page.section(6);
    expect(texts(section, '.files li')).toEqual([
      '1番目／全部で1個 中身の説明は、一覧に無い',
      '1番目／全部で2個 支出(1)',
      '2番目／全部で2個 支出(2)',
    ]);
    expect(texts(section, '.nothing')).toEqual(['政治資金団体の収支報告書は一覧に無い']);
    for (const words of [
      '保存とリンクだけで、中身は読んでいません',
      '個人の名前と住所が載っています',
      '総務省の公表は3年間なので、開けなくなることがあります',
      'この画面の数字は、収支報告書のものです',
    ]) {
      expect(section.textContent).toContain(words);
    }
  });

  test('使途等報告書だけある党と、どちらも無い党も開き、0円に見えない', () => {
    const screen = screenOf([group('甲党', 1, 1, undefined, 'R6')]);
    const more = [report('R7', '甲党', '使途等報告書')];
    const page = open(screen, reportsOf(screen, more), partyAddress('R7', '甲党'));
    expect(texts(page.section(0), '.nothing')[0]).toBe('この年の収支報告書は一覧に無い');
    expect(page.section(0).textContent).not.toMatch(/\d円/);
    expect(texts(page.section(6), '.files li')).toHaveLength(1);
    expect(texts(page.section(6), '.nothing')).toContain('この年の収支報告書は一覧に無い');
    expect(page.all('.legend')).toEqual([]);
    page.all('nav button')[1]?.click();
    expect(texts(page.section(0), '.colors .legend')).toEqual([
      screen.sources.join(''),
      screen.uses.join(''),
    ]);
    expect(texts(page.section(6), '.nothing')).toContain('この年の使途等報告書は一覧に無い');
  });
});

describe('本物のデータ', () => {
  test('比べる画面の党の名前が、詳しい画面につながる', () => {
    for (const year of real.years) {
      const groups = real.groups.filter((g) => g.year === year);
      const names = open(real, realReports, `#${year}`).all('a.party');
      expect(names).toHaveLength(groups.length * 2);
      expect(new Set(names.map((a) => a.textContent))).toEqual(new Set(groups.map((g) => g.party)));
      for (const name of names) {
        expect(name.getAttribute('href')).toBe(partyAddress(year, name.textContent ?? ''));
      }
    }
  });

  const count = { empty: 0, both: 0, files: [] as string[] };
  const sources = new Set(rawCapitals.map((c) => c.source));
  test.each(real.years)(
    '%s は13党が全部開き、比べる画面と同じ数字で、リンクは総務省の PDF と資本金の出典だけ',
    (year) => {
      const words = new RegExp(['違' + '反', '不' + '正', '違' + '法', 'すぎ'].join('|'));
      expect(realReports.years).toEqual(real.years);
      expect(realReports.parties).toHaveLength(13);
      for (const party of realReports.parties) {
        const page = open(real, realReports, partyAddress(year, party));
        expect(page.text('h1')).toEqual([party]);
        const html = page.root.innerHTML;
        expect(html).not.toMatch(/undefined|NaN|null|\[object/);
        expect(withoutNames(html)).not.toMatch(words);
        const groups = real.groups.filter((g) => g.year === year && g.party === party);
        if (groups.length === 0) {
          count.empty += 1;
          expect(page.section(0).textContent).toContain('この年の収支報告書は一覧に無い');
          expect(page.section(0).textContent).not.toMatch(/\d億?円/);
        }
        if (groups.length === 2) count.both += 1;
        const shown = texts(page.section(0), '.totals');
        expect(shown).toHaveLength(groups.length);
        for (const g of groups) {
          const own = shown.find((t) => t?.includes(amount(g.income, yen)));
          for (const n of [g.income, g.expense, g.carried, g.next]) {
            expect(own).toContain(amount(n));
            expect(own).toContain(amount(n, yen));
          }
        }
        const pdfs = page.all('a[target]');
        const good = /^https:\/\/www\.soumu\.go\.jp\/[\w/-]+\.pdf(#page=\d+)?$/;
        const outside = pdfs.filter((a) => !good.test(a.getAttribute('href') ?? ''));
        const unknown = outside.filter(
          (a) => !sources.has(a.getAttribute('href') ?? '') || a.closest('.concerns') === null,
        );
        expect(unknown).toHaveLength(0);
        expect(pdfs.filter((a) => a.getAttribute('rel') !== 'noopener noreferrer')).toEqual([]);
        expect(page.all('a:not([target])')).toHaveLength(1); // 比べる画面へ戻るリンク
        count.files.push(...page.all('.files a').map((a) => a.getAttribute('href') ?? ''));
      }
    },
  );

  test('39通りの報告書を足すと504で、数字の無い党・年は5つ', () => {
    expect([count.empty, count.both]).toEqual([5, 9]);
    expect(count.files).toHaveLength(504);
    expect(new Set(count.files).size).toBe(504);
  });

  test('行き先のページが無い9つは「見つからない」と出て、その15へ行ける', () => {
    const missing: string[] = [];
    for (const g of real.groups) {
      const section = open(real, realReports, partyAddress(g.year, g.party)).section(3);
      const own = [...section.querySelectorAll<HTMLElement>('.org')].find((o) =>
        o.querySelector('h3')?.textContent?.startsWith(g.role),
      );
      const [transfers, activities] = own?.querySelectorAll<HTMLElement>('.starts li') ?? [];
      if (!transfers || !activities) throw new Error('行が無い');
      const value = g.uses.find((u) => u.name.includes('交付金'))?.value;
      if (value !== 0 && links(transfers).length === 0) {
        expect(transfers.textContent).toContain('このページは見つからない');
        expect(links(activities)).toHaveLength(1);
        missing.push(`${g.year} ${g.org}`);
      }
      if (g.org === '自由民主党本部') expect(links(transfers)).toHaveLength(3);
    }
    expect(missing).toHaveLength(9);
  });
});

test('年の名前は、番地の年から決まる', () => {
  expect(yearName('R5')).toBe('令和5年分（2023年）');
});
