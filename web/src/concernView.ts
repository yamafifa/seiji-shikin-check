// 党の詳しい画面の「要確認」の一覧。答えは concern.ts が決める
import {
  ANSWERS,
  type Answer,
  CONCERN,
  type Concern,
  type Fact,
  NO_PARTNER,
  UNDECIDED,
} from './concern';
import { CHANGE_TEXT } from './rules';
import { type Child, h, outside } from './view';

const TITLE = '「要確認」のチェック';
const NOTES = [
  '数字の食い違いや大きな変化を見つけて、理由と、比べた数字と、元の PDF のページを出します。「要確認」は、人が元の報告書を見て確かめる所という意味で、良い悪いを決めるものではありません。',
  '1つの読み違いが、いくつものチェックに出ることがあります。数字は、パソコンのソフトなどで読み取ったものです。「未確認」は、まだ人が元の PDF と見比べていないという意味です。',
  `大きな増減は、本年の収入・支出・次の年への繰越しを前の年と比べ、${CHANGE_TEXT}のときに「${CONCERN}」とします。どの党も同じものさしです。`,
  '会社の寄附の上限は、資本金で決まります。1つの会社が1年に出した寄附を、このアプリにある全部の政党の本部と政治資金団体で足して比べます。支部への寄附と、名前が載っていない寄附（その他の寄附）は入っていません。同じ名前の別の会社は見分けられません。',
];
const MEANING: Record<Answer, string> = {
  要確認: '数字が食い違う所か、決めたものさしを超えた所です。',
  判定できない: '読めない・行き先が分からないなど、決めるための材料が足りない所です。',
  比べられない: '前の年や明細など、比べる相手が無い所です。',
  この比べ方では食い違いは見つからなかった: '正しいと確かめたわけではありません。',
};

const count = (all: Concern[], answer: Answer) => all.filter((c) => c.answer === answer).length;

const factLine = ({ label, value, state, links }: Fact) =>
  h(
    'li',
    {},
    [label, value].filter(Boolean).join('：'),
    state === '' ? '' : `（${state}）`,
    ...links.flatMap(({ href, text }, i) => [i === 0 ? ' ' : '、', outside(href, {}, text)]),
  );

const concernLine = (c: Concern) =>
  h(
    'li',
    {},
    h('strong', {}, c.title),
    h('p', {}, c.reason),
    ...(c.facts.length > 0 ? [h('ul', {}, ...c.facts.map(factLine))] : []),
  );

/** 1つの答えの分を、団体ごとにまとめる */
const byOrg = (list: Concern[]): Child[] =>
  [...new Set(list.map((c) => c.who))].map((who) =>
    h(
      'div',
      { class: 'org' },
      h('h4', {}, who),
      h('ul', { class: 'concerns' }, ...list.filter((c) => c.who === who).map(concernLine)),
    ),
  );

function answerPart(all: Concern[], answer: Answer): HTMLElement {
  const list = all.filter((c) => c.answer === answer);
  const title = h('h3', {}, `${answer}：${list.length}件`);
  const meaning = h('p', { class: 'note' }, MEANING[answer]);
  if (list.length === 0) return h('div', { class: 'answer' }, title, meaning);
  const body =
    answer === CONCERN
      ? byOrg(list)
      : [h('details', {}, h('summary', {}, `${list.length}件を見る`), ...byOrg(list))];
  return h('div', { class: 'answer' }, title, meaning, ...body);
}

/** 画面の上に出す件数とボタン、下に出す一覧 */
export function concernParts(all: Concern[]): { top: HTMLElement; list: HTMLElement } {
  const heading = h('h2', { tabindex: '-1' }, TITLE);
  const found = count(all, CONCERN);
  const [undecided, alone] = [count(all, UNDECIDED), count(all, NO_PARTNER)];
  const left = `確かめきれていないものが${undecided + alone}件あります（${UNDECIDED} ${undecided}件、${NO_PARTNER} ${alone}件）。`;
  const summary =
    all.length === 0
      ? 'この年の収支報告書は一覧に無いので、チェックしていません。'
      : found > 0
        ? `「${CONCERN}」が${found}件あります。ほかに、${left}`
        : `「${CONCERN}」は、この比べ方では見つかりませんでした。${left}`;

  // 番地に「#」を使っているので、ページの中へのリンクは作れない。ボタンで移る
  const button = h('button', { type: 'button' }, `${TITLE}を見る`);
  button.addEventListener('click', () => {
    heading.scrollIntoView?.();
    heading.focus({ preventScroll: true });
  });
  const list = h(
    'section',
    { 'aria-label': TITLE },
    heading,
    ...NOTES.map((note) => h('p', { class: 'note' }, note)),
    h('p', {}, all.length === 0 ? summary : `${summary}チェックは全部で${all.length}件です。`),
    ...(all.length === 0 ? [] : ANSWERS.map((answer) => answerPart(all, answer))),
  );
  return { top: h('div', { class: 'jump' }, h('p', {}, summary), button), list };
}
