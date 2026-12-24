import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vitest/config';

const here = fileURLToPath(new URL('.', import.meta.url));

export default defineConfig({
  root: here,
  // このパソコンの中からだけ開ける。web/ の外（報告書の PDF がある local/ など）は出さない
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    cors: false,
    fs: { strict: true, allow: [here] },
  },
  preview: { host: '127.0.0.1', port: 4173, strictPort: true, cors: false },
});
