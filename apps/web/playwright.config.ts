import { defineConfig } from '@playwright/test';
import { fileURLToPath } from 'node:url';

const python = fileURLToPath(new URL(
  process.platform === 'win32' ? '../../.venv/Scripts/python.exe' : '../../.venv/bin/python',
  import.meta.url,
));
const watchBrowser = process.env.RAG_TEST_VISIBLE_BROWSER === '1';
const managedBrowser = process.env.RAG_MANAGED_BROWSER === '1';

export default defineConfig({
  testDir: './tests',
  use: {
    baseURL: 'http://127.0.0.1:15173', headless: !watchBrowser, channel: 'msedge', actionTimeout: 15_000,
    launchOptions: watchBrowser ? { slowMo: 200 } : {},
    screenshot: 'off', video: 'off', trace: 'off',
  },
  webServer: managedBrowser ? undefined : [
    {
      command: `"${python}" -m uvicorn rag_api.main:app --host 127.0.0.1 --port 18000`,
      url: 'http://127.0.0.1:18000/api/v1/health',
      reuseExistingServer: false,
    },
    { command: 'npm run dev -- --port 15173', env: { RAG_API_PROXY: 'http://127.0.0.1:18000' }, url: 'http://127.0.0.1:15173', reuseExistingServer: false },
  ],
});


