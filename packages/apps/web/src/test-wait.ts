import { vi } from 'vitest';

/** How long a test waits for something to come true, before it fails. */
export const WAIT_MS = 5000;

/**
 * Waits until `check` passes (or returns without throwing), as vi.waitFor does, but for
 * as long as Testing Library's finds wait (test-setup.ts), not vitest's default second:
 * a full run on a busy machine can take longer than a second to render. Tests use this,
 * never vi.waitFor itself (eslint.config.js holds it).
 */
export function waitUntil<T>(check: () => T | Promise<T>): Promise<T> {
  return vi.waitFor(check, { timeout: WAIT_MS });
}
