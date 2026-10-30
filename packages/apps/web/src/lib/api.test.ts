import { afterEach, expect, test, vi } from 'vitest';
import { ApiError, request, requestPaged } from './api';
import { gzipSync } from 'node:zlib';
import { Blob as NodeBlob } from 'node:buffer';
import { DecompressionStream as NodeDecompressionStream } from 'node:stream/web';

afterEach(() => vi.unstubAllGlobals());

test('negotiated compression restores every field and remains compatible with plain pages', async () => {
  const value = { label: '고객', metrics: [{ values: [1, 2, 3], proof: '원문 그대로' }] };
  const bytes = gzipSync(JSON.stringify(value));
  vi.stubGlobal('Blob', NodeBlob);
  vi.stubGlobal('DecompressionStream', NodeDecompressionStream);
  const fetch = vi.fn(async () =>
    Response.json({
      revision: 'compressed',
      encoding: 'base64-gzip-json',
      decoded_bytes: Buffer.byteLength(JSON.stringify(value)),
      total_bytes: bytes.length,
      offset: 0,
      next_offset: null,
      chunk: bytes.toString('base64'),
    }),
  );
  vi.stubGlobal('fetch', fetch);
  await expect(requestPaged('/knowledge/pages', true)).resolves.toEqual(value);
  expect(fetch).toHaveBeenCalledWith(
    '/api/knowledge/pages',
    expect.objectContaining({
      headers: expect.objectContaining({ accept: 'application/vnd.knoria.knowledge.gzip+json' }),
    }),
  );
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ encoding: 'json', data: value })),
  );
  await expect(requestPaged('/knowledge/pages', true)).resolves.toEqual(value);
});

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

/** A server paging `value`'s JSON bytes by `size`, as knoria_api.knowledge /pages does. */
function pagingServer(value: unknown, size: number, revision = () => 'r1') {
  const bytes = new TextEncoder().encode(JSON.stringify(value));
  const asked: string[] = [];
  const fetch = vi.fn(async (url: string) => {
    asked.push(url);
    const query = new URL(url, 'http://x').searchParams;
    const offset = Number(query.get('offset') ?? 0);
    if (query.get('revision') && query.get('revision') !== revision()) {
      return Response.json({ detail: 'changed' }, { status: 409 });
    }
    const end = Math.min(offset + size, bytes.length);
    return Response.json({
      kind: 'knowledge',
      revision: revision(),
      total_bytes: bytes.length,
      offset,
      next_offset: end < bytes.length ? end : null,
      encoding: 'base64-json',
      chunk: btoa(String.fromCharCode(...bytes.slice(offset, end))),
    });
  });
  return { fetch, asked };
}

test('a value larger than one response is read in pages and joined, its words whole', async () => {
  // Pages cut through a character's bytes: joined, the words are whole again.
  const value = { snapshot: { tables: Array.from({ length: 40 }, (_, i) => `매출 표 ${i}`) } };
  const server = pagingServer(value, 50);
  vi.stubGlobal('fetch', server.fetch);

  await expect(requestPaged('/projects/p1/knowledge/pages?version=3')).resolves.toEqual(value);
  expect(server.asked.length).toBeGreaterThan(3);
  expect(server.asked.slice(1).every((u) => u.includes('?version=3&offset='))).toBe(true);
});

test('a value that changed between its pages is read again from its first page', async () => {
  let reads = 0;
  let later = false;
  // The value changes once its first page is read: the later pages of r1 are refused, and
  // the second read is of r2.
  const server = pagingServer({ n: 'x'.repeat(300) }, 100, () => (later ? 'r2' : 'r1'));
  const counted = vi.fn(async (url: string) => {
    if (url.includes('offset=')) later = true;
    else reads += 1;
    return server.fetch(url);
  });
  vi.stubGlobal('fetch', counted);

  await expect(requestPaged('/projects/p1/knowledge/pages')).resolves.toEqual({
    n: 'x'.repeat(300),
  });
  expect(reads).toBe(2);
});

test('a value small enough for one response comes inline, in one request', async () => {
  const fetch = vi.fn(async () =>
    Response.json({
      kind: 'knowledge',
      revision: 'r1',
      total_bytes: 9,
      offset: 0,
      next_offset: null,
      encoding: 'json',
      data: { a: 1 },
    }),
  );
  vi.stubGlobal('fetch', fetch);
  await expect(requestPaged('/x')).resolves.toEqual({ a: 1 });
  expect(fetch).toHaveBeenCalledTimes(1);
});

test('an already cancelled paged read starts no request', async () => {
  const controller = new AbortController();
  const fetch = vi.fn();
  vi.stubGlobal('fetch', fetch);
  controller.abort();
  await expect(requestPaged('/knowledge/pages', true, controller.signal)).rejects.toBe(
    controller.signal.reason,
  );
  expect(fetch).not.toHaveBeenCalled();
});

test('cancelling the first knowledge page aborts its fetch without retrying', async () => {
  const controller = new AbortController();
  const fetch = vi.fn(
    (_url: string, init?: RequestInit) =>
      new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () => reject(init.signal!.reason), { once: true });
      }),
  );
  vi.stubGlobal('fetch', fetch);
  const reason = new DOMException('Knowledge read superseded', 'AbortError');
  const reading = requestPaged('/knowledge/pages', true, controller.signal);
  const rejected = expect(reading).rejects.toBe(reason);
  controller.abort(reason);
  await rejected;
  expect(fetch).toHaveBeenCalledOnce();
  expect(fetch.mock.calls[0][1]?.signal).toBe(controller.signal);
});

test('cancelling a paged fanout aborts every pending page and keeps the abort reason', async () => {
  const controller = new AbortController();
  const signals: AbortSignal[] = [];
  let fanoutStarted!: () => void;
  const started = new Promise<void>((resolve) => {
    fanoutStarted = resolve;
  });
  const fetch = vi.fn((url: string, init?: RequestInit) => {
    if (!url.includes('offset='))
      return Promise.resolve(
        Response.json({
          revision: 'r1',
          total_bytes: 6,
          offset: 0,
          next_offset: 2,
          encoding: 'base64-json',
          chunk: btoa('{"'),
        }),
      );
    return new Promise<Response>((_resolve, reject) => {
      const signal = init!.signal!;
      signals.push(signal);
      signal.addEventListener('abort', () => reject(signal.reason), { once: true });
      if (signals.length === 2) fanoutStarted();
    });
  });
  vi.stubGlobal('fetch', fetch);
  const reason = new DOMException('Knowledge read superseded', 'AbortError');
  const reading = requestPaged('/knowledge/pages', false, controller.signal);
  const rejected = expect(reading).rejects.toBe(reason);
  await started;
  controller.abort(reason);
  await rejected;
  expect(fetch).toHaveBeenCalledTimes(3);
  expect(signals.every((signal) => signal === controller.signal && signal.aborted)).toBe(true);
});

test('cancellation wins over a concurrent revision conflict without starting another read', async () => {
  const controller = new AbortController();
  const fetch = vi.fn(async () => {
    controller.abort();
    return Response.json({ detail: 'changed' }, { status: 409 });
  });
  vi.stubGlobal('fetch', fetch);
  const reading = requestPaged('/knowledge/pages', true, controller.signal);
  await expect(reading).rejects.toBe(controller.signal.reason);
  expect(fetch).toHaveBeenCalledOnce();
});

test('cancelling decompression cancels the reader without reporting incomplete data', async () => {
  const controller = new AbortController();
  let finishRead!: (value: ReadableStreamReadResult<Uint8Array>) => void;
  let readStarted!: () => void;
  const started = new Promise<void>((resolve) => {
    readStarted = resolve;
  });
  const reader = {
    read: () =>
      new Promise<ReadableStreamReadResult<Uint8Array>>((resolve) => {
        finishRead = resolve;
        readStarted();
      }),
    cancel: vi.fn(async () => finishRead({ done: true, value: undefined })),
    releaseLock: vi.fn(),
  };
  vi.stubGlobal(
    'Blob',
    class {
      stream() {
        return { pipeThrough: () => ({ getReader: () => reader }) };
      }
    },
  );
  vi.stubGlobal('DecompressionStream', class {});
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      Response.json({
        revision: 'r1',
        total_bytes: 2,
        decoded_bytes: 9,
        offset: 0,
        next_offset: null,
        encoding: 'base64-gzip-json',
        chunk: btoa('xx'),
      }),
    ),
  );
  const reason = new DOMException('Knowledge read superseded', 'AbortError');
  const reading = requestPaged('/knowledge/pages', true, controller.signal);
  const rejected = expect(reading).rejects.toBe(reason);
  await started;
  controller.abort(reason);
  await rejected;
  expect(reader.cancel).toHaveBeenCalledWith(reason);
  expect(reader.releaseLock).toHaveBeenCalledOnce();
});
