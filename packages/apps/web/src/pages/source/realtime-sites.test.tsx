import { QueryClient } from '@tanstack/react-query';
import { act, cleanup, render, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { useProjectActivity } from '../../lib/activity';
import { analysesApi, type AnalysisRun } from '../../lib/analyses';
import { documentsApi, type DocumentRecord } from '../../lib/documents';
import { setRealtimeEnabled } from '../../lib/realtime';
import { contextApi, useContextDraft, type ContextReview } from '../../lib/source-context';
import { fileApi, sourcesApi, type FilePreview, type SourceView } from '../../lib/sources';
import { useChangeObserver } from '../../lib/useRealtime';
import { liveRealtime, realtimeWrapper, TICKET } from '../../test-realtime';
import { useAnalysisProgress, useLatestAnalysis } from './AnalysisProgress';
import { ContextPreparation } from './ContextPreparation';
import { SourceContextPanel } from './SourceContextPanel';
import { useSourceRecord } from './SourceDetail';

// The seven polling sites left after the popup work (docs/engineering/realtime.md), and the popup's
// per-document view: live, each reads on its own changes and not on a clock; off or
// disconnected, each reads as often as it did before.

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(Math, 'random').mockReturnValue(0.5);
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      String(url).endsWith('/realtime/ticket')
        ? Response.json(TICKET)
        : Response.json({ detail: 'not in this test' }, { status: 404 }),
    ),
  );
});
afterEach(() => {
  cleanup();
  setRealtimeEnabled(false);
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const flush = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));
const client = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });

const run = (over: Partial<AnalysisRun> = {}) =>
  ({
    id: 'r1',
    source_id: 's1',
    status: 'succeeded',
    stage: 'done',
    table_count: 1,
    profiled_done: 1,
    interpreted_done: 1,
    knowledge_version: 1,
    ...over,
  }) as AnalysisRun;

/** Connects the app's socket; its subscription is acknowledged and the snapshot read. */
async function connect(live: ReturnType<typeof liveRealtime>) {
  await flush();
  live.open();
  await flush(200);
}

test('project activity: each source is read on its own runs, and idle sources are not polled', async () => {
  const live = liveRealtime();
  const list = vi
    .spyOn(analysesApi, 'latest')
    .mockImplementation(async (_p, source) => ({ analyses: [run({ source_id: source })] }));
  renderHook(() => useProjectActivity('p', ['s1', 's2']), { wrapper: realtimeWrapper(client()) });
  await connect(live);
  const reads = (source: string) => list.mock.calls.filter(([, s]) => s === source).length;
  const [s1, s2] = [reads('s1'), reads('s2')];
  await flush(60_000);
  expect([reads('s1'), reads('s2')]).toEqual([s1, s2]);
  live.changed('p', 'analysis', 'r9', 's2');
  await flush(200);
  expect([reads('s1'), reads('s2')]).toEqual([s1, s2 + 1]);
});

test('project activity off: idle every 20 s, a running source every 3 s', async () => {
  const list = vi.spyOn(analysesApi, 'latest').mockImplementation(async (_p, source) => ({
    analyses: [run({ source_id: source, status: source === 's1' ? 'running' : 'succeeded' })],
  }));
  renderHook(() => useProjectActivity('p', ['s1', 's2']), { wrapper: realtimeWrapper(client()) });
  await flush();
  const reads = (source: string) => list.mock.calls.filter(([, s]) => s === source).length;
  const [s1, s2] = [reads('s1'), reads('s2')];
  await flush(20_000);
  expect(reads('s1') - s1).toBeGreaterThanOrEqual(6);
  expect(reads('s2') - s2).toBe(1);
});

test("a source's latest analysis is read on that source's runs only", async () => {
  const live = liveRealtime();
  const list = vi.spyOn(analysesApi, 'latest').mockResolvedValue({ analyses: [run()] });
  renderHook(() => useLatestAnalysis('p', 's1'), { wrapper: realtimeWrapper(client()) });
  await connect(live);
  const before = list.mock.calls.length;
  live.changed('p', 'analysis', 'r2', 's2');
  await flush(30_000);
  expect(list.mock.calls.length).toBe(before);
  live.changed('p', 'analysis', 'r2', 's1');
  await flush(200);
  expect(list.mock.calls.length).toBe(before + 1);
});

test("a running analysis's phases are read on each recorded step, not every 3 s", async () => {
  const live = liveRealtime();
  const progress = vi.spyOn(analysesApi, 'progress').mockResolvedValue({} as never);
  const running = run({ status: 'running', stage: 'link' });
  renderHook(() => useAnalysisProgress('p', 's1', running), { wrapper: realtimeWrapper(client()) });
  await connect(live);
  const before = progress.mock.calls.length;
  await flush(30_000);
  expect(progress.mock.calls.length).toBe(before);
  live.changed('p', 'analysis_progress', 'r0');
  await flush(200);
  expect(progress.mock.calls.length).toBe(before);
  live.changed('p', 'analysis_progress', 'r1');
  await flush(200);
  expect(progress.mock.calls.length).toBe(before + 1);
  // Still live and silent: the long recovery read, for the run's deadline.
  await flush(60_000);
  expect(progress.mock.calls.length).toBe(before + 2);
});

const importing = { id: 's1', status: 'importing' } as SourceView;

test("an import is read on its source's record, and off it is read every 4 s", async () => {
  const live = liveRealtime();
  const get = vi.spyOn(sourcesApi, 'get').mockResolvedValue(importing);
  renderHook(() => useSourceRecord('p', 's1'), { wrapper: realtimeWrapper(client()) });
  await connect(live);
  const before = get.mock.calls.length;
  await flush(30_000);
  expect(get.mock.calls.length).toBe(before);
  live.changed('p', 'source', 's1');
  await flush(200);
  expect(get.mock.calls.length).toBe(before + 1);
});

test('an import with realtime off is read every 4 s', async () => {
  const get = vi.spyOn(sourcesApi, 'get').mockResolvedValue(importing);
  renderHook(() => useSourceRecord('p', 's1'), { wrapper: realtimeWrapper(client()) });
  await flush();
  await flush(12_000);
  expect(get.mock.calls.length).toBe(4);
});

function uploading(observeLive: boolean) {
  const live = observeLive ? liveRealtime() : undefined;
  const { result } = renderHook(() => useChangeObserver(), { wrapper: realtimeWrapper(client()) });
  let status: FilePreview['status'] = 'preparing';
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const path = String(url);
    if (path.endsWith('/realtime/ticket')) return Response.json(TICKET);
    if (path.endsWith('/file-uploads') && init?.method === 'POST')
      return Response.json({ uploads: [{ upload_id: 'u1', url: 'https://bucket/put' }] });
    if (path.endsWith('/preview')) return Response.json({ upload_id: 'u1', status, tables: [] });
    return new Response(null, { status: 200 });
  });
  vi.stubGlobal('fetch', fetch);
  vi.stubGlobal(
    'XMLHttpRequest',
    class {
      upload = { onprogress: null };
      status = 200;
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      onabort: (() => void) | null = null;
      open() {}
      setRequestHeader() {}
      abort() {}
      send() {
        setTimeout(() => this.onload?.(), 0);
      }
    },
  );
  const reads = () => fetch.mock.calls.filter(([url]) => String(url).endsWith('/preview')).length;
  const done = fileApi.upload(
    'p',
    new File(['[]'], 'a.json'),
    () => {},
    () => {},
    new AbortController().signal,
    undefined,
    result.current,
  );
  return { live, reads, done, ready: () => (status = 'ready') };
}

test('a JSON file being prepared is read when its upload changes, not every second', async () => {
  const { live, reads, done, ready } = uploading(true);
  await connect(live!);
  // The read after the subscription is acknowledged (its snapshot), then none.
  await flush(1000);
  const before = reads();
  await flush(30_000);
  expect(reads()).toBe(before);
  ready();
  live!.changed('p', 'upload', 'u1');
  await flush(200);
  await expect(done).resolves.toMatchObject({ status: 'ready' });
  expect(reads()).toBe(before + 1);
});

test('a JSON file being prepared with realtime off is read every second', async () => {
  const { reads, done, ready } = uploading(false);
  await flush(50);
  const before = reads();
  await flush(3000);
  expect(reads()).toBe(before + 3);
  ready();
  await flush(1000);
  await expect(done).resolves.toMatchObject({ status: 'ready' });
});

const view = (phase: ContextReview['draft']['phase'], analysis_id = '') =>
  ({
    draft: {
      id: 'd1',
      source_id: 's1',
      phase,
      analysis_id,
      materials: [{ document_id: 'doc1', purpose: 'schema' }],
      material_refs: [],
      confirmed_revision: '',
    },
    analysis: analysis_id ? { id: analysis_id, status: 'running' } : null,
  }) as unknown as ContextReview;

test("a draft is read on its own record and on its analysis' run", async () => {
  const live = liveRealtime();
  const get = vi.spyOn(contextApi, 'get').mockResolvedValue(view('analyzing', 'r1'));
  renderHook(() => useContextDraft('p', 'd1', 2000), { wrapper: realtimeWrapper(client()) });
  await connect(live);
  await flush(200);
  const before = get.mock.calls.length;
  await flush(30_000);
  expect(get.mock.calls.length).toBe(before);
  live.changed('p', 'source_context', 'd2');
  live.changed('p', 'analysis', 'r9', 's1');
  await flush(200);
  expect(get.mock.calls.length).toBe(before);
  live.changed('p', 'analysis', 'r1', 's1');
  await flush(200);
  expect(get.mock.calls.length).toBe(before + 1);
  live.changed('p', 'source_context', 'd1', 's1');
  await flush(200);
  expect(get.mock.calls.length).toBe(before + 2);
});

test('a preparing draft with realtime off is read at its own interval', async () => {
  const get = vi.spyOn(contextApi, 'get').mockResolvedValue(view('preparing'));
  renderHook(() => useContextDraft('p', 'd1', 2500), { wrapper: realtimeWrapper(client()) });
  await flush();
  await flush(5000);
  expect(get.mock.calls.length).toBe(3);
});

test("a source's description summary is read on its drafts, its runs and the knowledge", async () => {
  const live = liveRealtime();
  vi.spyOn(contextApi, 'capabilities').mockResolvedValue({ enabled: true, can_review: true });
  const status = vi.spyOn(contextApi, 'status').mockResolvedValue({
    enabled: true,
    active_revision: '',
    configured_revision: '',
    drafts: [{ ...view('preparing').draft }],
  } as never);
  render(<SourceContextPanel projectId="p" sourceId="s1" canEdit />, {
    wrapper: realtimeWrapper(client()),
  });
  await connect(live);
  await flush(200);
  const before = status.mock.calls.length;
  await flush(30_000);
  expect(status.mock.calls.length).toBe(before);
  live.changed('p', 'source_context', 'd7', 's2');
  await flush(200);
  expect(status.mock.calls.length).toBe(before);
  live.changed('p', 'source_context', 'd1', 's1');
  await flush(200);
  expect(status.mock.calls.length).toBe(before + 1);
  live.changed('p', 'knowledge', '3');
  await flush(200);
  expect(status.mock.calls.length).toBe(before + 2);
});

test('each attached document is read on its own record while the draft prepares', async () => {
  const live = liveRealtime();
  const get = vi
    .spyOn(documentsApi, 'get')
    .mockResolvedValue({ id: 'doc1', status: 'processing', name: 'a.pdf' } as DocumentRecord);
  render(<ContextPreparation projectId="p" view={view('waiting_documents')} />, {
    wrapper: realtimeWrapper(client()),
  });
  await connect(live);
  await flush(200);
  const before = get.mock.calls.length;
  await flush(30_000);
  expect(get.mock.calls.length).toBe(before);
  live.changed('p', 'document', 'doc2');
  await flush(200);
  expect(get.mock.calls.length).toBe(before);
  live.changed('p', 'document', 'doc1');
  await flush(200);
  expect(get.mock.calls.length).toBe(before + 1);
});
