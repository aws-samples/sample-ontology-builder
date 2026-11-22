import { renderHook, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { ConceptGraph } from './concept-graph';
import type { TableKnowledge } from './knowledge';

const tables = [{ id: 'db.orders' }, { id: 'db.users' }] as TableKnowledge[];
const graph = {
  concepts: [
    { concept: { name: 'user' }, tables: ['db.orders', 'db.users'], terms: [] },
    { concept: { name: 'order' }, tables: ['db.orders'], terms: [] },
  ],
  links: [{ from: 'order', to: 'user' }],
  home: new Map([
    ['db.orders', 'order'],
    ['db.users', 'user'],
  ]),
} as unknown as ConceptGraph;

/** A worker as the browser gives one, answered by the test. */
class FakeWorker {
  static made: FakeWorker[] = [];
  sent: unknown[] = [];
  ended = false;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: (() => void) | null = null;
  constructor() {
    FakeWorker.made.push(this);
  }
  postMessage(data: unknown) {
    this.sent.push(data);
  }
  terminate() {
    this.ended = true;
  }
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetModules();
  FakeWorker.made = [];
});

async function withWorker() {
  vi.stubGlobal('Worker', FakeWorker);
  vi.resetModules();
  return (await import('./use-graph-layout')).useGraphLayout;
}

test('the layout settles in a worker: nothing until it answers, then the nodes where it left them', async () => {
  const useGraphLayout = await withWorker();
  const { result } = renderHook(() => useGraphLayout(graph, tables));
  expect(result.current).toBeUndefined();
  const [worker] = FakeWorker.made;
  // Only plain data crosses: ids, kinds, sizes and where each starts.
  const { nodes, links } = worker.sent[0] as { nodes: { id: string }[]; links: object[] };
  expect(nodes.map((n) => n.id)).toEqual(['c:user', 'c:order', 't:db.orders', 't:db.users']);
  expect(links).toContainEqual({ source: 'c:order', target: 'c:user', kind: 'relation' });
  worker.onmessage!({ data: [0, 0, 100, 0, 50, 80, -50, 80] } as MessageEvent);
  await waitFor(() => expect(result.current).toBeDefined());
  expect(result.current!.nodes.map((n) => [n.id, n.x, n.y])).toEqual([
    ['c:user', 0, 0],
    ['c:order', 100, 0],
    ['t:db.orders', 50, 80],
    ['t:db.users', -50, 80],
  ]);
  expect(result.current!.edges.find((e) => e.kind === 'relation')!.source.x).toBe(100);
  expect(worker.ended).toBe(true);
});

test('a worker that fails is not waited on: the same layout runs here', async () => {
  const useGraphLayout = await withWorker();
  const { layoutGraph } = await import('./concept-graph');
  const { result } = renderHook(() => useGraphLayout(graph, tables));
  FakeWorker.made[0].onerror!();
  await waitFor(() => expect(result.current).toBeDefined());
  expect(result.current!.nodes).toEqual(layoutGraph(graph, tables).nodes);
});

test('while a new layout settles the one before is kept, and a worker left behind is ended', async () => {
  const useGraphLayout = await withWorker();
  const { result, rerender } = renderHook(({ t }) => useGraphLayout(graph, t), {
    initialProps: { t: tables },
  });
  FakeWorker.made[0].onmessage!({ data: [0, 0, 1, 1, 2, 2, 3, 3] } as MessageEvent);
  await waitFor(() => expect(result.current).toBeDefined());
  const before = result.current;
  rerender({ t: [...tables] });
  expect(result.current).toBe(before);
  expect(FakeWorker.made).toHaveLength(2);
  rerender({ t: [...tables] });
  expect(FakeWorker.made[1].ended).toBe(true);
});

test('a node opened with its neighbours keeps the drawn graph where it was', async () => {
  const useGraphLayout = await withWorker();
  const { result, rerender } = renderHook(({ g }) => useGraphLayout(g, tables), {
    initialProps: { g: graph },
  });
  FakeWorker.made[0].onmessage!({ data: [0, 0, 100, 0, 50, 80, -50, 80] } as MessageEvent);
  await waitFor(() => expect(result.current).toBeDefined());
  const frame = result.current!.bounds;
  const opened = {
    ...graph,
    concepts: [...graph.concepts, { concept: { name: 'invoice' }, tables: [], terms: [] }],
    links: [...graph.links, { from: 'invoice', to: 'order' }],
  } as unknown as ConceptGraph;
  rerender({ g: opened });
  const sent = FakeWorker.made[1].sent[0] as {
    nodes: { id: string; x: number; y: number; fixed?: boolean }[];
  };
  // What is on screen stays pinned where it is; only the new node is laid out,
  // starting beside the node it links to.
  const at = new Map(sent.nodes.map((n) => [n.id, n]));
  expect(at.get('c:user')).toMatchObject({ x: 0, y: 0, fixed: true });
  expect(at.get('c:order')).toMatchObject({ x: 100, y: 0, fixed: true });
  expect(at.get('c:invoice')!.fixed).toBeUndefined();
  expect(Math.hypot(at.get('c:invoice')!.x - 100, at.get('c:invoice')!.y)).toBeLessThan(60);
  const positions = sent.nodes.flatMap((n) => (n.id === 'c:invoice' ? [140, 30] : [n.x, n.y]));
  FakeWorker.made[1].onmessage!({ data: positions } as MessageEvent);
  await waitFor(() => expect(result.current!.nodes).toHaveLength(5));
  expect(result.current!.bounds).toEqual(frame);
  // Closed again and reopened, it returns to the place it had.
  rerender({ g: graph });
  FakeWorker.made[2].onmessage!({ data: [0, 0, 100, 0, 50, 80, -50, 80] } as MessageEvent);
  await waitFor(() => expect(result.current!.nodes).toHaveLength(4));
  rerender({ g: opened });
  const again = FakeWorker.made[3].sent[0] as {
    nodes: { id: string; x: number; y: number; fixed?: boolean }[];
  };
  expect(again.nodes.find((n) => n.id === 'c:invoice')).toMatchObject({
    x: 140,
    y: 30,
    fixed: true,
  });
});

test('a mostly new graph is laid out afresh, not pinned to the last one', async () => {
  const { grow } = await import('./use-graph-layout');
  const { prepareLayout } = await import('./concept-graph');
  const prepared = prepareLayout(graph, tables);
  const placed = {
    at: new Map([['c:user', { x: 5, y: 5 }]]),
    bounds: { x: 0, y: 0, width: 1, height: 1 },
  };
  const next = grow(prepared, placed);
  expect(next.prepared).toBe(prepared);
  expect(next.bounds).toBeUndefined();
});

test('the settle keeps fixed nodes exactly where they are and moves the rest', async () => {
  const { settle } = await import('./graph-settle');
  const positions = settle(
    [
      { id: 'a', kind: 'concept', r: 14, x: 300, y: -200, fixed: true },
      { id: 'b', kind: 'concept', r: 14, x: 310, y: -190 },
    ],
    [{ source: 'a', target: 'b', kind: 'relation' }],
  );
  expect(positions.slice(0, 2)).toEqual([300, -200]);
  expect(positions.slice(2)).not.toEqual([310, -190]);
});
