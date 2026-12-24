import {
  amount,
  type Group,
  marks,
  type Num,
  percent,
  ranked,
  type Screen,
  shares,
  yearName,
  yen,
} from './data';

type Child = Node | string;

/** 部品を1つ作る。文字は文字のまま入れる（HTML として読まない） */
function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attributes: Record<string, string>,
  ...children: Child[]
): HTMLElementTagNameMap[K] {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
  element.append(...children);
  return element;
}

function source(n: Num, attributes: Record<string, string>, ...children: Child[]) {
  return h(
    'a',
    { href: n.source, target: '_blank', rel: 'noopener noreferrer', ...attributes },
    ...children,
  );
}

const pageLink = (n: Num) => source(n, {}, `PDF ${n.page}ページ`);

function nameCell(g: Group): HTMLElement {
  return h(
    'div',
    { class: 'name' },
    h('strong', {}, g.party),
    h('span', {}, g.role === '政党本部' ? '政党本部' : `政治資金団体（${g.org}）`),
    h(
      'span',
      { class: 'marks' },
      ...marks(g).map((m) =>
        h('span', { class: m.strong ? 'mark strong' : 'mark', title: m.reason }, m.label),
      ),
    ),
  );
}

/** 総額の棒。押すと、その数字が載っている PDF のページが開く */
function bar(g: Group, n: Num, what: string, max: number): HTMLElement {
  const label = `${g.org} ${what} ${amount(n)}。総務省の PDF の${n.page}ページを開く`;
  const text = h('span', { class: n.value === null ? 'amount missing' : 'amount' }, amount(n));
  const link = source(n, { class: 'bar', 'aria-label': label });
  link.dataset.tip = `${what} ${amount(n, yen)}\n押すと PDF の${n.page}ページを開く`;
  if (n.value !== null && n.value > 0) {
    const fill = h('span', { class: 'fill' });
    fill.style.setProperty('--size', String(n.value / max));
    link.append(fill);
  }
  link.append(text);
  return link;
}

/** 使い道の帯。項目の順と色は、どの党・どの年でも同じ */
function band(g: Group): HTMLElement {
  const result = shares(g);
  if (result.kind === 'zero')
    return h('p', { class: 'noband' }, '支出が0円なので、割合はありません');
  if (result.kind === 'different') {
    return h('p', { class: 'noband' }, '使い道を足した額と支出の総額が違うので、割合は出しません');
  }
  if (result.kind === 'unknown') {
    return h(
      'p',
      { class: 'noband' },
      `計算できない（金額が分からない項目：${result.names.join('、')}）`,
    );
  }
  const parts = g.uses.map((u, i) => ({
    ...u,
    slot: i + 1,
    width: result.exact[i] ?? 0,
    text: percent(result.tenths[i] ?? 0, u.value ?? 0),
  }));
  const link = source(g.usesTotal, {
    class: 'band',
    'aria-label': `${g.org} 支出の使い道 ${parts.map((p) => `${p.name} ${p.text}`).join('、')}。総務省の PDF の${g.usesTotal.page}ページを開く`,
  });
  for (const p of parts) {
    if (p.width === 0) continue;
    const part = h(
      'span',
      { class: `part use${p.slot}` },
      p.width >= 9 ? `${Math.round(p.width)}%` : '',
    );
    part.style.flexGrow = String(p.width);
    part.dataset.share = String(p.width);
    part.dataset.tip = `${p.name}\n${amount(p, yen)}（${p.text}）`;
    link.append(part);
  }
  return link;
}

function numberRow(name: string, n: Num, share?: string): HTMLElement {
  return h(
    'tr',
    {},
    h('th', { scope: 'row' }, name),
    h('td', {}, amount(n, yen)),
    ...(share === undefined ? [] : [h('td', {}, share)]),
    h('td', {}, n.status),
    h('td', {}, n.checked),
    h('td', {}, pageLink(n)),
  );
}

function table(heads: string[], rows: HTMLElement[]): HTMLElement {
  return h(
    'div',
    { class: 'scroll' },
    h(
      'table',
      {},
      h('thead', {}, h('tr', {}, ...heads.map((x) => h('th', { scope: 'col' }, x)))),
      h('tbody', {}, ...rows),
    ),
  );
}

/** 印の理由と、検算の結果。合わない所は、比べた数字を全部並べる */
function reasons(g: Group): HTMLElement {
  return h(
    'div',
    { class: 'reasons' },
    h('ul', {}, ...marks(g).map((m) => h('li', {}, h('strong', {}, m.label), `：${m.reason}`))),
    h('h4', {}, '検算の結果'),
    h(
      'ul',
      {},
      ...g.checks.map((c) =>
        h(
          'li',
          {},
          `${c.name}：${c.result}`,
          ...(c.result === '合わない'
            ? [
                h(
                  'ul',
                  {},
                  ...c.numbers.map((n) =>
                    h('li', {}, `${yearName(n.year)} ${n.item} ${amount(n, yen)} `, pageLink(n)),
                  ),
                ),
              ]
            : []),
        ),
      ),
    ),
  );
}

function detail(g: Group, content: HTMLElement): HTMLElement {
  return h('details', {}, h('summary', {}, '1円までの金額・理由・出典'), content, reasons(g));
}

const HEADS = ['金額', '確認の状態', '検算', '出典'];

function incomeRow(g: Group, max: number): HTMLElement {
  return h(
    'li',
    { class: 'row' },
    nameCell(g),
    bar(g, g.income, '本年の収入', max),
    h(
      'p',
      { class: 'carried' },
      h('span', {}, `前の年からの繰越し ${amount(g.carried)}`),
      h('span', {}, `次の年への繰越し ${amount(g.next)}`),
    ),
    detail(
      g,
      table(
        ['項目', ...HEADS],
        [
          numberRow('本年の収入', g.income),
          numberRow('前の年からの繰越し', g.carried),
          numberRow('次の年への繰越し', g.next),
        ],
      ),
    ),
  );
}

function expenseRow(g: Group, max: number): HTMLElement {
  const result = shares(g);
  const share = (i: number, value: number | null) =>
    result.kind === 'ok' ? percent(result.tenths[i] ?? 0, value ?? 0) : '—';
  return h(
    'li',
    { class: 'row' },
    nameCell(g),
    bar(g, g.expense, '支出', max),
    band(g),
    detail(
      g,
      table(
        ['項目', '金額', '割合', '確認の状態', '検算', '出典'],
        [
          ...g.uses.map((u, i) => numberRow(u.name, u, share(i, u.value))),
          numberRow('支出の総額', g.expense, result.kind === 'ok' ? '100.0%' : '—'),
        ],
      ),
    ),
  );
}

function section(title: string, note: string, extra: Child[], rows: HTMLElement[]): HTMLElement {
  return h(
    'section',
    { 'aria-label': title },
    h('h2', {}, title),
    h('p', { class: 'note' }, note),
    ...extra,
    h('ol', { class: 'rows' }, ...rows),
  );
}

/** 1つの年の、収入と支出。棒の長さのものさしは、収入と支出で同じにする */
export function yearView(screen: Screen, year: string): HTMLElement {
  const groups = screen.groups.filter((g) => g.year === year);
  const max = Math.max(1, ...groups.flatMap((g) => [g.income.value ?? 0, g.expense.value ?? 0]));
  const legend = h(
    'ul',
    { class: 'legend', 'aria-label': '使い道の色' },
    ...screen.uses.map((name, i) => h('li', {}, h('span', { class: `key use${i + 1}` }), name)),
  );
  return h(
    'div',
    {},
    section(
      '収入の総額',
      '1年間に入ったお金です。前の年から繰り越したお金は棒に入れず、右に数字で出しています。',
      [],
      ranked(groups, 'income').map((g) => incomeRow(g, max)),
    ),
    section(
      '支出の総額と使い道',
      '棒が1年間に使ったお金、右の帯が使い道の割合です。棒の長さは収入の棒と同じものさしです。',
      [legend],
      ranked(groups, 'expense').map((g) => expenseRow(g, max)),
    ),
  );
}

export function mount(root: HTMLElement, screen: Screen): void {
  const body = h('div', { id: 'year' });
  const buttons = screen.years.map((year) => h('button', { type: 'button' }, yearName(year)));
  const show = (index: number) => {
    const year = screen.years[index];
    if (year === undefined) throw new Error('見せる年がありません');
    buttons.forEach((b, i) => {
      b.setAttribute('aria-pressed', String(i === index));
    });
    body.replaceChildren(yearView(screen, year));
  };
  buttons.forEach((b, i) => {
    b.addEventListener('click', () => show(i));
  });
  root.replaceChildren(
    h(
      'header',
      {},
      h('h1', {}, '政党のお金を見比べる'),
      h(
        'p',
        {},
        '総務省が公表した収支報告書の数字です。棒や帯を押すと、元の PDF の同じページが開きます。',
      ),
      h('p', { class: 'scope' }, '政党本部と政治資金団体の分だけ。支部の分は含まない'),
      h(
        'p',
        {},
        '同じ党の本部と政治資金団体は、互いにお金をやり取りすることがあります。2本の棒を足しても、党全体の額にはなりません。',
      ),
    ),
    h('nav', { 'aria-label': '見る年' }, ...buttons),
    body,
  );
  show(0);
  tips(root);
}

/** 棒や帯にさわると、1円までの金額を出す */
function tips(root: HTMLElement): void {
  const tip = h('div', { class: 'tip', hidden: '' });
  root.append(tip);
  const hide = () => {
    tip.hidden = true;
  };
  root.addEventListener('pointermove', (event) => {
    const target = (event.target as Element).closest<HTMLElement>('[data-tip]');
    if (!target) return hide();
    tip.textContent = target.dataset.tip ?? '';
    tip.hidden = false;
    tip.style.left = `${Math.min(event.clientX + 14, window.innerWidth - tip.offsetWidth - 8)}px`;
    tip.style.top = `${Math.min(event.clientY + 16, window.innerHeight - tip.offsetHeight - 8)}px`;
  });
  root.addEventListener('pointerleave', hide);
  root.addEventListener('click', hide);
}
