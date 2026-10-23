import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';
import { configDefaults } from 'vitest/config';

export default defineConfig({
  plugins: [react()],
  server: {
    port: 4400,
    strictPort: true,
    // The API runs separately (`mise run backend`); proxying keeps the browser same-origin.
    // KNORIA_API_URL points a second dev server at another local API (default: `mise run backend`).
    proxy: {
      // An isolated local API may serve new answer translation routes during UI work.
      ...(process.env.KNORIA_WORDING_API_URL
        ? {
            '^/api/projects/[^/]+/chat/questions/[^/]+/wording$': {
              target: process.env.KNORIA_WORDING_API_URL,
              rewrite: (path: string) => path.replace(/^\/api/, ''),
            },
          }
        : {}),
      '/api': {
        target: process.env.KNORIA_API_URL ?? 'http://localhost:8400',
        rewrite: (path) => path.replace(/^\/api/, ''),
        ws: true,
      },
      // The steward agent (`mise run steward`), as AgentCore Runtime serves it.
      '/steward': {
        target: process.env.KNORIA_STEWARD_URL ?? 'http://localhost:8080',
        rewrite: (path) => path.replace(/^\/steward/, ''),
      },
      // The answerer (`mise run answerer-live`), as AgentCore Runtime serves it. The web
      // streams from it once config.json names a runtime and turns answerStream on; any
      // name does here, the local runtime serving /invocations alone.
      '/answerer': {
        target: process.env.KNORIA_ANSWERER_URL ?? 'http://localhost:8081',
        rewrite: (path) => path.replace(/^\/answerer(\/runtimes\/[^/]+)?/, ''),
      },
      '/evaluator': {
        target: process.env.KNORIA_EVALUATOR_URL ?? 'http://localhost:8082',
        rewrite: (path) => path.replace(/^\/evaluator(\/runtimes\/[^/]+)?/, ''),
      },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test-setup.ts'],
    // Room for a find that waits its whole asyncUtilTimeout (test-setup.ts) under load.
    testTimeout: 15_000,
    // The browser tests run under Playwright (`pnpm e2e`).
    exclude: [...configDefaults.exclude, 'e2e/**'],
  },
});
