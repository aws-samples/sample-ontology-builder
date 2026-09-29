import { defineConfig, devices } from '@playwright/test';

// A browser over the web app and an API of its own: in memory, dev sign-in, nothing
// deployed read or written. Ports of their own so a running `mise run dev` is left alone.
const API = 8411;
const WEB = 4411;

export default defineConfig({
  testDir: 'e2e',
  fullyParallel: false,
  // Every test reads and writes the one in-memory API: one at a time, files included.
  workers: 1,
  retries: 0,
  reporter: 'list',
  use: {
    baseURL: `http://localhost:${WEB}`,
    locale: 'ko-KR',
    trace: 'retain-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: [
    {
      command: `uv run uvicorn knoria_api.app:create_app --factory --port ${API}`,
      cwd: '../..',
      env: { KNORIA_AUTH_MODE: 'dev', KNORIA_TABLE_NAME: '' },
      url: `http://localhost:${API}/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: `pnpm exec vite --port ${WEB} --strictPort`,
      env: { KNORIA_API_URL: `http://localhost:${API}` },
      url: `http://localhost:${WEB}`,
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
});
