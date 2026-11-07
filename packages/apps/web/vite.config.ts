import react from '@vitejs/plugin-react';
import { defineConfig, loadEnv } from 'vite';
import { configDefaults } from 'vitest/config';
import { e2eBundleOwnership } from './e2e-build';

export default defineConfig(({ mode }) => {
  const env = { ...loadEnv(mode, process.cwd(), 'KNORIA_'), ...process.env };
  return {
    plugins: [react(), ...(env.KNORIA_E2E_BUNDLE_METADATA === '1' ? [e2eBundleOwnership()] : [])],
    server: {
      port: 4400,
      strictPort: true,
      // The API runs separately (`mise run backend`); proxying keeps the browser same-origin.
      // KNORIA_API_URL points a second dev server at another local API (default: `mise run backend`).
      proxy: {
        // An isolated local API may serve new answer translation routes during UI work.
        ...(env.KNORIA_WORDING_API_URL
          ? {
              '^/api/projects/[^/]+/chat/questions/[^/]+/wording$': {
                target: env.KNORIA_WORDING_API_URL,
                rewrite: (path: string) => path.replace(/^\/api/, ''),
              },
            }
          : {}),
        '/api': {
          target: env.KNORIA_API_URL ?? 'http://localhost:8400',
          rewrite: (path) => path.replace(/^\/api/, ''),
          ws: true,
        },
        // The steward agent (`mise run steward`), as AgentCore Runtime serves it.
        '/steward': {
          target: env.KNORIA_STEWARD_URL ?? 'http://localhost:8080',
          rewrite: (path) => path.replace(/^\/steward/, ''),
        },
        // The answerer (`mise run answerer-live`), as AgentCore Runtime serves it. The web
        // streams from it once config.json names a runtime and turns answerStream on; any
        // name does here, the local runtime serving /invocations alone.
        '/answerer': {
          target: env.KNORIA_ANSWERER_URL ?? 'http://localhost:8081',
          rewrite: (path) => path.replace(/^\/answerer(\/runtimes\/[^/]+)?/, ''),
        },
        '/evaluator': {
          target: env.KNORIA_EVALUATOR_URL ?? 'http://localhost:8082',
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
  };
});
