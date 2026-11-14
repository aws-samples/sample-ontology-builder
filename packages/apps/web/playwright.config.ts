import { defineConfig, devices } from '@playwright/test';

// A browser over the web app and an API of its own: in memory, dev sign-in, nothing
// deployed read or written. Ports of their own so a running `mise run dev` is left alone.
// `pnpm e2e` builds first, outside the test/server deadlines. Keep React's development
// checks and StrictMode, without Vite compiling hundreds of modules during the first page.
const API = Number(process.env.KNORIA_E2E_API_PORT ?? 8411);
const WEB = Number(process.env.KNORIA_E2E_WEB_PORT ?? 4411);

export default defineConfig({
  testDir: 'e2e',
  fullyParallel: false,
  // Every test reads and writes the one in-memory API: one at a time, files included.
  workers: 1,
  // CI's shared runners are several times slower than a laptop: a test that waits on the
  // page there gets three times as long, and one more try, which the report marks flaky.
  retries: process.env.CI ? 1 : 0,
  expect: { timeout: process.env.CI ? 15_000 : 5_000 },
  // A whole test as well: a long one (registering from a sheet, an evaluation run through)
  // takes 5 s here and about six times that there, past the default 30 s.
  timeout: process.env.CI ? 90_000 : 30_000,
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
      cwd: '../../..',
      // An MCP client ID gives the in-memory API its offline issuer of project-limited
      // connections (knoria_api.app), so the connection screens run against it.
      env: {
        KNORIA_AUTH_MODE: 'dev',
        KNORIA_TABLE_NAME: '',
        KNORIA_MCP_CLIENT_ID: 'all-projects-client',
      },
      url: `http://localhost:${API}/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: `pnpm exec vite preview --mode development --outDir .e2e-dist --port ${WEB} --strictPort`,
      env: { KNORIA_API_URL: `http://localhost:${API}` },
      url: `http://localhost:${WEB}`,
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
});
