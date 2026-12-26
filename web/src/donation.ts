// 会社・団体と、政治団体の寄附の、多い順の一覧。まとめ方と検算は Python の donations.py が決める
import { amount, type Group, yearName, yen } from './data';
import type { Report } from './party';
import { type Child, h, outside, pageLink, table } from './view';

type Place = { part: number; page: number };
/** 寄附1件。amount の null は「読めない」、date の空も「読めない」 */
export type Money = Place & { amount: number | null; method: string; status: string };
export type Gift = Money & { date: string };
export type Company = {
  /** null は「団体の名前か確かめ中」か、団体の名前ではないと人が確かめたもの */
  name: string | null;
  /** 人が同じ会社と確かめて、1つにまとめたほかの名前 */
  names: string[];
  /** 名前を人が見たか。金額の状態は、寄附1件ずつが持つ */
  status: string;
  similar: string[];
  /** 離れた所にも、同じ名前が出る */
  apart: boolean;
  gifts: Gift[];
};
export type DonationOrg = {
  year: string;
  party: string;
  role: string;
  org: string;
  /** 総括表の、その区分の寄附の額 */
  total: number;
  result: string;
  /** 金額が「検算済み」か「未確認」か */
  sum: string;
  /** 明細のページの数と、そのうち読めていないページ */
  pages: number;
  unread: Place[];
  /** 小計などが合わない明細のページ。あるときだけ付く */
  off?: Place[];
  /** 種類の分からない明細のページの数。この区分の明細かもしれない */
  unsorted: number;
  /** その他の寄附（名前が載っていない分） */
  others: Money[];
  /** 名前が読めない寄附 */
  unnamed: Gift[];
  companies: Company[];
};
export type Donations = { years: string[]; orgs: DonationOrg[] };

/** 寄附した側の区分ごとの言葉。まとめ方・確かめ方・出し方は、どの区分も同じ */
export type Givers = {
  /** 総括表の項目の名前 */
  item: string;
  name: string;
  /** 1つの寄附者の呼び方と、数え方 */
  one: string;
  unit: string;
};
export const COMPANIES: Givers = {
  item: '会社・団体の寄附',
  name: '会社・団体',
  one: '会社',
  unit: '社',
};
export const POLITICAL: Givers = {
  item: '政治団体からの寄附',
  name: '政治団体',
  one: '団体',
  unit: '団体',
};

const TOP = 30;
const UNSEEN = '未確認';
const SUMMED = '検算済み';

const sum = (rows: Money[]) => rows.reduce((all, row) => all + (row.amount ?? 0), 0);
const unreadable = (rows: Money[]) => rows.filter((row) => row.amount === null).length;
const allLost = (rows: Money[]) => rows.length > 0 && unreadable(rows) === rows.length;
/** 合計。金額が1つも読めなければ、0円と言わない */
export const total = (rows: Money[]) => (allLost(rows) ? '読めない' : yen(sum(rows)));

export function addressOf(report: Report, { part, page }: Place): { href: string; text: string } {
  const file = report.files[part - 1];
  if (file === undefined) throw new Error('報告書の番号が一覧と合いません');
  return { href: `${file.url}#page=${page}`, text: `${part}番目の PDF の${page}ページ` };
}

function link(report: Report, place: Place): HTMLElement {
  const { href, text } = addressOf(report, place);
  return outside(href, {}, text);
}

/** 7-12-1 を 令和7年12月1日 にする */
function day(date: string): string {
  if (date === '') return '読めない';
  const [year, month, date_] = date.split('-');
  return `令和${year}年${month}月${date_}日`;
}

function gifts(report: Report, rows: Gift[], summed: boolean): HTMLElement {
  return table(
    ['日付', '金額', '金額の状態', '読み方', '出典'],
    rows.map((row) =>
      h(
        'tr',
        {},
        h('td', {}, day(row.date)),
        h('td', {}, row.amount === null ? '読めない' : yen(row.amount)),
        h('td', {}, summed ? row.status : UNSEEN),
        h('td', {}, row.method),
        h('td', {}, link(report, row)),
      ),
    ),
  );
}

/** 開いたときに中身を作る。会社が千を超えるので、始めから全部は作らない */
function opened(summary: Child[], make: () => Child[]): HTMLElement {
  const details = h('details', {}, h('summary', {}, ...summary));
  details.addEventListener('toggle', () => {
    if (details.open && details.childElementCount === 1) details.append(...make());
  });
  return details;
}

const seen = (company: Company) => company.status !== UNSEEN;

function companyRow(
  { one }: Givers,
  report: Report,
  company: Company,
  rank: number,
  summed: boolean,
): HTMLElement {
  const lost = unreadable(company.gifts);
  const cautions = [
    ...(company.name === null
      ? [
          seen(company)
            ? '団体の名前ではないと人が確かめたので、名前を出していません。出典の PDF で見られます。'
            : '団体の名前だと確かめられていないので、名前を出していません。出典の PDF で見られます。',
        ]
      : []),
    ...(company.names.length > 0
      ? [`人が同じ${one}と確かめて、1つにまとめた名前：${company.names.join('、')}`]
      : []),
    ...(company.similar.length > 0
      ? [
          `1字だけ違う名前があります：${company.similar.join('、')}。読み違いか、別の${one}かは分かりません。同じ${one}なら、合計と順位が変わります。`,
        ]
      : []),
    ...(company.apart
      ? [`報告書の離れた所に、同じ名前がもう一度出ます。同じ名前の別の${one}かもしれません。`]
      : []),
  ];
  const marks = [
    ...(company.names.length > 0 ? ['まとめた名前がある'] : []),
    ...(company.similar.length > 0 ? ['似た名前がある'] : []),
    ...(company.apart ? ['離れた所にも出る'] : []),
  ];
  return h(
    'li',
    {},
    opened(
      [
        h('span', { class: 'rank' }, `${rank}位`),
        h(
          'span',
          { class: 'giver' },
          company.name ??
            h(
              'span',
              { class: 'missing' },
              seen(company) ? '団体の名前ではない' : '団体の名前か確かめ中',
            ),
          ...marks.flatMap((mark) => [' ', h('span', { class: 'mark' }, mark)]),
        ),
        h(
          'span',
          { class: 'sum' },
          total(company.gifts),
          ...(lost > 0 && !allLost(company.gifts)
            ? [h('small', {}, `読めた分の合計（読めない金額 ${lost}件）`)]
            : []),
        ),
        h('span', { class: 'count' }, `${company.gifts.length}件`),
        h('span', { class: 'state' }, `名前は${company.status}`),
      ],
      () => [...cautions.map((text) => h('p', {}, text)), gifts(report, company.gifts, summed)],
    ),
  );
}

/** 上位30。30番目と同じ額の寄附者も出す。ボタンで全部を出す */
function ranking(kind: Givers, report: Report, companies: Company[], summed: boolean): Child[] {
  const { unit } = kind;
  const sizes = companies.map((company) => sum(company.gifts));
  const row = (company: Company) =>
    companyRow(kind, report, company, sizes.indexOf(sum(company.gifts)) + 1, summed);
  const last = sizes[TOP - 1];
  const count = last === undefined ? sizes.length : sizes.filter((size) => size >= last).length;
  const list = h('ol', { class: 'givers' }, ...companies.slice(0, count).map(row));
  if (count === companies.length) return [list];
  const button = h('button', { type: 'button', class: 'more' });
  const label = (all: boolean) => {
    button.textContent = all
      ? `上位の${count}${unit}だけにする`
      : `全部の${companies.length}${unit}を出す（今は上位の${count}${unit}）`;
    button.setAttribute('aria-expanded', String(all));
  };
  button.addEventListener('click', () => {
    const all = list.childElementCount === count;
    if (all) {
      list.append(...companies.slice(count).map(row));
      list.children[count]?.querySelector('summary')?.focus();
    } else {
      list.replaceChildren(...[...list.children].slice(0, count));
      button.scrollIntoView?.({ block: 'center' });
    }
    label(all);
  });
  label(false);
  return [list, button];
}

const MEANING: Record<string, string> = {
  合う: '1円まで同じです。合計が合っていても、名前と日付の読み違いは分かりません。',
  合わない:
    '数字の食い違いがあります。読み違いのことも、報告書の数字がもともと合っていないこともあります。',
  計算できない:
    '読めていないページか数字、または足し算で確かめられない形のページがあるので、まだ確かめられません。',
};

export function inSummary({ item }: Givers, g: Group) {
  const whole = g.sources.find((s) => s.name === item);
  if (whole === undefined) throw new Error(`「${item}」の項目がありません`);
  return whole;
}

/** 1ページも読めていない。0円や0件と言わない */
export const nothingRead = (kind: Givers, g: Group, data: DonationOrg) =>
  data.pages > 0 ? data.unread.length >= data.pages : !isZero(kind, g, data);

/** 総括表で0円で、明細のページも無い */
export const isZero = (kind: Givers, g: Group, data: DonationOrg) =>
  data.pages === 0 && data.result === '合う' && inSummary(kind, g).value === 0;

/** 金額を「検算済み」と言えるか。総括表の額だけが直されて、作り直していないときは言わない */
export const isSummed = (kind: Givers, g: Group, data: DonationOrg) =>
  data.sum === SUMMED && data.result === '合う' && inSummary(kind, g).value === data.total;

/** 名前を人が見た寄附者の数。上から続けて見た分と、ほかを分ける */
function namesSeen({ unit }: Givers, data: DonationOrg): string {
  const { companies, unread, unnamed, unsorted } = data;
  const count = companies.filter(seen).length;
  const rest = `残りの${(companies.length - count).toLocaleString('ja-JP')}${unit}は未確認`;
  if (count === 0) return 'まだ人が見ていない（全部が未確認）';
  if (count === companies.length) {
    const all = unread.length === 0 && unnamed.length === 0 && unsorted === 0;
    const whole = all ? '全部の' : '名前の分かる';
    return `${whole}${count.toLocaleString('ja-JP')}${unit}を人が見た`;
  }
  const first = companies.findIndex((company) => !seen(company));
  if (first === 0) return `人が見たのは${count}${unit}だけ（1位はまだ）。${rest}`;
  const more = count > first ? `。ほかに${count - first}${unit}も見た` : '';
  return `上位${first}${unit}だけ人が見た${more}。${rest}`;
}

/** 金額・名前・日付の、どこまで確かめたか。一覧が無ければ、金額だけ */
function howFar(kind: Givers, g: Group, data: DonationOrg): HTMLElement {
  const money = isSummed(kind, g, data)
    ? `${SUMMED}（足した額が、総括表と1円まで合う。1件ずつ報告書と見比べてはいない）`
    : UNSEEN;
  return h(
    'ul',
    { class: 'checks' },
    h('li', {}, `金額：${money}`),
    ...(data.companies.length > 0
      ? [h('li', {}, `名前：${namesSeen(kind, data)}`), h('li', {}, '日付：検算も確認もしていない')]
      : []),
  );
}

/** 名前のある・無いにかかわらず、読めた行の全部 */
export const allRows = (data: DonationOrg): Money[] => [
  ...data.others,
  ...data.unnamed,
  ...data.companies.flatMap((c) => c.gifts),
];
export const readSum = (data: DonationOrg) => sum(allRows(data));

/** 明細を足した額を、総括表の額と比べた結果。寄附の一覧と「要確認」のチェックの両方が、これを使う */
export function verdict(kind: Givers, g: Group, data: DonationOrg): string {
  const whole = inSummary(kind, g).value;
  if (whole === null || nothingRead(kind, g, data)) return '計算できない';
  // 確認の画面で総括表の額を直したあと、一覧を作り直していないときは、前の「合う」を使わない
  if (whole !== data.total && data.result === '合う') return '合わない';
  // 読めないページが残っていても、読めた分だけで総括表の額を超えれば、食い違っている
  return readSum(data) > whole ? '合わない' : data.result;
}

/** 総括表の額と、明細を足した額を並べる */
function compared(kind: Givers, g: Group, data: DonationOrg): HTMLElement {
  const whole = inSummary(kind, g);
  const none = nothingRead(kind, g, data);
  const result = verdict(kind, g, data);
  const rows = allRows(data);
  const read = sum(rows);
  const gap = whole.value === null ? null : whole.value - read;
  const difference =
    gap === null
      ? '総括表の額が分からないので、比べられない'
      : gap === 0
        ? '差は0円'
        : `総括表の額との差 ${yen(Math.abs(gap))}`;
  const item = (name: string, value: string, ...more: Child[]) =>
    h('div', {}, h('dt', {}, name), h('dd', { class: 'total' }, value), h('dd', {}, ...more));
  return h(
    'dl',
    { class: 'totals' },
    item('総括表の額', amount(whole, yen), pageLink(whole)),
    item(
      '読めた明細を足した額',
      none ? 'まだ読めていない' : total(rows),
      none || allLost(rows) ? '' : difference,
    ),
    item('上の2つの額と、明細の中の小計を比べた結果', result, MEANING[result] ?? ''),
  );
}

/** 一覧を閉じていても見える、一覧に入っていないもの */
function outsideList(kind: Givers, g: Group, report: Report, data: DonationOrg): HTMLElement {
  const rows = [...data.companies.flatMap((c) => c.gifts), ...data.unnamed, ...data.others];
  const links = (places: Place[]) =>
    places.flatMap((p, i) => [i === 0 ? '' : '、', link(report, p)]);
  const allRead = data.pages > 0 && data.unread.length === 0 && data.unsorted === 0;
  const other = data.others.map((row) =>
    h(
      'li',
      {},
      `その他の寄附（名前が載っていない分）：${row.amount === null ? '読めない' : yen(row.amount)} `,
      link(report, row),
    ),
  );
  return h(
    'ul',
    { class: 'starts' },
    ...(other.length > 0
      ? other
      : [
          h(
            'li',
            {},
            `その他の寄附（名前が載っていない分）：${allRead ? '読んだページに載っていない' : '載っているページをまだ読めていない'}`,
          ),
        ]),
    h(
      'li',
      {},
      `金額が読めない行：${nothingRead(kind, g, data) ? 'まだ分からない' : `${unreadable(rows)}件`}`,
    ),
    h(
      'li',
      {},
      `まだ読めていないページ：${data.unread.length}ページ（全部で${data.pages}ページ）`,
      ...(data.unread.length > 0 ? ['：', ...links(data.unread)] : []),
    ),
    ...(data.unsorted > 0
      ? [
          h(
            'li',
            {},
            `${kind.name}の明細かもしれない、種類の分からないページ：${data.unsorted}ページ`,
          ),
        ]
      : []),
    ...(data.unnamed.length > 0
      ? [
          h(
            'li',
            {},
            opened([`名前が読めない寄附：${data.unnamed.length}件 ${total(data.unnamed)}`], () => [
              gifts(report, data.unnamed, isSummed(kind, g, data)),
            ]),
          ),
        ]
      : []),
  );
}

/** ある団体が受けた、kind の区分の寄附。明細を読んでいない年・0円・読めていないを、別の言葉で出す */
export function givers(kind: Givers, g: Group, report: Report, donations: Donations): Child[] {
  const nothing = (text: string) => h('p', { class: 'nothing' }, text);
  if (!donations.years.includes(g.year)) {
    const years = donations.years.map(yearName).join('・');
    return [nothing(`明細は${years}だけ読んでいる。この年は、内訳の総額だけを上で見られる`)];
  }
  const data = donations.orgs.find((x) => x.year === g.year && x.org === g.org);
  if (data === undefined) throw new Error('数字のある団体が、寄附の一覧にありません');
  if (isZero(kind, g, data)) {
    return [nothing(`0円。${kind.name}からの寄附は、総括表で0円`), compared(kind, g, data)];
  }
  const listed = data.companies.length > 0;
  const state = nothingRead(kind, g, data)
    ? inSummary(kind, g).value === null
      ? '明細をまだ読めていない'
      : '明細をまだ読めていない。総額だけが分かっている'
    : data.unread.length > 0
      ? `一部のページをまだ読めていない。${listed ? '下の一覧は、読めた分だけ' : '読めた分には、名前の分かる寄附が無い'}`
      : listed
        ? null
        : '名前の分かる寄附が無いので、一覧は無い';
  return [
    ...(state === null ? [] : [nothing(state)]),
    compared(kind, g, data),
    ...(nothingRead(kind, g, data) ? [] : [howFar(kind, g, data)]),
    outsideList(kind, g, report, data),
    ...(listed ? ranking(kind, report, data.companies, isSummed(kind, g, data)) : []),
  ];
}
