// 「要確認」のチェック。画面を開いたときに、今のデータから毎回決める（答えを保存しない）
import { amount, type Check, type Group, type Num, type Screen, yearName, yen } from './data';
import {
  addressOf,
  allRows,
  COMPANIES,
  type Company,
  type DonationOrg,
  type Donations,
  type Givers,
  inSummary,
  isSummed,
  isZero,
  type Money,
  nothingRead,
  POLITICAL,
  readSum,
  total,
  verdict,
} from './donation';
import type { Report, Reports } from './party';
import { isBigChange } from './rules';

export const CONCERN = '要確認';
export const UNDECIDED = '判定できない';
export const NO_PARTNER = '比べられない';
export const NOT_FOUND = 'この比べ方では食い違いは見つからなかった';
/** 答えは必ずこの4つのどれか1つ。分からないものを「見つからなかった」に入れない */
export const ANSWERS = [CONCERN, UNDECIDED, NO_PARTNER, NOT_FOUND] as const;
export type Answer = (typeof ANSWERS)[number];

export type Link = { href: string; text: string };
/** 比べた数字1つ。state は、人が確かめたか */
export type Fact = { label: string; value: string; state: string; links: Link[] };
/** who は、どの団体の数字か。同じ団体の分は、画面でひとまとまりにする */
export type Concern = { title: string; who: string; answer: Answer; reason: string; facts: Fact[] };

const HEADQUARTERS = '政党本部';
const FUND = '政治資金団体';
const GIVEN = '支部などへの寄附・交付金';
const MISREAD = '読み違いのことも、報告書の数字がもともと合っていないこともあります。';

/** screen.py が、どの団体・年にも必ず付ける検算 */
const SUMS = [
  '総括表の中の足し算',
  '支出の表の中の足し算',
  '事業収入の表の中の足し算',
  '政党交付金と総務省の公表額',
  '収入の内訳と本年の収入額',
  '使い道の合計と支出総額',
  '2つの表の支出の額',
];
const CARRIED = '前の年からの繰越し';
/** 比べる相手が無いときの、検算の結果の言葉（screen.py と figures.py） */
const PARTNERLESS = [
  '前の年の数字がこのアプリに無いので、比べていない',
  '残りを引き算で出しているので、必ず合う。確かめたことにはならない',
  '総務省の交付先の一覧に無いので、比べていない',
  '支出の表が無いので、確かめていない（総括表の支出は0円）',
  '事業収入のページが無い',
];

const whoIs = (g: Group) => `${g.role}（${g.org}）`;

const linksOf = (n: Num): Link[] =>
  [n, ...n.more].map(({ source, page }) => ({ href: source, text: `PDF ${page}ページ` }));

const numFact = (label: string, n: Num): Fact => ({
  label,
  value: amount(n, yen),
  state: n.status,
  links: linksOf(n),
});

/** 検算の結果の言葉を、4つの答えに直す。知らない言葉は、良いほうに入れない */
function fromCheck(title: string, who: string, check: Check | undefined): Concern {
  const facts = (check?.numbers ?? []).map((n) => numFact(`${yearName(n.year)} ${n.item}`, n));
  const say = (answer: Answer, reason: string): Concern => ({ title, who, answer, reason, facts });
  if (check === undefined) return say(UNDECIDED, 'この検算の結果が、データにありません。');
  const { result } = check;
  if (result === '合わない') return say(CONCERN, `比べた数字が合いません。${MISREAD}`);
  if (result === '合う') return say(NOT_FOUND, '比べた数字は、1円まで同じです。');
  if (result === '計算できない') {
    const why = '確かめるのに要る数字に、読めないもの・「不明」・空欄などがあります。';
    return say(UNDECIDED, why);
  }
  if (PARTNERLESS.includes(result)) return say(NO_PARTNER, `${result}。`);
  return say(UNDECIDED, `検算の結果が、このアプリの知らない言葉です：${result}`);
}

/** チェック1：数字の合計。繰越しのほかの検算は、名前を知らなくても全部入れる */
function sums(g: Group): Concern[] {
  const own = g.checks.filter((c) => c.name !== CARRIED);
  const lost = SUMS.filter((name) => !own.some((c) => c.name === name));
  const title = (name: string) => `数字の合計：${name}`;
  return [
    ...own.map((c) => fromCheck(title(c.name), whoIs(g), c)),
    ...lost.map((name) => fromCheck(title(name), whoIs(g), undefined)),
  ];
}

/** チェック2：前の年の「次の年への繰越し」と、今年の「前の年からの繰越し」 */
const carried = (g: Group): Concern =>
  fromCheck(
    '繰越しのつながり',
    whoIs(g),
    g.checks.find((c) => c.name === CARRIED),
  );

const CHANGES: [string, 'income' | 'expense' | 'next'][] = [
  ['本年の収入', 'income'],
  ['支出', 'expense'],
  ['次の年への繰越し', 'next'],
];

/** チェック3：前の年からの大きな増減 */
function changes(g: Group, before: Group | undefined): Concern[] {
  return CHANGES.map(([name, key]) => {
    const now = g[key];
    const facts = [
      ...(before ? [numFact(`${yearName(before.year)} ${name}`, before[key])] : []),
      numFact(`${yearName(g.year)} ${name}`, now),
    ];
    const say = (answer: Answer, reason: string): Concern => ({
      title: `大きな増減：${name}`,
      who: whoIs(g),
      answer,
      reason,
      facts,
    });
    if (before === undefined) return say(NO_PARTNER, '前の年の数字が、このアプリにありません。');
    const [was, is] = [before[key].value, now.value];
    if (was === null || is === null) return say(UNDECIDED, '金額の分からない年があります。');
    if (was < 0 || is < 0) return say(UNDECIDED, 'マイナスの額があるので、増減を比べません。');
    const gap = `前の年より${yen(Math.abs(is - was))}${is < was ? '減りました' : '増えました'}。`;
    if (isBigChange(was, is)) {
      const why = '大きく変わったという意味だけで、わけはこの数字からは分かりません。';
      return say(CONCERN, `${gap}${why}`);
    }
    return say(NOT_FOUND, is === was ? '前の年と同じ額です。' : `${gap}ものさしに届きません。`);
  });
}

export function orgOf(donations: Donations, g: Group): DonationOrg {
  const data = donations.orgs.find((x) => x.year === g.year && x.org === g.org);
  if (data === undefined) throw new Error('数字のある団体が、寄附の一覧にありません');
  return data;
}

/** 金額が読めない行の数。無ければ何も書かない */
export function lostNote(rows: readonly Money[]): string {
  const lost = rows.filter((row) => row.amount === null).length;
  return lost > 0 ? `（うち読めない金額 ${lost}件）` : '';
}

/** 明細のページの場所。無ければ何も出さない */
export const places = (label: string, list: DonationOrg['unread'], report: Report): Fact[] =>
  list.length === 0
    ? []
    : [
        {
          label,
          value: `${list.length}ページ`,
          state: '',
          links: list.map((place) => addressOf(report, place)),
        },
      ];

/** 明細に欠けがあるときの文。無ければ空 */
const missingIn = (data: DonationOrg) =>
  data.unread.length > 0 || data.unsorted > 0
    ? '読めていないページか、種類の分からないページもあります。'
    : '';

/** チェック4：明細を足した額と、総括表。答えは、寄附の一覧に出す結果と同じ関数で決める */
function details(kind: Givers, g: Group, report: Report, donations: Donations): Concern {
  const whole = inSummary(kind, g);
  const facts = [numFact(`総括表の「${kind.item}」`, whole)];
  const say = (answer: Answer, reason: string): Concern => ({
    title: `明細と集計表：${kind.item}`,
    who: whoIs(g),
    answer,
    reason,
    facts,
  });
  if (!donations.years.includes(g.year)) {
    return say(NO_PARTNER, 'この年の明細は、読んでいません。');
  }
  const data = orgOf(donations, g);
  if (isZero(kind, g, data)) return say(NO_PARTNER, '総括表で0円で、明細のページもありません。');
  if (!nothingRead(kind, g, data)) {
    const state = isSummed(kind, g, data) ? data.sum : '未確認';
    const read = allRows(data);
    const value = `${total(read)}${lostNote(read)}`;
    facts.push({ label: '読めた明細を足した額', value, state, links: [] });
  }
  facts.push(...places('小計などが合わない明細のページ', data.off ?? [], report));
  facts.push(...places('まだ読めていない明細のページ', data.unread, report));
  const missing = missingIn(data);
  const result = verdict(kind, g, data);
  if (result === '合わない') {
    const why =
      readSum(data) === whole.value
        ? '2つの額は同じですが、明細の中の小計などが合わないか、明細の側をまだ作り直していません。'
        : '明細の数字と総括表の額が合いません。';
    return say(CONCERN, `${why}${MISREAD}${missing}`);
  }
  if (result === '合う' && missing === '') {
    const why =
      '明細を足した額と総括表の額は、1円まで同じです。名前と日付の読み違いは分かりません。';
    return say(NOT_FOUND, why);
  }
  return say(UNDECIDED, missing || '読めない数字か、足し算で確かめられない形のページがあります。');
}

export const plain = (name: string) => name.normalize('NFKC').replace(/\s/g, '');

/** 1字だけ違う（1字の置きかえ・抜け・余分）。donations.py の similar_names と同じ決まり */
export function oneOff(a: string, b: string): boolean {
  const [short, long] = [[...a], [...b]].sort((x, y) => x.length - y.length) as [
    string[],
    string[],
  ];
  if (a === b || long.length - short.length > 1) return false;
  const at = long.findIndex((letter, i) => letter !== short[i]);
  const rest = short.slice(short.length === long.length ? at + 1 : at);
  return rest.join('') === long.slice(at + 1).join('');
}

/** いくつかの寄附を、件数・額・ページにまとめる。名前は書かない */
export function moneyFact(label: string, rows: Money[], report: Report, state = ''): Fact[] {
  if (rows.length === 0) return [];
  const known = rows.flatMap((row) => row.amount ?? []);
  const sum = known.length > 0 ? ` ${yen(known.reduce((all, x) => all + x, 0))}` : '';
  const links = new Map(rows.map((row) => addressOf(report, row)).map((x) => [x.href, x]));
  return [
    {
      label,
      state,
      links: [...links.values()],
      value: `${rows.length}件${sum}${lostNote(rows)}`,
    },
  ];
}

const NAMELESS = 'その他の寄附（名前が載っていない分）';

/** チェック6：from が出した「寄附・交付金」と、to が from から受けた行。向きごとに見る */
function between(
  from: Group,
  to: Group,
  reportFor: (g: Group) => Report,
  political: Donations,
): Concern {
  const given = from.uses.find((u) => u.name === GIVEN);
  if (given === undefined) throw new Error(`「${GIVEN}」の項目がありません`);
  const facts = [numFact(`出した側（${from.role}）の「寄附・交付金」の全額`, given)];
  const say = (answer: Answer, reason: string): Concern => ({
    title: `団体どうしの突き合わせ：${from.role}から${to.role}へ`,
    who: `${HEADQUARTERS}と${FUND}`,
    answer,
    reason,
    facts,
  });
  if (!political.years.includes(to.year)) {
    return say(NO_PARTNER, '受けた側の、この年の明細を読んでいません。');
  }
  const data = orgOf(political, to);
  const [paper, received] = [reportFor(from), reportFor(to)];
  const forms = [...paper.transfers, ...paper.activities].map((x) => addressOf(paper, x));
  if (forms.length > 0) {
    const label = '行き先が載っていることがある所（その16・その15が始まるページ）';
    facts.push({ label, value: '', state: '', links: forms });
  }

  const org = plain(from.org);
  const named = (c: Company) => (c.name === null ? [] : [c.name, ...c.names]);
  const same = data.companies.filter((c) => named(c).some((name) => plain(name) === org));
  // 人が「別の団体」と決めた1字違いは、同じ名前の行の similar から消えている。まとめた名前の行は、
  // similar にどの名前で載っていてもよい
  const alike = new Set(same.flatMap((c) => c.similar.map(plain)));
  const open = (c: Company) => same.length === 0 || named(c).some((name) => alike.has(plain(name)));
  const near = data.companies.filter(
    (c) => !same.includes(c) && open(c) && named(c).some((name) => oneOff(plain(name), org)),
  );
  const hidden = data.companies.filter((c) => c.name === null && c.status === '未確認');
  const rows = same.flatMap((c) => c.gifts);
  const money = isSummed(POLITICAL, to, data) ? data.sum : '未確認';
  const names = [...new Set(same.map((c) => c.status))].join('・');
  const state = `名前は${names}、金額は${money}`;
  const who = `受けた側（${to.role}）の`;
  const found = moneyFact(`${who}、出した側と同じ名前の行`, rows, received, state);
  const unread = nothingRead(POLITICAL, to, data);
  const missing = missingIn(data);
  const zero = unread ? 'まだ読めていない' : missing ? '読めた分では0件' : '0件';
  const none = { label: `${who}、出した側と同じ名前の行`, value: zero, state: '', links: [] };
  facts.push(...(found.length > 0 ? found : [none]));
  const maybe = [
    ['1字だけ違う名前', near.flatMap((c) => c.gifts)],
    ['名前を伏せている行', hidden.flatMap((c) => c.gifts)],
    ['名前が読めない行', data.unnamed],
    [NAMELESS, data.others],
  ] as const;
  const others = maybe.flatMap(([label, list]) =>
    list.filter((r) => r.amount !== 0).map(() => label),
  );
  for (const [label, list] of maybe) {
    // 0円と読めた行は、相手の分になりえない
    const some = list.filter((row) => row.amount !== 0);
    facts.push(...moneyFact(`相手の分かもしれない額：${label}`, some, received));
  }

  facts.push(...places('まだ読めていない明細のページ（受けた側）', data.unread, received));

  if (given.value === null) return say(UNDECIDED, '出した側の額が分かりません。');
  const got = rows.reduce((all, row) => all + (row.amount ?? 0), 0);
  const gap = yen(Math.abs(got - given.value));
  if (got > given.value) {
    const why = `受けた側のほうが${gap}多く、数字の食い違いがあります。出した側の額は、全部の相手に出した分の合計です。`;
    return say(CONCERN, `${why}${MISREAD}${missing}`);
  }
  if (got < given.value) {
    const why = `出した側のほうが${gap}多いです。出した側の額は行き先を読んでいない合計なので、別の相手への分かもしれません。`;
    if (unread) return say(UNDECIDED, `受けた側の明細は、まだ1ページも読めていません。${why}`);
    const lost = rows.filter((row) => row.amount === null).length;
    const more =
      lost === 0
        ? why
        : lost === rows.length
          ? '受けた側の、出した側と同じ名前の行は、金額が1つも読めません。'
          : `${why}同じ名前の行に、読めない金額が${lost}件あるので、差はその分かもしれません。`;
    const read = missing ? '受けた側の読めた分に' : '受けた側に';
    const nobody = rows.length === 0 ? `${read}、出した側と同じ名前の行はありません。` : '';
    const nameless = data.others.reduce((all, row) => all + (row.amount ?? 0), 0);
    const same =
      got + nameless === given.value
        ? '同じ額が受けた側の「その他の寄附」にありますが、名前が載っていないので、だれからかは分かりません。'
        : '';
    // 「その他の寄附」のページを見ても、相手は分からない
    const clue = others.some((label) => label !== NAMELESS)
      ? '「相手の分かもしれない額」の行がこの相手からかを、PDF で見ると分かることがあります。'
      : '';
    const look =
      forms.length > 0
        ? '行き先のページに、この相手の名前と額があるかを見ると、分かることがあります。'
        : '';
    return say(UNDECIDED, `${nobody}${more}${missing}${same}${clue}${look}`);
  }
  // 同じ額でも、受けた側に欠けがあれば「見つからなかった」と言わない
  const whole = verdict(POLITICAL, to, data) === '合う' && rows.every((r) => r.amount !== null);
  if (!whole) return say(UNDECIDED, '受けた側の明細に、読めない所か、合わない所があります。');
  if (given.value === 0) {
    return others.length > 0
      ? say(UNDECIDED, '出した側は0円ですが、受けた側に、だれからか分からない寄附があります。')
      : say(NO_PARTNER, 'どちらも0円です。');
  }
  const why = '受けた側の行を足した額と、出した側の全額が、1円まで同じです。';
  const rest =
    others.length > 0
      ? `受けた側には、ほかに、だれからか決まっていない寄附が${others.length}件あります。`
      : '';
  return say(NOT_FOUND, `${why}出した側の行き先は、読んでいません。${rest}`);
}

/** 数字のある団体の収支報告書 */
export function reportOf(data: Reports, g: Group): Report {
  const found = data.reports.find(
    (r) => r.year === g.year && r.org === g.org && r.role === g.role && r.kind === '収支報告書',
  );
  if (found === undefined) throw new Error('数字のある団体の報告書が一覧にありません');
  return found;
}

/** その党・その年の、1つの報告書の中と、団体どうしのチェックの答え。報告書が無い年は空 */
export function concernsOf(
  screen: Screen,
  data: Reports,
  donations: Donations,
  political: Donations,
  party: string,
  year: string,
): Concern[] {
  const all = screen.groups.filter((g) => g.party === party);
  const now = [HEADQUARTERS, FUND].flatMap((role) =>
    all.filter((g) => g.year === year && g.role === role),
  );
  const reportFor = (g: Group) => reportOf(data, g);
  const last = `R${Number(year.slice(1)) - 1}`;
  const own = now.flatMap((g) => [
    ...sums(g),
    carried(g),
    ...changes(
      g,
      all.find((x) => x.year === last && x.org === g.org),
    ),
    details(COMPANIES, g, reportFor(g), donations),
    details(POLITICAL, g, reportFor(g), political),
  ]);
  const [main, fund] = [HEADQUARTERS, FUND].map((role) => now.find((g) => g.role === role));
  if (main && fund) {
    const pair = (from: Group, to: Group) => between(from, to, reportFor, political);
    return [...own, pair(fund, main), pair(main, fund)];
  }
  if (now.length === 0) return [];
  const lost = main ? FUND : HEADQUARTERS;
  const when = all.some((g) => g.role === lost) ? 'この年' : 'どの年';
  return [
    ...own,
    {
      title: '団体どうしの突き合わせ',
      who: `${HEADQUARTERS}と${FUND}`,
      facts: [],
      answer: NO_PARTNER,
      reason: `この党の${lost}は、${when}の一覧に${when === 'どの年' ? 'も' : ''}ありません。`,
    },
  ];
}
