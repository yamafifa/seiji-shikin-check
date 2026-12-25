// 画面の番地。#R7 は比べる画面、#R7/党の名前 は党の詳しい画面

export type Place =
  | { kind: 'compare'; year: string }
  | { kind: 'party'; year: string; party: string }
  | { kind: 'missing' };

export const compareAddress = (year: string): string => `#${year}`;
export const partyAddress = (year: string, party: string): string =>
  `#${year}/${encodeURIComponent(party)}`;

/** 番地から、どの画面かを決める。一覧に無い年・党と、読めない番地は missing */
export function placeOf(hash: string, years: string[], parties: string[]): Place {
  const text = hash.replace(/^#/, '');
  const first = years[0];
  if (text === '' && first !== undefined) return { kind: 'compare', year: first };
  const [year = '', code, ...more] = text.split('/');
  if (!years.includes(year) || more.length > 0) return { kind: 'missing' };
  if (code === undefined) return { kind: 'compare', year };
  let party: string;
  try {
    party = decodeURIComponent(code);
  } catch {
    return { kind: 'missing' }; // % の書き間違い
  }
  return parties.includes(party) ? { kind: 'party', year, party } : { kind: 'missing' };
}
