// 開発用のサーバーが、web/ の外を出さないこと。本物の設定で立てて、本当に取りに行く
import {
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  rmdirSync,
  rmSync,
  writeFileSync,
} from 'node:fs';
import { request } from 'node:http';
import type { AddressInfo } from 'node:net';
import { resolve } from 'node:path';
import { createServer, type ViteDevServer } from 'vite';
import { afterAll, beforeAll, expect, test } from 'vitest';
import config from '../vite.config';

const SECRET = 'himitsu-no-mojiretsu';
const repository = resolve('..');
const local = `${repository}/local`;
const file = `${local}/web-test-${process.pid}.txt`;
const madeLocal = !existsSync(local);
let server: ViteDevServer;
let address: AddressInfo;

/** fetch は「..」を先に片づけるので、書いたままの道を送れる request を使う */
function get(path: string): Promise<{ status: number; body: string }> {
  return new Promise((done, fail) => {
    request({ host: address.address, port: address.port, path }, (response) => {
      let body = '';
      response.setEncoding('utf8');
      response.on('data', (text: string) => {
        body += text;
      });
      response.on('end', () => done({ status: response.statusCode ?? 0, body }));
    })
      .on('error', fail)
      .end();
  });
}

beforeAll(async () => {
  mkdirSync(local, { recursive: true });
  writeFileSync(file, SECRET);
  server = await createServer({
    configFile: resolve('vite.config.ts'),
    server: { port: 0 },
    logLevel: 'silent',
  });
  await server.listen();
  address = server.httpServer?.address() as AddressInfo;
});

afterAll(async () => {
  await server.close();
  rmSync(file);
  // ほかの命令が、この間に PDF を入れているかもしれないので、空のときだけ消す
  if (madeLocal && readdirSync(local).length === 0) rmdirSync(local);
});

test('このパソコンの中からだけ開ける', () => {
  expect(address.address).toBe('127.0.0.1');
  expect([config.server?.host, config.preview?.host]).toEqual(['127.0.0.1', '127.0.0.1']);
});

test('画面そのものは開ける', async () => {
  const page = await get('/');
  expect(page.status).toBe(200);
  expect(page.body).toContain('id="app"');
  expect((await get('/src/view.ts')).status).toBe(200);
});

const name = file.slice(repository.length + 1);
test.each([
  `/@fs${file}`,
  `/@fs/${file}`,
  `/@fs${file}?raw`,
  `/@fs${file}?import&raw`,
  `/@fs${file}?url`,
  `/@fs${file}?inline&import`,
  `/@fs${file}?raw??`,
  `/@fs${resolve('.')}/../${name}`,
  `/@fs${resolve('.')}/%2e%2e/${name}?raw`,
  `/../${name}`,
  `/%2e%2e/${name}`,
  `/..%2f${name}?raw`,
  `/${name}`,
  `${file}?import&raw`,
])('local/ の中は URL で開けない：%s', async (path) => {
  const { body } = await get(path);
  expect(body).not.toContain(SECRET);
  expect(body).not.toContain(Buffer.from(SECRET).toString('base64'));
});

test('外のサイトと通信しない：許すのは自分の所だけで、外の部品を読む行が無い', () => {
  const html = readFileSync('index.html', 'utf8');
  expect(html).toContain("default-src 'self'");
  expect(html).toContain('http-equiv="x-dns-prefetch-control" content="off"');
  expect(html).not.toMatch(/https?:/);
  const sources = readdirSync('src').filter((name) => /\.(ts|css)$/.test(name));
  expect(sources).toContain('party.ts');
  for (const source of sources.map((name) => `src/${name}`)) {
    expect(readFileSync(source, 'utf8'), source).not.toMatch(/https?:|@import|fetch\(/);
  }
});
