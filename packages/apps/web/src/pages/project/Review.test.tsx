import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { sideKnowledge } from '../../test-knowledge';
import { PendingReview } from './PendingReview';
import { ProposalReview } from './ProposalReview';
import { OverlapReview } from './OverlapReview';

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

const column = (name: string, more: object = {}) => ({
  name,
  label: name,
  role: 'code',
  excludes_rows_when: null,
  excluded_rows: null,
  ...more,
});

const snapshot = {
  project_id: 'p1',
  version: 12,
  tables: [
    {
      id: 'shop.orders',
      name: 'orders',
      label: 'Orders',
      role: 'event',
      source_id: 's1',
      rows: 1000,
      columns: [column('channel', { proposed_exclusion: 'test', excluded_rows: 40 })],
    },
    {
      id: 'shop.customers',
      name: 'customers',
      label: 'Customers',
      role: 'dimension',
      source_id: 's1',
      rows: 100,
      columns: [
        column('region', { proposed_no_value_marker: 'NONE', proposed_no_value_share: 0.04 }),
      ],
    },
  ],
  joins: [],
  metrics: [],
  concepts: [],
  terms: [{ term: 'VIP', meaning: 'gold', refers: [{ table: 'shop.customers', column: 'tier' }] }],
  code_domains: [],
} as unknown as KnowledgeSnapshot;

const set = (id: string, title: string, origin: string, changes: object[]) => ({
  id,
  title,
  changes,
  status: 'pending',
  author: 'mina',
  created_at: '2026-09-28T10:00:00Z',
  base_version: 12,
  applied_version: null,
  decided_by: null,
  origin,
});

function serve(sent: { url: string; body: unknown }[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === 'POST')
        sent.push({ url, body: init.body && JSON.parse(String(init.body)) });
      const side = sideKnowledge(url);
      if (side) return Response.json({ ...(await side.json()), base_version: snapshot.version });
      if (url.includes('/knowledge/changes?status=pending')) {
        return Response.json({
          changes: [
            set('cs1', 'Leave test orders out', '', [
              { kind: 'exclusion.set', table: 'shop.orders', column: 'channel', value: 'test' },
            ]),
            set('cs2', 'VIP includes silver', 'conversation:c1', [
              { kind: 'term.update', term: 'VIP', meaning: 'silver and gold' },
              { kind: 'exclusion.set', table: 'shop.orders', column: 'channel', value: 'test' },
            ]),
          ],
        });
      }
      return Response.json({});
    }),
  );
}

const inClient = (ui: React.ReactNode) =>
  render(<QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>);

test('only explicitly selected changes apply, bound to the reviewed version and contents', async () => {
  const sent: { url: string; body: unknown }[] = [];
  serve(sent);
  inClient(<PendingReview projectId="p1" snapshot={snapshot} canApply open onClose={() => {}} />);
  const dialog = await screen.findByRole('dialog', { name: '검토 대기 제안' });
  const first = await within(dialog).findByRole('checkbox', { name: /Leave test orders out/ });
  expect(first).not.toBeChecked();
  const second = within(dialog).getByRole('checkbox', { name: /VIP includes silver/ });
  expect(second).not.toBeChecked();
  expect(within(dialog).getAllByText('다른 제안과 겹침')).toHaveLength(2);
  await userEvent.click(second);
  const side = await within(dialog).findByRole('region', { name: '지식에 닿는 곳' });
  expect(within(side).getByText(/v12 → v13/)).toBeInTheDocument();
  const apply = await within(side).findByRole('button', { name: '선택한 1건 적용 (v13)' });
  await vi.waitUntil(() => !apply.hasAttribute('disabled'));
  await userEvent.click(apply);
  expect(sent.find((s) => s.url.endsWith('/changes/apply'))).toEqual({
    url: '/api/projects/p1/knowledge/changes/apply',
    body: { ids: ['cs2'], base_version: snapshot.version, impact_token: 'impact-7-a' },
  });
});

test('a review shows one decision in full and keeps selected changes in a draft', async () => {
  serve([]);
  inClient(
    <ProposalReview
      projectId="p1"
      snapshot={snapshot}
      canApply
      open
      onClose={() => {}}
      onOpenKnowledge={() => {}}
    />,
  );
  const dialog = await screen.findByRole('dialog', { name: '분석이 제안한 변경' });
  const detail = within(dialog).getByRole('region', { name: '선택한 결정' });
  expect(detail.querySelectorAll('li.proposal')).toHaveLength(1);
  await userEvent.click(within(detail).getByRole('button', { name: '적용' }));
  await userEvent.click(within(dialog).getByRole('button', { name: 'region 검토' }));
  await userEvent.click(within(detail).getByRole('button', { name: '거절' }));
  expect(within(dialog).getByRole('status')).toHaveTextContent('2건 선택');
  expect(detail.querySelectorAll('li.proposal')).toHaveLength(1);
  await userEvent.click(within(dialog).getByRole('button', { name: /^검토하고 / }));
  expect(screen.getAllByRole('dialog')).toHaveLength(1);
});

test('a proposal opens local knowledge details without closing the review or losing its selection', async () => {
  serve([]);
  const onClose = vi.fn();
  const onOpenKnowledge = vi.fn();
  const detailed = {
    ...snapshot,
    tables: snapshot.tables.map((table) => ({
      ...table,
      key_columns: [],
      temporal_partition_keys: [],
      columns: table.columns.map((c) => ({
        ...c,
        type: c.type ?? 'string',
        description: c.description ?? '',
        synonyms: c.synonyms ?? [],
        values: c.values ?? [],
      })),
    })),
  } as KnowledgeSnapshot;
  inClient(
    <ProposalReview
      projectId="p1"
      snapshot={detailed}
      canApply
      open
      onClose={onClose}
      onOpenKnowledge={onOpenKnowledge}
    />,
  );
  const review = screen.getByRole('dialog', { name: '분석이 제안한 변경' });
  await userEvent.click(within(review).getByRole('button', { name: 'channel 검토' }));
  const detail = within(review).getByRole('region', { name: '선택한 결정' });
  await userEvent.click(within(detail).getByRole('checkbox', { name: '선택 후 다음 항목' }));
  await userEvent.click(within(detail).getByRole('button', { name: '적용' }));
  detail.scrollTop = 120;
  await userEvent.click(within(detail).getByRole('button', { name: /channel = test/ }));
  const popup = screen.getByRole('dialog', { name: '지식 상세' });
  expect(within(popup).getByRole('group', { name: /Orders/ })).toBeInTheDocument();
  expect(within(popup).getByRole('tab', { name: /컬럼/ })).toHaveAttribute('aria-selected', 'true');
  expect(onClose).not.toHaveBeenCalled();
  expect(onOpenKnowledge).not.toHaveBeenCalled();
  await userEvent.click(within(popup).getByRole('button', { name: '닫기' }));
  expect(screen.getByRole('dialog', { name: '분석이 제안한 변경' })).toBe(review);
  expect(detail.scrollTop).toBe(120);
  expect(within(review).getByRole('status')).toHaveTextContent('1건 선택');
});

test('two definitions of one figure, measured apart, are decided in one card: either side', async () => {
  const metric = (id: string, label: string, table: string) => ({
    id,
    name: id.split('.').pop(),
    label,
    description: '',
    synonyms: [],
    table,
    aggregation: 'count_distinct',
    target_column: 'player_id',
    filters: [],
    time_column: 'day',
    status: 'valid',
  });
  const day = (d: string, a: number, b: number) => ({ day: d, values: [a, b] });
  const paired = {
    ...snapshot,
    tables: [
      ...snapshot.tables,
      { id: 'shop.daily', name: 'daily', label: 'Daily', role: 'event', columns: [] },
    ],
    metrics: [
      metric('shop.daily.active', '활동 플레이어 수 (AU)', 'shop.daily'),
      metric('shop.orders.active', '활동 플레이어 수', 'shop.orders'),
    ],
    definition_pairs: [
      {
        metrics: ['shop.daily.active', 'shop.orders.active'],
        days: [day('2026-07-27', 1204, 1204), day('2026-07-28', 1251, 1388)],
        agree: false,
        smaller: 'shop.daily.active',
        decided: null,
      },
      // Equal on every day, or decided: nothing to ask.
      {
        metrics: ['shop.daily.active', 'shop.x.y'],
        days: [],
        agree: true,
        smaller: null,
        decided: null,
      },
    ],
  } as unknown as KnowledgeSnapshot;
  const sent: { url: string; body: unknown }[] = [];
  serve(sent);
  inClient(
    <ProposalReview
      projectId="p1"
      snapshot={paired}
      canApply
      open
      onClose={() => {}}
      onOpenKnowledge={() => {}}
    />,
  );
  const dialog = await screen.findByRole('dialog', { name: '분석이 제안한 변경' });
  await userEvent.click(within(dialog).getByRole('button', { name: '활동 플레이어 수 (AU) 검토' }));
  await userEvent.click(within(dialog).getByRole('checkbox', { name: '선택 후 다음 항목' }));
  // The kind line names no table: one side's table would mislead on a pair of two.
  const card = dialog.querySelector("li.proposal[data-kind='definition_pair']") as HTMLElement;
  expect(within(card).getByText('같은 수치의 두 정의')).toHaveClass('proposal-kind');
  expect(within(card).getByText(/최근 2일을 재 보니 1일 값이 달랐습니다/)).toBeInTheDocument();
  expect(within(card).getByText('1,388')).toHaveClass('apart');
  expect(
    within(card).getByText(
      /측정한 2일 중 1일 다름 · 활동 플레이어 수 \(AU\) 쪽이 다른 날마다 더 작은 수/,
    ),
  ).toBeInTheDocument();
  // Either side is the project's: each choice drafts definition.decide for it.
  const first = within(card).getByRole('button', {
    name: '활동 플레이어 수 (AU) (Daily)로 정하기',
  });
  const second = within(card).getByRole('button', { name: '활동 플레이어 수 (Orders)로 정하기' });
  await userEvent.click(second);
  expect(card).toHaveAttribute('data-answer', 'reject');
  expect(first).toBeEnabled();
  await userEvent.click(within(dialog).getByRole('button', { name: '이 제안의 영향 확인' }));
  await waitFor(() =>
    expect(sent.filter((s) => s.url.endsWith('/knowledge/impact')).at(-1)?.body).toMatchObject({
      changes: [
        {
          kind: 'definition.decide',
          metrics: ['shop.daily.active', 'shop.orders.active'],
          metric: 'shop.orders.active',
        },
      ],
    }),
  );
  await userEvent.click(within(dialog).getByRole('button', { name: /^검토하고 / }));
  expect(screen.getByText('이 프로젝트의 정의: 활동 플레이어 수 (Orders)')).toBeInTheDocument();
});

test('a proposal is read as what the knowledge says now beside what it would say', async () => {
  serve([]);
  inClient(<PendingReview projectId="p1" snapshot={snapshot} canApply open onClose={() => {}} />);
  await userEvent.click(await screen.findByRole('button', { name: /^VIP includes silver/ }));
  const vip = snapshot.terms!.find((term) => term.term === 'VIP')!;
  const sides = screen.getAllByRole('term').map((side) => side.textContent);
  expect(sides).toEqual(['지금', '바뀌면', '지금', '바뀌면']);
  const said = screen.getAllByRole('definition').map((side) => side.textContent);
  expect(said.slice(0, 2)).toEqual([vip.meaning, 'silver and gold']);
  expect(said[2]).toBe('모든 행을 셉니다.');
  expect(said[3]).toMatch(/'test'인 행을 모든 집계에서 뺍니다/);
  // Its title is read once, above: the button says only what it does.
  const include = screen.getByRole('button', { name: 'VIP includes silver 적용에 포함' });
  expect(include).toHaveTextContent(/^적용에 포함$/);
});

test('withdrawing an overlap shows every other change before withdrawing a whole set', async () => {
  const sent: { url: string; body: unknown }[] = [];
  serve(sent);
  inClient(<OverlapReview projectId="p1" snapshot={snapshot} open onClose={() => {}} />);
  await userEvent.click(await screen.findByRole('button', { name: /VIP includes silver/ }));
  expect(sent).toEqual([]);
  const confirmation = screen.getByRole('dialog', { name: '변경 묶음 전체 철회' });
  expect(within(confirmation).getAllByRole('listitem')).toHaveLength(2);
  expect(within(confirmation).getByText(/2개를 모두 철회/)).toBeInTheDocument();
  await userEvent.click(within(confirmation).getByRole('button', { name: '변경 묶음 전체 철회' }));
  await waitFor(() => expect(sent.some((s) => s.url.includes('/changes/cs2/'))).toBe(true));
});

test('select this list includes only the filtered pending proposals', async () => {
  const sent: { url: string; body: unknown }[] = [];
  serve(sent);
  inClient(<PendingReview projectId="p1" snapshot={snapshot} canApply open onClose={() => {}} />);
  await screen.findByText('VIP includes silver');
  await userEvent.type(screen.getByRole('searchbox', { name: '지표·용어·테이블 검색' }), 'VIP');
  await userEvent.click(screen.getByRole('button', { name: '현재 목록 모두 선택' }));
  expect(screen.getByRole('button', { name: '선택한 1건 적용 (v13)' })).toBeInTheDocument();
  expect(sent.filter((s) => s.url.endsWith('/knowledge/impact')).at(-1)?.body).toMatchObject({
    applies: ['cs2'],
  });
});

test('new arrivals are unselected and a changed selected proposal needs selection again', async () => {
  const { act } = await import('@testing-library/react');
  const { keys } = await import('../../lib/query-keys');
  serve([]);
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <PendingReview projectId="p1" snapshot={snapshot} canApply open onClose={() => {}} />
    </QueryClientProvider>,
  );
  const check = await screen.findByRole('checkbox', { name: /VIP includes silver/ });
  await userEvent.click(check);
  const key = keys.knowledge.changes('p1');
  const before = client.getQueryData<{ changes: ReturnType<typeof set>[] }>(key)!;
  const arriving = set('cs3', 'New arrival', '', [
    { kind: 'term.update', term: 'VIP', meaning: 'another' },
  ]);
  act(() => client.setQueryData(key, { changes: [...before.changes, arriving] }));
  expect(await screen.findByRole('checkbox', { name: /New arrival/ })).not.toBeChecked();
  expect(check).toBeChecked();
  act(() =>
    client.setQueryData(key, {
      changes: before.changes.map((c) =>
        c.id === 'cs2'
          ? { ...c, changes: [{ kind: 'term.update', term: 'VIP', meaning: 'new definition' }] }
          : c,
      ),
    }),
  );
  expect(await screen.findByText(/선택한 제안 1건의 내용이 바뀌어/)).toBeInTheDocument();
  expect(check).not.toBeChecked();
});

test('review groups count all matching items and choices advance without applying knowledge', async () => {
  serve([]);
  const many = {
    ...snapshot,
    tables: [
      {
        ...snapshot.tables[0],
        columns: Array.from({ length: 30 }, (_, i) =>
          column(`flag_${String(i).padStart(2, '0')}`, {
            proposed_exclusion: 'test',
            excluded_rows: 40,
          }),
        ),
      },
    ],
  } as unknown as KnowledgeSnapshot;
  inClient(
    <ProposalReview
      projectId="p1"
      snapshot={many}
      canApply
      open
      onClose={() => {}}
      onOpenKnowledge={() => {}}
    />,
  );
  const group = screen.getByRole('button', { name: '포함·제외 범위 30' });
  expect(group).toHaveAttribute('aria-expanded', 'true');
  expect(screen.queryByRole('button', { name: 'flag_29 검토' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '남은 5건 더 보기' }));
  expect(screen.getByRole('button', { name: 'flag_29 검토' })).toBeVisible();
  const detail = screen.getByRole('region', { name: '선택한 결정' });
  await userEvent.click(within(detail).getByRole('button', { name: '적용' }));
  expect(within(detail).getByRole('heading', { level: 3 })).toHaveTextContent('flag_01');
  expect(screen.getByRole('status')).toHaveTextContent('1건 선택 · 아직 반영하지 않음');
  await userEvent.click(screen.getByRole('button', { name: '포함·제외 범위 29' }));
  expect(screen.queryByRole('button', { name: 'flag_29 검토' })).not.toBeInTheDocument();
});

test('what needs a decision is what the server counts as one; an observed marker waits under 전체', async () => {
  serve([]);
  const shown = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (url, init) =>
    String(url).endsWith('/knowledge/decisions/states')
      ? // snapshot_decisions: the exclusion asks; region's NONE marker, used by nothing, does not.
        Response.json({
          states: { 'exclusion:shop.orders.channel': { state: 'open', revision: 0 } },
        })
      : shown(url, init),
  );
  inClient(
    <ProposalReview
      projectId="p1"
      snapshot={snapshot}
      canApply
      open
      onClose={() => {}}
      onOpenKnowledge={() => {}}
    />,
  );
  const dialog = await screen.findByRole('dialog', { name: '분석이 제안한 변경' });
  expect(await within(dialog).findByRole('button', { name: /판단 필요\s*1/ })).toBeVisible();
  expect(within(dialog).queryByRole('button', { name: 'region 검토' })).not.toBeInTheDocument();
  await userEvent.click(within(dialog).getByRole('button', { name: /전체\s*2/ }));
  const region = within(dialog).getByRole('button', { name: 'region 검토' });
  expect(region).toHaveTextContent('관측');
});

test('a concept defined in words is drawn as its definition where it waits for review', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      const side = sideKnowledge(url);
      if (side) return Response.json({ ...(await side.json()), base_version: snapshot.version });
      if (url.includes('/knowledge/changes?status=pending'))
        return Response.json({
          changes: [
            set('cs9', '골드 고객', 'conversation:c9', [
              {
                kind: 'term.add',
                term: {
                  term: '골드 고객',
                  meaning: '골드 고객은 region이 NONE이 아닌 고객',
                  refers: [],
                  synonyms: [],
                  source: '',
                  added_by: 'mina',
                  added_at: '2026-11-24T00:00:00Z',
                  structure: {
                    table: 'shop.customers',
                    conditions: [
                      { table: 'shop.customers', column: 'region', op: '!=', value: 'NONE' },
                    ],
                    related_rows: [],
                    unmapped: [],
                  },
                },
              },
            ]),
          ],
        });
      return Response.json({});
    }),
  );
  inClient(<PendingReview projectId="p1" snapshot={snapshot} canApply open onClose={() => {}} />);
  const dialog = await screen.findByRole('dialog', { name: '검토 대기 제안' });
  const tree = await within(dialog).findByLabelText('골드 고객의 정의');
  expect(tree).toHaveTextContent('Customers의 한 종류');
  expect(tree).toHaveTextContent('region ≠ NONE');
});
