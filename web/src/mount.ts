// 番地に合う画面を出す
import { type Screen, yearName } from './data';
import type { Donations } from './donation';
import type { Capital } from './limitConcern';
import { partyView, type Reports } from './party';
import { compareAddress, type Place, partyAddress, placeOf } from './route';
import { h, tips, yearView } from './view';

const TITLE = '政党のお金を見比べる';
const SCOPE = '政党本部と政治資金団体の分だけ。支部の分は含まない';

function yearButtons(years: string[], now: string, go: (year: string) => void): HTMLElement {
  return h(
    'nav',
    { 'aria-label': '見る年' },
    ...years.map((year) => {
      const button = h(
        'button',
        { type: 'button', 'aria-pressed': String(year === now) },
        yearName(year),
      );
      // 今の年をもう一度押しても、履歴を増やさない（「戻る」が効かないように見える）
      button.addEventListener('click', () => year !== now && go(year));
      return button;
    }),
  );
}

const nameOf = (place: Place) => (place.kind === 'party' ? place.party : '');

export function mount(
  root: HTMLElement,
  screen: Screen,
  reports: Reports,
  donations: Donations,
  political: Donations,
  capitals: Capital[],
): void {
  const page = h('div', {});
  let shown: Place = { kind: 'missing' };

  const focus = (selector: string) =>
    page.querySelector<HTMLElement>(selector)?.focus({ preventScroll: true });

  /** 同じ画面のまま、年だけを替える */
  const change = (address: string) => {
    history.pushState(null, '', address);
    show();
    focus('nav [aria-pressed="true"]');
  };

  const show = () => {
    const place = placeOf(location.hash, screen.years, reports.parties);
    shown = place;
    hideTip();
    if (place.kind === 'missing') {
      document.title = `見つからない｜${TITLE}`;
      page.replaceChildren(
        h(
          'header',
          {},
          h('h1', { tabindex: '-1' }, '見つからない'),
          h('p', {}, 'この番地の党か年は、一覧にありません。'),
          h('p', {}, h('a', { href: compareAddress(screen.years[0] ?? '') }, '比べる画面に戻る')),
        ),
      );
    } else if (place.kind === 'party') {
      const { party, year } = place;
      document.title = `${party} ${yearName(year)}｜${TITLE}`;
      page.replaceChildren(
        h(
          'header',
          {},
          h('p', {}, h('a', { href: compareAddress(year) }, `← ${yearName(year)}の比べる画面へ`)),
          h('h1', { tabindex: '-1' }, party),
          h('p', {}, '総務省が公表した収支報告書の数字です。'),
          h('p', { class: 'scope' }, SCOPE),
        ),
        yearButtons(screen.years, year, (to) => change(partyAddress(to, party))),
        partyView(screen, reports, donations, political, capitals, party, year),
      );
    } else {
      document.title = TITLE;
      page.replaceChildren(
        h(
          'header',
          {},
          h('h1', { tabindex: '-1' }, TITLE),
          h(
            'p',
            {},
            '総務省が公表した収支報告書の数字です。棒や帯を押すと、元の PDF の同じページが開きます。党の名前を押すと、その党の詳しい画面に移ります。',
          ),
          h('p', { class: 'scope' }, SCOPE),
          h(
            'p',
            {},
            '同じ党の本部と政治資金団体は、互いにお金をやり取りすることがあります。2本の棒を足しても、党全体の額にはなりません。',
          ),
        ),
        yearButtons(screen.years, place.year, (to) => change(compareAddress(to))),
        yearView(screen, place.year),
      );
      page.querySelectorAll('a.party').forEach((link, i) => {
        link.addEventListener('click', () => {
          // 押した位置を、比べる画面の履歴に残す。戻ったときに、そこへ戻す（並びがずれていたら、同じ党へ）
          history.replaceState({ pressed: i }, '');
        });
      });
    }
  };

  // リンクを押したとき・ブラウザの「戻る」「進む」・番地を書きかえたとき
  window.addEventListener('hashchange', () => {
    const before = shown;
    show();
    const links = [...page.querySelectorAll<HTMLElement>('a.party')];
    const link =
      before.kind === 'party' && shown.kind === 'compare'
        ? [links[history.state?.pressed], ...links].find((l) => l?.textContent === before.party)
        : undefined;
    if (link) {
      link.scrollIntoView?.({ block: 'center' });
      link.focus({ preventScroll: true });
    } else if (
      shown.kind !== 'missing' &&
      before.kind === shown.kind &&
      nameOf(before) === nameOf(shown)
    ) {
      focus('nav [aria-pressed="true"]'); // 年だけが替わった
    } else {
      document.documentElement.scrollTop = 0;
      focus('h1');
    }
  });

  root.replaceChildren(page);
  const hideTip = tips(root);
  show();
}
