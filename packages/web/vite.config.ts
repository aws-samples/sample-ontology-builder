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
      '/api': {
        target: process.env.KNORIA_API_URL ?? 'http://localhost:8400',
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
      // The steward agent (`mise run steward`), as AgentCore Runtime serves it.
      '/steward': {
        target: process.env.KNORIA_STEWARD_URL ?? 'http://localhost:8080',
        rewrite: (path) => path.replace(/^\/steward/, ''),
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
