// 1つの党の詳しい画面。政党本部と政治資金団体は、足さずに並べる
import { concernsOf } from './concern';
import { concernParts } from './concernView';
import { amount, type Group, marks, type Num, type Screen, yearName, yen } from './data';
import { COMPANIES, type Donations, givers, POLITICAL } from './donation';
import { type Capital, limitConcerns } from './limitConcern';
import {
  bar,
  type Child,
  expenseRow,
  h,
  incomeRow,
  legends,
  markList,
  outside,
  pageLink,
  table,
} from './view';

type Start = { part: number; page: number };
/** ある団体の、1種類の報告書。transfers はその16、activities はその15が始まる所（PDF ごと） */
export type Report = {
  year: string;
  party: string;
  role: string;
  org: string;
  kind: string;
  files: { url: string; contents: string }[];
  transfers: Start[];
  activities: Start[];
};
export type Reports = { years: string[]; parties: string[]; reports: Report[] };

const HEADQUARTERS = '政党本部';
const FUND = '政治資金団体';
const ROLES = [HEADQUARTERS, FUND];
const REPORT = '収支報告書';
const GRANT = '使途等報告書';
const DONATION = '支部などへの寄附・交付金';

const missing = (text: string) => h('p', { class: 'nothing' }, text);

function section(title: string, notes: string[], ...content: Child[]): HTMLElement {
  return h(
    'section',
    { 'aria-label': title },
    h('h2', {}, title),
    ...notes.map((note) => h('p', { class: 'note' }, note)),
    ...content,
  );
}

const orgTitle = (role: string, org: string) => h('h3', {}, `${role}（${org}）`);

/** その年の報告書が一覧に無いとき */
const noReport = (role: string) =>
  role === HEADQUARTERS
    ? missing('この年の収支報告書は一覧に無い')
    : missing('政治資金団体は一覧に無い');

/** その年の、ある団体のお金 */
function money(g: Group, max: number): HTMLElement {
  const item = (name: string, n: Num) =>
    h(
      'div',
      {},
      h('dt', {}, name),
      h('dd', { class: n.value === null ? 'total missing' : 'total' }, amount(n)),
      h('dd', {}, n.value === null ? '' : `${amount(n, yen)} `, pageLink(n)),
    );
  return h(
    'div',
    { class: 'org' },
    orgTitle(g.role, g.org),
    markList(g),
    h(
      'ul',
      { class: 'why' },
      ...marks(g).map((m) => h('li', {}, h('strong', {}, m.label), `：${m.reason}`)),
    ),
    h(
      'dl',
      { class: 'totals' },
      item('本年の収入', g.income),
      item('支出', g.expense),
      item('前の年からの繰越し', g.carried),
      item('次の年への繰越し', g.next),
    ),
    h(
      'ol',
      { class: 'rows' },
      incomeRow(g, max, h('h4', {}, '収入の内訳')),
      expenseRow(g, max, h('h4', {}, '支出の使い道')),
    ),
  );
}

/** 様式が始まるページへのリンク。いくつかの PDF にまたがるときは、全部を並べる */
function starts(report: Report, places: Start[]): Child[] {
  return places.flatMap(({ part, page }, i) => {
    const file = report.files[part - 1];
    if (file === undefined) throw new Error('報告書の番号が一覧と合いません');
    const name = `${part}番目の PDF の${page}ページ`;
    return [i === 0 ? '' : '、', outside(`${file.url}#page=${page}`, {}, name)];
  });
}

/** 寄附・交付金の総額と、行き先が載っているページ */
function donation(g: Group, report: Report): HTMLElement {
  const n = g.uses.find((u) => u.name === DONATION);
  if (n === undefined) throw new Error(`「${DONATION}」の項目がありません`);
  const line = (name: string, places: Start[], none: string | null) =>
    h(
      'li',
      {},
      `${name}：`,
      ...(places.length > 0
        ? starts(report, places)
        : [none !== null ? none : h('span', { class: 'missing' }, 'このページは見つからない')]),
    );
  return h(
    'div',
    { class: 'org' },
    orgTitle(g.role, g.org),
    h(
      'p',
      { class: 'total' },
      h('span', { class: n.value === null ? 'missing' : '' }, amount(n)),
      h('small', {}, n.value === null ? ' ' : ` ${amount(n, yen)} `, pageLink(n)),
    ),
    h(
      'ul',
      { class: 'starts' },
      line(
        '本部・支部への交付金の行き先（その16）',
        report.transfers,
        n.value === 0 ? '0円で、このページも無い' : null,
      ),
      line(
        '政治活動費の内訳（その15）',
        report.activities,
        g.usesTotal.value === 0 ? '支出が0円で、このページも無い' : null,
      ),
    ),
  );
}

const TREND: [string, 'income' | 'expense' | 'next'][] = [
  ['本年の収入', 'income'],
  ['支出', 'expense'],
  ['次の年への繰越し', 'next'],
];

/** 3年分の棒と表。棒の長さのものさしは、同じ団体の中では同じ */
function trend(role: string, years: string[], groups: Group[]): HTMLElement {
  const max = Math.max(1, ...groups.flatMap((g) => TREND.map(([, key]) => g[key].value ?? 0)));
  const rows = years.map((year) => ({ year, g: groups.find((g) => g.year === year) }));
  return h(
    'div',
    { class: 'org' },
    orgTitle(role, [...new Set(groups.map((g) => g.org))].join('、')),
    ...TREND.map(([name, key]) =>
      h(
        'div',
        { class: 'trend' },
        h('h4', {}, name),
        h(
          'ol',
          {},
          ...rows.map(({ year, g }) =>
            h(
              'li',
              {},
              h('span', {}, yearName(year)),
              g ? bar(g, g[key], `${yearName(year)}の${name}`, max) : missing('一覧に無い'),
            ),
          ),
        ),
      ),
    ),
    table(
      ['年', ...TREND.map(([name]) => name)],
      rows.map(({ year, g }) =>
        h(
          'tr',
          {},
          h('th', { scope: 'row' }, yearName(year), ...(g ? [' ', markList(g)] : [])),
          ...TREND.map(([, key]) =>
            g
              ? h('td', {}, `${amount(g[key], yen)} `, pageLink(g[key]))
              : h('td', {}, '一覧に無い'),
          ),
        ),
      ),
    ),
  );
}

/** 1種類の報告書の PDF を、全部並べる */
function fileList(report: Report): HTMLElement {
  const total = report.files.length;
  return h(
    'div',
    { class: 'org' },
    h('h3', {}, `${report.kind}：${report.role}（${report.org}） 全部で${total}個`),
    h(
      'ol',
      { class: 'files' },
      ...report.files.map((file, i) =>
        h(
          'li',
          {},
          outside(file.url, {}, `${i + 1}番目／全部で${total}個`),
          ` ${file.contents || '中身の説明は、一覧に無い'}`,
        ),
      ),
    ),
  );
}

export function partyView(
  screen: Screen,
  data: Reports,
  donations: Donations,
  political: Donations,
  capitals: Capital[],
  party: string,
  year: string,
): HTMLElement {
  const all = screen.groups.filter((g) => g.party === party);
  const now = all.filter((g) => g.year === year);
  const max = Math.max(1, ...now.flatMap((g) => [g.income.value ?? 0, g.expense.value ?? 0]));
  const reportOf = (kind: string, role: string) =>
    data.reports.find(
      (r) => r.year === year && r.party === party && r.kind === kind && r.role === role,
    );
  const reportFor = (g: Group) => {
    const report = reportOf(REPORT, g.role);
    if (report === undefined) throw new Error('数字のある団体の報告書が一覧にありません');
    return report;
  };
  const each = (show: (g: Group) => HTMLElement) =>
    ROLES.map((role) => {
      const g = now.find((x) => x.role === role);
      return g ? show(g) : noReport(role);
    });
  const years = screen.years.toReversed();
  const files = [
    [REPORT, HEADQUARTERS, 'この年の収支報告書は一覧に無い'],
    [REPORT, FUND, '政治資金団体の収支報告書は一覧に無い'],
    [GRANT, HEADQUARTERS, 'この年の使途等報告書は一覧に無い'],
  ] as const;
  const concerns = concernParts([
    ...concernsOf(screen, data, donations, political, party, year),
    ...limitConcerns(screen, data, donations, capitals, party, year),
  ]);
  return h(
    'div',
    {},
    concerns.top,
    section(
      'この年のお金',
      [
        '棒の長さは、収入と支出、政党本部と政治資金団体で、同じものさしです。政党本部と政治資金団体は、互いにお金をやり取りすることがあるので、足した額は出していません。',
      ],
      ...(now.length > 0
        ? legends(screen).map((legend) =>
            h('div', { class: 'colors' }, legend.getAttribute('aria-label') ?? '', legend),
          )
        : []),
      ...each((g) => money(g, max)),
    ),
    section(
      '会社・団体の寄附',
      [
        '報告書の「寄附の内訳」にある会社・団体を、1年間の合計が多い順に並べています。行を押すと、1件ずつの日付と金額が出ます。政党本部と政治資金団体の一覧は、足していません。',
        '名前・金額・日付は、パソコンのソフトなどで読み取ったものです。まだ人が元の PDF と見比べていないものは「未確認」と出します。名前が1字違うだけでも、別の行にしています（人が同じ会社と確かめたものは、1つの行です）。会社名の前と後ろのどちらに「株式会社」が付くか、支店の名前が付くかの違いも、別の行です。',
        '読み方の「会話で2回」は、AI が画像を2回読み、2回が一致したものです。人が見たかは、下の「名前」の行と、会社ごとの印に出ます。「総括表」は報告書の始めのほうにある合計の表、「明細」は寄附を1件ずつ載せた表です。',
      ],
      ...each((g) =>
        h(
          'div',
          { class: 'org' },
          orgTitle(g.role, g.org),
          ...givers(COMPANIES, g, reportFor(g), donations),
        ),
      ),
    ),
    section(
      '政治団体からの寄附',
      [
        '報告書の「寄附の内訳」にある政治団体を、1年間の合計が多い順に並べています。政治家の後援会のように、団体の名前に人の名前が入っていることがあります。政党本部の一覧には、政治資金団体からの寄附も入ります。政党本部と政治資金団体の一覧も、会社・団体の一覧との合計も、足していません。',
        '名前・金額・日付は、パソコンのソフトなどで読み取ったものです。まだ人が元の PDF と見比べていないものは「未確認」と出します。名前が1字違うだけでも、別の行にしています（人が同じ団体と確かめたものは、1つの行です）。同じ団体が、読み違いで2つの行に分かれていることがあります。',
        '読み方の「会話で2回」は、AI が画像を2回読み、2回が一致したものです。「人が PDF を見て入力」は、ソフトでも AI でも読めないページを、人が入れたものです。',
      ],
      ...each((g) =>
        h(
          'div',
          { class: 'org' },
          orgTitle(g.role, g.org),
          ...givers(POLITICAL, g, reportFor(g), political),
        ),
      ),
    ),
    section(
      '寄附・交付金（支部のほか、別の団体への寄附も入る）',
      [
        `支出のうち、報告書の「寄附・交付金」の額です。上の使い道の「${DONATION}」と同じ額です。`,
        'だれに渡したかは、このアプリでは読んでいません。下の様式に載っていることがあるので、元の PDF を開いて見てください。「その16」「その15」は、報告書の様式の番号です。その15には、寄附のほかの政治活動費も載っています。リンクは、それぞれの PDF の中で、その様式が始まるページを開きます。',
      ],
      ...each((g) => donation(g, reportFor(g))),
    ),
    section(
      `${years.length}年分の移り変わり`,
      [
        '上が古い年です。棒の長さは、同じ団体の中では同じものさしです。政党本部と政治資金団体のものさしは違います。',
        '印の理由は、その年に替えると「この年のお金」で見られます。',
      ],
      ...ROLES.map((role) => {
        const groups = all.filter((g) => g.role === role);
        return groups.length > 0
          ? trend(role, years, groups)
          : missing(`${role}は、どの年の一覧にも無い`);
      }),
    ),
    concerns.list,
    section(
      '元の報告書',
      [
        '総務省が公表している PDF です。報告書には個人の名前と住所が載っています。総務省の公表は3年間なので、開けなくなることがあります。',
        '使途等報告書（政党交付金の使い道の報告書）は、保存とリンクだけで、中身は読んでいません。この画面の数字は、収支報告書のものです。',
      ],
      ...files.map(([kind, role, none]) => {
        const report = reportOf(kind, role);
        return report ? fileList(report) : missing(none);
      }),
    ),
  );
}
