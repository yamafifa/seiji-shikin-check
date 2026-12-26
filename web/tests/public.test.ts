// 公開用に作ったものに、報告書の PDF・画像と、確認の画面が入らないこと
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, extname, join, resolve } from 'node:path';
import { build } from 'vite';
import { afterAll, beforeAll, expect, test } from 'vitest';

/** グラフの画面にもある言葉。これを増やすときは、確認の画面から混ざったのではないと確かめる */
const COMMON = new Set([
  '数字の食い違い',
  '計算できない',
  'ページを開く',
  '事業収入の合計',
  '支出の表の',
  'あるか分からない',
  '政党交付金',
  '総務省の交付先の一覧に無い',
  '団体の名前ではない',
  '明細のページ',
  '総括表の額',
]);

/** 確認の画面のコードにある、5字以上続く日本語。言葉を足しても、ここは書きかえずに済む */
const WORDS = [
  '全部見た',
  '見本：',
  ...new Set(
    [
      'confirm.py',
      'confirm_html.py',
      'confirm_server.py',
      'confirm_donations.py',
      'confirm_donations_html.py',
      'confirm_donations_server.py',
    ].flatMap((name) => {
      const code = readFileSync(resolve('../src/seiji_shikin', name), 'utf8');
      // 説明の文と「#」の行は、画面に出ない
      const shown = code.replace(/^ *"""[^"]*"""$/gm, '').replace(/#.*$/gm, '');
      return shown.match(/[ぁ-んァ-ヶー一-龠、。「」]{5,}/g) ?? [];
    }),
  ),
].filter((word) => !COMMON.has(word));

// 「入れてはいけないファイル」の検査が、この見本に反応しないよう、分けて書く
const PDF = ['%PD', 'F-'].join('');
const PDF_TEXT = ['JVBER', 'i0'].join('');
const PNG_TEXT = ['iVBORw0', 'KGgo'].join('');
const JPEG_TEXT = ['/9j', '/4'].join('');
const IMAGE_URL = ['data:', 'image/'].join('');

const BAD: [string, RegExp][] = [
  ['PDF', new RegExp(`${PDF}|${PDF_TEXT}|application/pdf|255044462d`, 'i')],
  ['画像', new RegExp(`${IMAGE_URL}|image/(png|jpeg|webp|gif|bmp|tiff)|\\x89PNG|89504e47`, 'i')],
  ['画像', new RegExp(`${PNG_TEXT}|/9j/[2-7]|UklGR|R0lGOD|SUkqA|TU0AK`)],
  // 形の分からない画像も、文字に置きかえると、区切りの無い長い並びになる
  ['長い文字の並び', /[A-Za-z0-9+/]{160}/],
  [
    '確認の画面の番地',
    /127\.0\.0\.1|localhost|\[::1\]|0\.0\.0\.0|:518\d|\/(page|donations|political)\/|["'`]\/(donations|political)["'`?]|show=|seiji_shikin/,
  ],
  ['確認の画面の言葉', new RegExp(WORDS.join('|'))],
];

/** 1つのファイルの、公開してはいけない理由 */
function reasons(content: Buffer): string[] {
  const texts = [content.toString('latin1'), content.toString('utf8')];
  return BAD.filter(([, bad]) => texts.some((text) => bad.test(text))).map(([why]) => why);
}

/** 公開してはいけないものを、名前と理由で全部返す */
function leaks(folder: string): string[] {
  const found: string[] = [];
  for (const entry of readdirSync(folder, { recursive: true, withFileTypes: true })) {
    if (entry.isDirectory()) continue;
    if (!entry.isFile() || !['.html', '.js', '.css'].includes(extname(entry.name))) {
      found.push(`${entry.name}：種類`);
    }
    if (!entry.isFile()) continue;
    const why = reasons(readFileSync(join(entry.parentPath, entry.name)));
    found.push(...why.map((one) => `${entry.name}：${one}`));
  }
  return found;
}

let folder: string;

beforeAll(async () => {
  folder = mkdtempSync(join(tmpdir(), 'public-'));
  await build({
    configFile: resolve('vite.config.ts'),
    build: { outDir: folder, emptyOutDir: false },
    logLevel: 'silent',
  });
});

afterAll(() => rmSync(folder, { recursive: true }));

test('公開用に作ったものは、HTML・JavaScript・CSS だけで、報告書も確認の画面も入っていない', () => {
  const kinds = readdirSync(folder, { recursive: true, encoding: 'utf8' }).map((n) => extname(n));
  expect(new Set(kinds.filter(Boolean))).toEqual(new Set(['.html', '.js', '.css']));
  expect(leaks(folder)).toEqual([]);
});

test.each([
  ['report.pdf', `${PDF}1.7`],
  ['assets/page.png', 'x'],
  ['assets/page', 'x'],
  ['assets/a.svg', '<svg/>'],
  ['assets/a.js.map', '{}'],
  ['assets/a.js', `const a = "${IMAGE_URL}png;base64,AAAA"`],
  ['assets/b.js', `const a = "${PNG_TEXT}AAAANSUhEUg"`],
  ['assets/c.js', `const a = "${JPEG_TEXT}AAQSkZJRg"`],
  ['assets/d.js', `const a = "${PDF_TEXT}xLjcK"`],
  ['assets/e.css', `a { background: url(${IMAGE_URL}webp;base64,UklGRg) }`],
  ['assets/f.js', `fetch("http://127.0.0.1:5180/")`],
  ['assets/g.js', `open("http://[::1]:5180/")`],
  ['assets/h.js', 'open("/page/R7-13-none-0123456789ab/image")'],
  ['assets/h2.js', 'open("/donations/R7-name-0123456789ab")'],
  ['assets/h3.js', 'open("/political/R7-political-name-0123456789ab")'],
  ['assets/h4.js', 'open("/political")'],
  ['assets/i.js', 'open("http://[::1]:5181/?show=left")'],
  ['assets/j.js', `const a = "Qk${'AbC0'.repeat(50)}"`],
  ['assets/k.js', `const a = "${['SUk', 'qAAgAAAA'].join('')}"`],
  ['assets/l.js', `const a = "${['8950', '4e470d0a1a0a'].join('')}"`],
])('わざと混ぜると見つける：%s', (name, text) => {
  const path = join(folder, name);
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, text);
  try {
    expect(leaks(folder)).not.toEqual([]);
  } finally {
    rmSync(path);
  }
  expect(leaks(folder)).toEqual([]);
});

test('確認の画面の文は、どれを混ぜても見つける', () => {
  for (const word of WORDS) {
    expect(reasons(Buffer.from(`<p>${word}</p>`)), word).toEqual(['確認の画面の言葉']);
  }
});

test('探す言葉は、確認の画面の文から拾えている', () => {
  expect(WORDS.length).toBeGreaterThan(30);
  for (const word of [
    '読み取りの確認',
    '変えた所だけ保存',
    'このページは、画像を出せません。',
    'けたが多すぎます',
  ]) {
    expect(WORDS).toContain(word);
  }
  expect(readFileSync(resolve('../src/seiji_shikin/confirm_server.py'), 'utf8')).toMatch(
    /PORT = 5180/,
  );
});

test('グラフの画面のコードは、どこのサーバーにも取りに行かない', () => {
  const files = readdirSync('src', { encoding: 'utf8' }).map((name) => `src/${name}`);
  expect(files).toContain('src/main.ts');
  for (const file of [...files, 'index.html']) {
    const text = readFileSync(file, 'utf8');
    expect(text, file).not.toMatch(/fetch\(|XMLHttpRequest|WebSocket|EventSource|sendBeacon|<form/);
    for (const [, bad] of BAD) expect(text, file).not.toMatch(bad);
  }
});
