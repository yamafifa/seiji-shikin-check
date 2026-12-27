// 「要確認」のチェックのうち、会社の寄附の上限。寄附者ごとに、全部の政党への合計で見る
import {
  type Answer,
  CONCERN,
  type Concern,
  type Fact,
  lostNote,
  moneyFact,
  NO_PARTNER,
  NOT_FOUND,
  oneOff,
  orgOf,
  places,
  plain,
  reportOf,
  UNDECIDED,
} from './concern';
import { type Group, type Screen, yen } from './data';
import {
  COMPANIES,
  type Company,
  type DonationOrg,
  type Donations,
  isSummed,
  isZero,
  type Money,
  total,
  verdict,
} from './donation';
import { HIGHEST, LOWEST, limitOf, RULES } from './limits';
import type { Reports } from './party';

/** 会社の資本金の記録1つ。形は Python の capitals.py が確かめる */
export type Capital = {
  year: string;
  name: string;
  /** null は「分からない」。わけは note にある */
  capital: number | null;
  /** その年の1月1日の額と言えるか */
  day: string;
  document: string;
  source: string;
  checked: string;
  status: string;
  note: string;
};

const TITLE = '会社の寄附の上限';
const WHO = '寄附した会社・団体（全部の政党への合計）';
const UNSEEN = '未確認';
const UNDATED = 'いつの額か書かれていない';

type Part = { org: DonationOrg; company: Company };
/** 同じ名前か、人が同じ会社と確かめた名前の寄附を、団体をまたいで集めたもの */
type Giver = { name: string; keys: Set<string>; parts: Part[] };
type Kind = '会社' | '相互会社' | 'ほか';

const giftsOf = (giver: Giver): Money[] => giver.parts.flatMap(({ company }) => company.gifts);
const known = (rows: Money[]) => rows.reduce((all, row) => all + (row.amount ?? 0), 0);
const isUnseen = (giver: Giver) => giver.parts.some(({ company }) => company.status === UNSEEN);
const hasLost = (rows: Money[]) => rows.some((row) => row.amount === null);

function giversOf(orgs: DonationOrg[]): Giver[] {
  const byKey = new Map<string, Giver>();
  for (const org of orgs) {
    for (const company of org.companies) {
      if (company.name === null) continue;
      const keys = [company.name, ...company.names].map(plain);
      const same = [...new Set(keys.flatMap((key) => byKey.get(key) ?? []))];
      const parts = [...same.flatMap((g) => g.parts), { org, company }];
      // 人がまとめて残した名前、人が確かめた名前、先に出た名前の順に使う
      const main =
        parts.find((p) => p.company.names.length > 0) ??
        parts.find((p) => p.company.status !== UNSEEN);
      const giver: Giver = {
        name: main?.company.name ?? same[0]?.name ?? company.name,
        keys: new Set([...same.flatMap((g) => [...g.keys]), ...keys]),
        parts,
      };
      for (const key of giver.keys) byKey.set(key, giver);
    }
  }
  return [...new Set(byKey.values())];
}

/** 名前を出していない寄附と、名前が読めない寄附。0円の行は除く */
function namelessIn(org: DonationOrg): [Money[], Money[]] {
  const some = (rows: Money[]) => rows.filter((row) => row.amount !== 0);
  const hidden = org.companies.filter((c) => c.name === null).flatMap((c) => c.gifts);
  return [some(hidden), some(org.unnamed)];
}
const namelessRows = (orgs: DonationOrg[]) => orgs.flatMap((org) => namelessIn(org).flat());

type Found = { row: Capital | undefined; conflict: boolean };

/** 名前がそのまま同じ記録だけを使う。名前を直したら、別の会社の資本金を当てない */
function capitalOf(giver: Giver, capitals: Capital[], year: string): Found {
  const names = new Set(giver.parts.map(({ company }) => plain(company.name ?? '')));
  const rows = capitals.filter((c) => c.year === year && names.has(plain(c.name)));
  return { row: rows[0], conflict: new Set(rows.map((c) => c.capital)).size > 1 };
}

/** 読み違えた名前が混ざっていても、どれか1つの名前で分かればよい */
function kindOf(giver: Giver): Kind {
  const names = [...giver.keys];
  if (names.some((name) => name.includes('相互会社'))) return '相互会社';
  return names.some((name) => /(株式|有限|合同|合資|合名)会社/.test(name)) ? '会社' : 'ほか';
}

/** 資本金から決まる上限。資本金が分からないか、資本金で決まらなければ null */
function limitFor(giver: Giver, { row, conflict }: Found): number | null {
  const capital = kindOf(giver) === '会社' && !conflict ? row?.capital : null;
  return capital ? limitOf(capital) : null;
}

/** 上限が決められないわけ */
function whyUnknown(giver: Giver, { row, conflict }: Found): string {
  const kind = kindOf(giver);
  if (kind === '相互会社') {
    return '相互会社には資本金が無く、上限の決まり方が法律と総務省の手引に書かれていません。';
  }
  if (kind !== '会社') {
    return '名前からは、資本金のある会社だと分かりません。会社でない団体の上限は、前の年の経費や人数で決まり、このアプリでは調べていません。';
  }
  if (conflict) return '1つにまとめた名前に、違う資本金の記録があります。';
  if (row === undefined) return 'この名前の会社の資本金を、まだ調べていません。';
  return `資本金が分かりません（${row.note}）。`;
}

/** 名前ごとの、出ている団体 */
function seenIn(giver: Giver): [string, Set<string>][] {
  const orgs = new Map([...giver.keys].map((key) => [key, new Set<string>()]));
  for (const { org, company } of giver.parts) {
    for (const name of [company.name ?? '', ...company.names]) orgs.get(plain(name))?.add(org.org);
  }
  return [...orgs];
}

/** 1字だけ違う名前の寄附者。同じ団体に両方出ていて similar に無いのは、人が「別の会社」と決めたもの */
function nearOf(giver: Giver, all: Map<Giver, [string, Set<string>][]>): Giver[] {
  const similar = new Set(giver.parts.flatMap(({ company }) => company.similar.map(plain)));
  const own = all.get(giver) ?? [];
  const near = [...all].filter(
    ([other, names]) =>
      other !== giver &&
      names.some(
        ([name, orgs]) =>
          similar.has(name) ||
          own.some(
            ([mine, mineIn]) => ![...mineIn].some((org) => orgs.has(org)) && oneOff(name, mine),
          ),
      ),
  );
  return near.map(([other]) => other);
}

/** その党・その年に寄附した会社の、上限のチェックの答え。報告書が無い年は空 */
export function limitConcerns(
  screen: Screen,
  data: Reports,
  donations: Donations,
  capitals: Capital[],
  party: string,
  year: string,
): Concern[] {
  const groups = screen.groups.filter((g) => g.year === year);
  const mine = groups.filter((g) => g.party === party);
  if (mine.length === 0) return [];
  const one = (title: string, answer: Answer, reason: string, facts: Fact[] = []): Concern => ({
    title,
    who: WHO,
    answer,
    reason,
    facts,
  });
  if (!donations.years.includes(year)) {
    return [one(TITLE, NO_PARTNER, 'この年の会社・団体の寄附の明細は、読んでいません。')];
  }
  if (!RULES.years.includes(year)) {
    return [one(TITLE, UNDECIDED, 'この年の上限の表を、まだ確かめていません。')];
  }

  // 1つでも団体が抜けていれば、全部の党への合計にならないので止まる
  const orgs = groups.map((g) => orgOf(donations, g));
  const groupOf = (org: DonationOrg): Group => {
    const found = groups.find((g) => g.org === org.org);
    if (found === undefined) throw new Error('寄附の一覧の団体に、数字がありません');
    return found;
  };
  // 逆に、数字の側に無い団体の寄附があるときも止まる
  for (const org of donations.orgs) if (org.year === year) groupOf(org);
  const own = orgs.filter((o) => mine.some((g) => g.org === o.org));
  const isOwn = (org: DonationOrg) => own.includes(org);
  const reportFor = (org: DonationOrg) => reportOf(data, groupOf(org));
  // ほかの党の明細に欠けがあっても、その会社の寄附が足りないかもしれない
  const missing = orgs.filter((o) => o.unread.length > 0 || o.unsorted > 0);
  const apart = orgs.filter(
    (o) => !missing.includes(o) && verdict(COMPANIES, groupOf(o), o) !== '合う',
  );
  const nameless = namelessRows(orgs);
  const gaps = [
    ...(missing.length > 0 ? ['まだ読めていないページか、種類の分からないページがあり'] : []),
    ...(apart.length > 0 ? ['明細が総括表の額と合わないか、確かめられない団体があり'] : []),
    ...(hasLost(nameless) ? ['名前の分からない寄附に読めない金額があり'] : []),
  ];
  const missingText =
    gaps.length > 0 ? `${gaps.join('、')}、この会社の寄附がほかにもあるかもしれません。` : '';
  const missingFacts = [
    ...missing.flatMap((o) =>
      places(`まだ読めていない明細のページ（${o.org}）`, o.unread, reportFor(o)),
    ),
    ...apart.flatMap((o): Fact[] => [
      {
        label: `明細を足した額と、総括表の額を比べた結果（${o.org}）`,
        value: verdict(COMPANIES, groupOf(o), o),
        state: '',
        links: [],
      },
      ...places(`小計などが合わない明細のページ（${o.org}）`, o.off ?? [], reportFor(o)),
    ]),
  ];
  const namelessFacts = (list: DonationOrg[]) =>
    list.flatMap((org) => {
      const [hidden, unnamed] = namelessIn(org);
      return [
        ...moneyFact(`名前を出していない寄附（${org.org}）`, hidden, reportFor(org)),
        ...moneyFact(`名前が読めない寄附（${org.org}）`, unnamed, reportFor(org)),
      ];
    });
  const aside =
    nameless.length > 0
      ? `名前の分からない寄附（${nameless.length.toLocaleString('ja-JP')}件 ${total(nameless)}）は、足していません。`
      : '';

  const all = new Map(giversOf(orgs).map((giver) => [giver, seenIn(giver)]));
  const lines: Concern[] = [];
  const small = { sure: [] as Giver[], lost: [] as Giver[], waiting: [] as Giver[] };
  for (const giver of all.keys()) {
    if (!giver.parts.some(({ org }) => isOwn(org))) continue;
    const rows = giftsOf(giver);
    const sum = known(rows);
    const lost = hasLost(rows);
    const found = capitalOf(giver, capitals, year);
    const limit = limitFor(giver, found);
    const near = nearOf(giver, all);
    const nearRows = near.flatMap(giftsOf);
    const both = sum + known(nearRows);

    // 1字違いの名前が同じ会社なら、資本金も同じ。資本金が分かるほうの上限で見る
    const nearLimits = near.map((other) => limitFor(other, capitalOf(other, capitals, year)));
    const together = limit ?? Math.min(...nearLimits.flatMap((x) => x ?? []));
    // どちらの資本金も分からない組は、いちばん低い上限で見る
    const unsure = near.filter((_, i) => nearLimits[i] === null);
    const lowOver =
      limit === null && unsure.length > 0 && sum + known(unsure.flatMap(giftsOf)) > LOWEST;
    const nearOver =
      near.length > 0 && (both > together || lowOver || (hasLost(nearRows) && both > 0));
    const namelessOver = limit !== null && both + known(nameless) > limit;
    // 同じ団体の別々の行が、ほかの党のまとめでつながった。別の会社かもしれないので、合計で決めない
    const mixed = new Set(giver.parts.map(({ org }) => org)).size < giver.parts.length;

    const over = limit !== null && sum > limit;
    const unknown = limit === null && sum > LOWEST;
    if (sum <= LOWEST && !over && !nearOver) {
      if (lost) small.lost.push(giver);
      else if (missingText) small.waiting.push(giver);
      else small.sure.push(giver);
      continue;
    }

    const notes = [
      ...(isUnseen(giver) ? ['名前は、まだ人が確かめていません。'] : []),
      ...(giver.parts.some(({ company }) => company.apart)
        ? ['同じ名前の別の会社の寄附が、混ざっているかもしれません。']
        : []),
      ...(limit !== null && found.row?.day === UNDATED
        ? ['資本金は公式の資料の額ですが、いつの額かは書かれていません。']
        : []),
    ].join('');
    const facts: Fact[] = [
      ...giver.parts.flatMap(({ org, company }) => {
        const g = groupOf(org);
        const money = isSummed(COMPANIES, g, org) ? org.sum : UNSEEN;
        const state = `名前は${company.status}、金額は${money}`;
        const name = mixed ? `「${company.name}」から` : '';
        return moneyFact(
          `${name}${g.role}（${org.org}）への寄附`,
          company.gifts,
          reportFor(org),
          state,
        );
      }),
      ...(giver.parts.length > 1
        ? [{ label: '寄附の合計', value: `${total(rows)}${lostNote(rows)}`, state: '', links: [] }]
        : []),
      ...(found.row?.capital && limit !== null
        ? [
            {
              label: '資本金',
              value: yen(found.row.capital),
              state: `${found.row.day}、${found.row.status}`,
              links: [{ href: found.row.source, text: found.row.document }],
            },
          ]
        : []),
      ...(limit !== null
        ? [
            {
              label: '資本金から決まる1年の上限',
              value: yen(limit),
              state: '',
              links: [{ href: RULES.guide, text: '総務省の手引の表' }],
            },
          ]
        : []),
      ...near.flatMap((other) =>
        other.parts.flatMap(({ org, company }) =>
          moneyFact(
            `1字だけ違う名前「${company.name}」`,
            company.gifts,
            reportFor(org),
            `名前は${company.status}`,
          ),
        ),
      ),
    ];
    const say = (answer: Answer, reason: string, more: Fact[] = []) =>
      lines.push(one(`${TITLE}：${giver.name}`, answer, `${reason}${notes}`, [...facts, ...more]));

    if (mixed && sum > LOWEST) {
      const why =
        '同じ会社としたまとめ方が、党によって違います。1つの会社かどうかが分からないので、合計では決められません。';
      say(UNDECIDED, why);
    } else if (over) {
      const gap = yen(sum - limit);
      say(
        CONCERN,
        `読み取った寄附の合計が、上限より${gap}多いです。名前・金額・資本金の読み違いのこともあります。`,
      );
    } else if (unknown) {
      const most =
        sum > HIGHEST
          ? `読み取った寄附の合計は、いちばん高い上限の1億円より${yen(sum - HIGHEST)}多いです。`
          : '';
      say(UNDECIDED, `${most}${whyUnknown(giver, found)}`);
    } else if (lost) {
      say(UNDECIDED, '読めない金額があるので、上限を超えていないかは分かりません。');
    } else if (nearOver) {
      const why = hasLost(nearRows)
        ? '1字だけ違う名前の寄附に、読めない金額があります。'
        : lowOver
          ? '1字だけ違う名前の寄附と足すと、いちばん低い上限の750万円を超えます。'
          : '1字だけ違う名前の寄附と足すと、上限を超えます。';
      say(UNDECIDED, `${why}同じ会社かどうかは分かりません。`);
    } else if (missingText) {
      say(UNDECIDED, missingText, [...missingFacts, ...namelessFacts(orgs)]);
    } else if (namelessOver) {
      const what =
        sum + known(nameless) > limit
          ? '名前の分からない寄附と'
          : '1字だけ違う名前の寄附と、名前の分からない寄附の両方を';
      const why = `${what}足すと、上限を超えます。同じ会社かどうかは分かりません。`;
      say(UNDECIDED, why, namelessFacts(orgs));
    } else {
      say(NOT_FOUND, `このアプリにある分（支部の分は無い）では、上限を超えていません。${aside}`);
    }
  }

  const LOW = `${TITLE}：合計が750万円までの会社・団体`;
  const count = (list: Giver[]) => list.length.toLocaleString('ja-JP');
  const unseenNote = (list: Giver[]) => {
    const unseen = list.filter(isUnseen);
    return unseen.length > 0
      ? `名前は、${count(unseen)}の会社・団体をまだ人が確かめていません。`
      : '';
  };
  const tally = (list: Giver[]): Fact => ({
    label: '会社・団体の数',
    value: count(list),
    state: '',
    links: [],
  });
  const lowest = 'いちばん低い上限が750万円なので、資本金は調べていません。';
  if (small.sure.length > 0) {
    const why = `このアプリにある分（支部の分は無い）では、上限を超えていません。${lowest}${aside}${unseenNote(small.sure)}`;
    lines.push(one(LOW, NOT_FOUND, why, [tally(small.sure)]));
  }
  if (small.waiting.length > 0) {
    const why = `読めた分は750万円までですが、${missingText}${unseenNote(small.waiting)}`;
    lines.push(
      one(LOW, UNDECIDED, why, [tally(small.waiting), ...missingFacts, ...namelessFacts(orgs)]),
    );
  }
  if (small.lost.length > 0) {
    const facts = orgs.flatMap((org) => {
      const rows = small.lost
        .flatMap((g) => g.parts)
        .filter((p) => p.org === org)
        .flatMap((p) => p.company.gifts);
      return moneyFact(`読めない金額がある会社・団体の寄附（${org.org}）`, rows, reportFor(org));
    });
    const why = '読めない金額があるので、上限を超えていないかは分かりません。';
    lines.push(one(LOW, UNDECIDED, `${why}${unseenNote(small.lost)}`, facts));
  }

  if (namelessRows(own).length > 0) {
    const why = 'どの会社・団体からの寄附か分からないので、ほかの寄附と足せません。';
    lines.push(one(`${TITLE}：名前の分からない寄附`, UNDECIDED, why, namelessFacts(own)));
  }
  if (lines.length > 0) return lines;

  if (own.every((org) => isZero(COMPANIES, groupOf(org), org))) {
    return [one(TITLE, NO_PARTNER, '会社・団体からの寄附は、総括表で0円です。')];
  }
  const facts = own.flatMap((org) => [
    ...places(`まだ読めていない明細のページ（${org.org}）`, org.unread, reportFor(org)),
    ...moneyFact(`名前が載っていない寄附（${org.org}）`, org.others, reportFor(org)),
  ]);
  return [one(TITLE, UNDECIDED, 'だれからの寄附かが分かる明細がありません。', facts)];
}
