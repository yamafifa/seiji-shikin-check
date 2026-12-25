import {
  amount,
  type Group,
  marks,
  type Num,
  type Part,
  percent,
  ranked,
  type Screen,
  type Shares,
  sourceShares,
  useShares,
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

/** 金額が載っているページ。いくつかのページにまたがるときは、全部を並べる */
const pageLink = (n: Num) =>
  h(
    'span',
    {},
    source(n, {}, `PDF ${n.page}ページ`),
    ...n.more.flatMap((m) => ['、', source({ ...n, ...m }, {}, `${m.page}ページ`)]),
  );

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

/** 割合を出せないときの理由 */
function noBand(
  result: Exclude<Shares, { kind: 'ok' }>,
  whole: string,
  parts: string,
): HTMLElement {
  const reason =
    result.kind === 'zero'
      ? `${whole}が0円なので、割合はありません`
      : result.kind === 'different'
        ? `${parts}を足した額と${whole}の総額が合わないので、割合は出しません`
        : `計算できない（金額が分からない項目：${result.names.join('、')}）`;
  return h('p', { class: 'noband' }, reason);
}

/** 帯の中の1つ。項目の順と色は、どの党・どの年でも同じ */
function part(element: HTMLElement, p: Part, width: number, text: string, more = ''): HTMLElement {
  if (width >= 9) element.append(`${Math.round(width)}%`);
  element.style.flexGrow = String(width);
  element.dataset.share = String(width);
  element.dataset.tip = `${p.name}\n${amount(p, yen)}（${text}）${more}`;
  return element;
}

/** 使い道の帯。全部が同じページの数字なので、帯の全体が1つのリンク */
function useBand(g: Group): HTMLElement {
  const result = useShares(g);
  if (result.kind !== 'ok') return noBand(result, '支出', '使い道');
  const texts = g.uses.map((u, i) => percent(result.tenths[i] ?? 0, u.value ?? 0));
  const link = source(g.usesTotal, {
    class: 'band',
    'aria-label': `${g.org} 支出の使い道 ${g.uses.map((u, i) => `${u.name} ${texts[i]}`).join('、')}。総務省の PDF の${g.usesTotal.page}ページを開く`,
  });
  g.uses.forEach((u, i) => {
    const width = result.exact[i] ?? 0;
    if (width > 0) {
      link.append(part(h('span', { class: `part use${i + 1}` }), u, width, texts[i] ?? ''));
    }
  });
  return link;
}

/** 収入の内訳の帯。項目ごとに載っているページが違うので、1つずつがリンク */
function sourceBand(g: Group): HTMLElement {
  const result = sourceShares(g);
  if (result.kind !== 'ok') return noBand(result, '収入', '内訳');
  const box = h('div', { class: 'band', role: 'group', 'aria-label': `${g.org} 収入の内訳` });
  [...g.sources, g.rest].forEach((s, i) => {
    const width = result.exact[i] ?? 0;
    if (width === 0) return;
    const text = percent(result.tenths[i] ?? 0, s.value ?? 0);
    const rest = s === g.rest;
    const what = rest ? `本年の収入額が載っている PDF の${s.page}ページ` : `PDF の${s.page}ページ`;
    const others = s.more.map((m) => m.page).join('・');
    const more = `${rest ? '\n本年の収入額から、ほかの内訳を引いた残り' : ''}\n押すと ${what}を開く${others ? `（続きは ${others}ページ）` : ''}`;
    const link = source(s, {
      class: `part ${rest ? 'rest' : `use${i + 1}`}`,
      'aria-label': `${s.name} ${text}${rest ? '（引き算で出した数字）' : ''}。${what}を開く`,
    });
    box.append(part(link, s, width, text, more));
  });
  return box;
}

function numberRow(name: string, n: Num, share: string, from: Child = pageLink(n)): HTMLElement {
  return h(
    'tr',
    {},
    h('th', { scope: 'row' }, name),
    h('td', {}, amount(n, yen)),
    h('td', {}, share),
    h('td', {}, n.status),
    h('td', {}, n.checked),
    h('td', {}, from),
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

function detail(g: Group, ...content: HTMLElement[]): HTMLElement {
  return h('details', {}, h('summary', {}, '1円までの金額・理由・出典'), ...content, reasons(g));
}

const HEADS = ['項目', '金額', '割合', '確認の状態', '検算', '出典'];

/** 引き算に使った数字と、それぞれの出典 */
function subtraction(g: Group): HTMLElement {
  const signs = g.rest.from.map((n, i) =>
    h('li', {}, `${i === 0 ? '' : '− '}${n.item} ${amount(n, yen)} `, pageLink(n)),
  );
  return h(
    'div',
    { class: 'subtraction' },
    h('p', {}, `「${g.rest.name}」は報告書に載っている数字ではなく、次の引き算の答えです。`),
    h('ul', {}, ...signs),
  );
}

const NO_PAGE = [
  '事業収入のページが無い',
  '事業収入のページがあるか分からない',
  '交付先の一覧に無い',
];
const GRANT_CHECK = '政党交付金と総務省の公表額';

/** 政党交付金を、総務省の公表額と比べた結果 */
function grantNote(g: Group): HTMLElement {
  const result = g.checks.find((c) => c.name === GRANT_CHECK)?.result ?? '';
  if (g.published === null) return h('span', {}, `政党交付金：${result}`);
  return h(
    'span',
    {},
    `政党交付金と公表額（${amount(g.published, yen)} `,
    source(g.published, {}, '総務省の表'),
    `）：${result === '計算できない' ? '要確認（報告書の行を読み取れていないか、足しても公表額と同じにならない）' : result}`,
  );
}

function incomeRow(g: Group, max: number): HTMLElement {
  const result = sourceShares(g);
  const share = (i: number, n: Num) =>
    result.kind === 'ok' ? percent(result.tenths[i] ?? 0, n.value ?? 0) : '—';
  return h(
    'li',
    { class: 'row' },
    nameCell(g),
    bar(g, g.income, '本年の収入', max),
    sourceBand(g),
    h(
      'p',
      { class: 'carried' },
      h('span', {}, `前の年からの繰越し ${amount(g.carried)}`),
      h('span', {}, `次の年への繰越し ${amount(g.next)}`),
      grantNote(g),
    ),
    detail(
      g,
      table(HEADS, [
        ...g.sources.map((s, i) =>
          numberRow(
            NO_PAGE.includes(s.method) ? `${s.name}（${s.method}）` : s.name,
            s,
            share(i, s),
            NO_PAGE.includes(s.method)
              ? h('span', {}, '本年の収入額の ', pageLink(s))
              : pageLink(s),
          ),
        ),
        numberRow(
          `${g.rest.name}（引き算）`,
          g.rest,
          share(g.sources.length, g.rest),
          '下の引き算',
        ),
        numberRow('本年の収入', g.income, result.kind === 'ok' ? '100.0%' : '—'),
        numberRow('前の年からの繰越し', g.carried, '—'),
        numberRow('次の年への繰越し', g.next, '—'),
      ]),
      subtraction(g),
    ),
  );
}

function expenseRow(g: Group, max: number): HTMLElement {
  const result = useShares(g);
  const share = (i: number, value: number | null) =>
    result.kind === 'ok' ? percent(result.tenths[i] ?? 0, value ?? 0) : '—';
  return h(
    'li',
    { class: 'row' },
    nameCell(g),
    bar(g, g.expense, '支出', max),
    useBand(g),
    detail(
      g,
      table(HEADS, [
        ...g.uses.map((u, i) => numberRow(u.name, u, share(i, u.value))),
        numberRow('支出の総額', g.expense, result.kind === 'ok' ? '100.0%' : '—'),
      ]),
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
  const legend = (label: string, names: string[], color: (i: number) => string) =>
    h(
      'ul',
      { class: 'legend', 'aria-label': label },
      ...names.map((name, i) => h('li', {}, h('span', { class: `key ${color(i)}` }), name)),
    );
  const last = screen.sources.length - 1;
  return h(
    'div',
    {},
    section(
      '収入の総額と内訳',
      '棒が1年間に入ったお金、右の帯が内訳の割合です。前の年から繰り越したお金は棒に入れず、下に数字で出しています。',
      [
        legend('収入の内訳の色', screen.sources, (i) => (i === last ? 'rest' : `use${i + 1}`)),
        h(
          'p',
          { class: 'note' },
          '政党交付金は、税金から政党に配られるお金です。総務省が公表した額と同じかどうかを、行の下に出しています。「合う」は1円まで同じという意味、「要確認」は、読み取りのせいか、もとの数字が違うのか、まだ分からないという意味です。交付先の一覧に無い団体は0円として出しています。報告書を見て0円と確かめたかどうかは、行の下の「1円までの金額・理由・出典」の「確認の状態」で分かります。灰色は、収入からほかの内訳を引いた残りです。借入金・立法事務費・本部や支部からの交付金などが入ります。ほかの色を押すと、その金額が載っているページが開きます。とても細い項目は、押せるように少し広げています。正しい割合は、行の下の「1円までの金額・理由・出典」で見られます。',
        ),
      ],
      ranked(groups, 'income').map((g) => incomeRow(g, max)),
    ),
    section(
      '支出の総額と使い道',
      '棒が1年間に使ったお金、右の帯が使い道の割合です。棒の長さは収入の棒と同じものさしです。',
      [legend('使い道の色', screen.uses, (i) => `use${i + 1}`)],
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
