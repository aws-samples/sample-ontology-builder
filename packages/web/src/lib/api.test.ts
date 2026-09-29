import { afterEach, expect, test, vi } from 'vitest';
import { ApiError, request } from './api';

afterEach(() => vi.unstubAllGlobals());

test('a response with no body is a success with nothing to read, not an error', async () => {
  for (const status of [204, 205]) {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(null, { status })),
    );
    await expect(request<void>('/projects/p1/documents/d1', { method: 'DELETE' })).resolves.toBe(
      undefined,
    );
  }
});

test('a body is read as JSON, and a failure is an error with what the server said', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ id: 'd1' })),
  );
  await expect(request('/x')).resolves.toEqual({ id: 'd1' });
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ detail: 'nope' }, { status: 409 })),
  );
  await expect(request('/x')).rejects.toEqual(new ApiError(409, 'nope'));
});

test('a request refused for its sign-in asks to sign in again, and still fails', async () => {
  const { setUnauthorizedHandler } = await import('./api');
  const again = vi.fn();
  setUnauthorizedHandler(again);
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ detail: 'expired' }, { status: 401 })),
  );
  await expect(request('/x')).rejects.toEqual(new ApiError(401, 'expired'));
  expect(again).toHaveBeenCalledTimes(1);
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ detail: 'no' }, { status: 403 })),
  );
  await expect(request('/x')).rejects.toEqual(new ApiError(403, 'no'));
  expect(again).toHaveBeenCalledTimes(1);
  setUnauthorizedHandler(() => {});
});
