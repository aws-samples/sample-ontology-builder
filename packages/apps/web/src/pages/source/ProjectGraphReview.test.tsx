import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import { KnowledgeView } from './KnowledgeView';
import { ProjectSourceDetail } from './ProjectSourceDetail';
import { sideKnowledge } from '../../test-knowledge';
import { initialKnowledge } from '../../lib/knowledge';
import { keys } from '../../lib/query-keys';
import {
  projectGraphApi,
  type ProjectGraphNode,
  type ProjectGraphRead,
} from '../../lib/project-graph';

const subscriptions = vi.hoisted(() => [] as { kind: string; key: readonly unknown[] }[]);
vi.mock('../../lib/useRealtime', async (original) => ({
  ...(await original<typeof import('../../lib/useRealtime')>()),
  useRealtimeQuery: (_project: string, kind: string, key: readonly unknown[]) => {
    subscriptions.push({ kind, key });
    return 'live';
  },
}));
const source: ProjectGraphNode = {
  id: 'source:topic',
  origin_id: 'topic',
  kind: 'concept',
  label: 'Customer guide',
  description: 'Source topic',
  source_type: 'document',
  applied: false,
  properties: {},
  provenance: [
    {
      kind: 'source',
      document_id: 'guide',
      analysis_version: 1,
      knowledge_version: null,
      segment: 0,
      source_unit: 'guide',
      quote: 'Original source quote',
    },
  ],
};
const clients: QueryClient[] = [];
const client = () => {
  const value = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(value);
  return value;
};
const read = (nodes: ProjectGraphNode[], version: number | null = null): ProjectGraphRead => ({
  basis: { manifest: 'fixed', knowledge_version: version, graph_revision: 'fixed' },
  nodes,
  context: [],
  links: [],
  counts: { concept: nodes.length },
  total: nodes.length,
  next: null,
});
function setup(graph: (params: URLSearchParams) => ProjectGraphRead) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string) => {
      const url = String(input);
      if (url.includes('/knowledge/project-graph'))
        return Response.json(graph(new URL(url, 'http://localhost').searchParams));
      const side = sideKnowledge(url);
      if (side) return side;
      if (url.includes('/knowledge/pages')) return Response.json({}, { status: 404 });
      return Response.json({
        changes: [],
        documents: [],
        versions: [],
        items: [],
        rules: [],
        cases: [],
      });
    }),
  );
  const value = client();
  render(
    <QueryClientProvider client={value}>
      <KnowledgeView projectId="p1" mode="graph" />
    </QueryClientProvider>,
  );
  return value;
}
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((value) => value.clear());
  subscriptions.splice(0);
  vi.unstubAllGlobals();
});

test('a project with no knowledge and an empty unfiltered graph opens on the start screen', async () => {
  setup(() => read([]));
  await screen.findByRole('button', { name: '검토할 지식 보기' });
  expect(screen.queryByRole('combobox', { name: '출처' })).toBeNull();
});

test('empty source filter preserves controls and can return to the document map', async () => {
  setup((params) => read(params.get('origin') === 'database' ? [] : [source]));
  await screen.findByRole('button', { name: /Customer guide/ });
  await userEvent.selectOptions(screen.getByRole('combobox', { name: '출처' }), 'database');
  await waitFor(() => expect(screen.queryByRole('button', { name: /Customer guide/ })).toBeNull());
  expect(screen.getByRole('combobox', { name: '출처' })).toBeVisible();
  expect(screen.queryByRole('button', { name: '검토할 지식 보기' })).toBeNull();
  await userEvent.selectOptions(screen.getByRole('combobox', { name: '출처' }), '');
  await screen.findByRole('button', { name: /Customer guide/ });
});

test('project access reset clears overview and evidence and cancels an in-flight graph read', async () => {
  const value = client();
  const overview = [...keys.projectGraph('p1'), 'overview'];
  const evidence = [...keys.projectGraph('p1'), 'fixed', 'evidence', source.id];
  value.setQueryData(overview, read([source]));
  value.setQueryData(evidence, read([source]));
  let pendingSignal: AbortSignal | undefined;
  vi.stubGlobal(
    'fetch',
    vi.fn(
      (_url: string, init: RequestInit) =>
        new Promise((_resolve, reject) => {
          pendingSignal = init.signal as AbortSignal;
          pendingSignal.addEventListener('abort', () =>
            reject(new DOMException('Aborted', 'AbortError')),
          );
        }),
    ),
  );
  const pending = value
    .fetchQuery({
      queryKey: [...keys.projectGraph('p1'), 'pending'],
      queryFn: ({ signal }) => projectGraphApi.read('p1', {}, signal),
    })
    .catch(() => undefined);
  await value.resetQueries({ queryKey: keys.project('p1') });
  await pending;
  expect(pendingSignal?.aborted).toBe(true);
  expect(value.getQueryData(overview)).toBeUndefined();
  expect(value.getQueryData(evidence)).toBeUndefined();
});

test('a document publication event refreshes the unified graph without a DB version change', async () => {
  let published = false;
  const later = { ...source, id: 'source:later', label: 'New published topic' };
  const value = setup(() => read(published ? [source, later] : [source]));
  await screen.findByRole('button', { name: /Customer guide/ });
  published = true;
  const watched = subscriptions.find(
    (s) => s.kind === 'document' && s.key.includes('project-graph'),
  );
  expect(watched).toBeDefined();
  await act(() => value.invalidateQueries({ queryKey: watched!.key }));
  await screen.findByRole('button', { name: /New published topic/ });
});

test('selected evidence is independent of a hundred neighbors and the remaining neighbors load', async () => {
  const neighbors = Array.from({ length: 101 }, (_, i) => ({
    ...source,
    id: `source:a${i}`,
    kind: 'entity',
    label: `Neighbor ${i}`,
  }));
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      const offset = Number(new URL(url, 'http://localhost').searchParams.get('offset'));
      return Response.json({
        ...read(neighbors.slice(offset, offset + 100)),
        focus: source,
        total: 101,
        next: offset === 0 ? 100 : null,
      });
    }),
  );
  render(
    <QueryClientProvider client={client()}>
      <ProjectSourceDetail
        projectId="p1"
        manifest="fixed"
        node={{ ...source, provenance: [] }}
        snapshot={initialKnowledge('p1')}
        onFocus={() => {}}
      />
    </QueryClientProvider>,
  );
  await screen.findByText('Original source quote');
  await screen.findByRole('button', { name: 'Neighbor 99' });
  await userEvent.click(screen.getByRole('button', { name: '더 보기' }));
  await screen.findByRole('button', { name: 'Neighbor 100' });
  expect(screen.getByText('Original source quote')).toBeVisible();
});

test.each(['focus', 'context'] as const)(
  'a list item opens its inspector when the selected entity is returned only in %s',
  async (location) => {
    const selected = { ...source, id: 'source:zentity', kind: 'entity', label: 'Selected entity' };
    const neighbors = Array.from({ length: 120 }, (_, i) => ({
      ...source,
      id: `source:a${i}`,
      kind: 'attribute',
      label: `Attribute ${i}`,
    }));
    setup((params) => {
      if (params.has('node')) {
        const offset = Number(params.get('offset') || 0);
        const limit = Number(params.get('limit') || 60);
        return {
          ...read(neighbors.slice(offset, offset + limit)),
          ...(location === 'focus' ? { focus: selected } : { context: [selected] }),
          total: 120,
          next: offset + limit < 120 ? offset + limit : null,
        };
      }
      return read(params.get('kind') === 'all' ? [selected] : [source]);
    });
    await screen.findByRole('button', { name: /Customer guide/ });
    await userEvent.click(screen.getByRole('button', { name: '전체 지식 목록' }));
    const { within } = await import('@testing-library/react');
    const inspector = within(screen.getByRole('complementary', { name: '선택한 항목' }));
    await userEvent.click(await inspector.findByRole('button', { name: /Selected entity/ }));
    await inspector.findByRole('heading', { name: 'Selected entity' });
    await inspector.findByText('Original source quote');
    await userEvent.click(inspector.getByRole('button', { name: '더 보기' }));
    await inspector.findByRole('button', { name: 'Attribute 119' });
  },
);

test('the same name in another document is shown as maybe the same, and an editor decides', async () => {
  const { DraftProvider } = await import('./DraftContext');
  const team = { ...source, id: 'source:p1:memo:entity:t', kind: 'entity', label: '라이브운영팀' };
  const other = {
    ...team,
    id: 'source:p1:plan:entity:t',
    provenance: [{ ...source.provenance[0], document_id: 'plan', source_unit: 'plan' }],
  };
  let judgment: 'candidate' | 'confirmed' = 'candidate';
  const posted: unknown[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/identities')) {
        posted.push(JSON.parse(String(init?.body)));
        judgment = 'confirmed';
        return Response.json({ decision: { judgment } });
      }
      return Response.json({
        ...read([team, other]),
        focus: team,
        links: [
          {
            id: 'l1',
            subject: team.id,
            object: other.id,
            kind: 'entity_identity',
            label: '',
            judgment,
            basis: judgment === 'candidate' ? 'same-concept-and-name' : 'person-decision',
          },
        ],
      });
    }),
  );
  const opened: string[] = [];
  render(
    <QueryClientProvider client={client()}>
      <DraftProvider projectId="p1" canApply>
        <ProjectSourceDetail
          projectId="p1"
          manifest="fixed"
          node={team}
          snapshot={initialKnowledge('p1')}
          onFocus={() => {}}
          onOpenDocument={(id) => opened.push(id)}
        />
      </DraftProvider>
    </QueryClientProvider>,
  );
  const section = await screen.findByRole('region', { name: '다른 문서의 같은 이름' });
  expect(section).toHaveTextContent('같은 것일 수 있음');
  await userEvent.click(screen.getAllByRole('button', { name: '자료 열기' })[0]);
  expect(opened).toEqual(['plan']);
  await userEvent.click(screen.getByRole('button', { name: '같은 것으로' }));
  expect(posted).toEqual([{ subject: team.id, object: other.id, judgment: 'confirmed' }]);
  await waitFor(() => expect(section).toHaveTextContent('같은 것'));
  expect(await screen.findByRole('button', { name: '판정 취소' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '같은 것으로' })).toBeNull();
});
