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

test('a coded refusal is said in the reader language, and an unknown code by its own message', async () => {
  const { errorMessage } = await import('./api');
  expect(
    errorMessage({
      code: 'knowledge.base_moved',
      base_version: 5,
      active_version: 7,
      message: '한국어',
    }),
  ).toBe('지식이 v5에서 v7로 바뀌었습니다. 무엇이 바뀌는지 다시 확인한 뒤 적용해 주세요.');
  expect(errorMessage({ code: 'something.else', message: 'as the server put it' })).toBe(
    'as the server put it',
  );
  // An edit the engine refused: its metrics and their problems, or to be tried again.
  expect(
    errorMessage({
      code: 'knowledge.edit_invalid',
      message: 'x',
      metrics: { 'g.pay.paid': ["channel에 없는 값 'shop'"] },
    }),
  ).toBe(
    "원천에서 확인되지 않는 지표가 있어 적용하지 않았습니다. g.pay.paid: channel에 없는 값 'shop'",
  );
  expect(errorMessage({ code: 'knowledge.verify_retry', message: 'x', unfinished: ['m'] })).toBe(
    '원천이 지금 확인에 답하지 못해 적용하지 않았습니다. 잠시 뒤 다시 적용해 주세요.',
  );
  expect(
    errorMessage({ code: 'knowledge.verify_too_many', message: 'x', metrics: 13, most: 12 }),
  ).toBe('한 번에 확인할 수 있는 지표는 12개입니다(13개). 나눠서 적용해 주세요.');
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      Response.json(
        { detail: { code: 'knowledge.impact_stale', active_version: 8, message: 'x' } },
        { status: 409 },
      ),
    ),
  );
  await expect(request('/x')).rejects.toEqual(
    new ApiError(409, '영향을 확인한 뒤 지식이 v8로 바뀌었습니다. 다시 확인해 주세요.'),
  );
});
