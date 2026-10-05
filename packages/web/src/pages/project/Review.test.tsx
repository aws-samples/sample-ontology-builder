import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { sideKnowledge } from '../../test-knowledge';
import { PendingReview } from './PendingReview';
import { ProposalReview } from './ProposalReview';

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
      if (side) return side;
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

test('the change sets waiting are reviewed together: each says what it changes, by family, and the chosen go in as one version', async () => {
  const sent: { url: string; body: unknown }[] = [];
  serve(sent);
  inClient(<PendingReview projectId="p1" snapshot={snapshot} canApply open onClose={() => {}} />);
  const dialog = await screen.findByRole('dialog', { name: '검토 대기 제안' });
  const sets = await within(dialog).findAllByRole('listitem', { name: undefined });
  expect(within(dialog).getByText('Leave test orders out')).toBeInTheDocument();
  // Each change says its family in words, not by its hue alone.
  expect(within(dialog).getByText(/용어:/)).toBeInTheDocument();
  // Both say the same thing about one column: each is marked as overlapping.
  expect(within(dialog).getAllByText('다른 제안과 겹침')).toHaveLength(2);
  expect(sets.length).toBeGreaterThan(2);

  const side = within(dialog).getByRole('complementary', { name: '지식에 닿는 곳' });
  expect(within(side).getByText(/v12 → v13/)).toBeInTheDocument();
  await userEvent.click(within(dialog).getByRole('checkbox', { name: /Leave test orders out/ }));
  const apply = await within(side).findByRole('button', { name: '선택한 1건 적용 (v13)' });
  await vi.waitUntil(() => !apply.hasAttribute('disabled'));
  await userEvent.click(apply);
  expect(sent.find((s) => s.url.endsWith('/changes/apply'))).toEqual({
    url: '/api/projects/p1/knowledge/changes/apply',
    body: { ids: ['cs2'] },
  });
});

test('what the analysis proposes fills its map as it is answered, and a row goes to its table’s card', async () => {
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
  const map = within(dialog).getByRole('complementary', { name: '제안이 놓인 곳' });
  expect(within(map).getByText('답한 것 0 / 2')).toBeInTheDocument();
  const units = () =>
    [...map.querySelectorAll('.proposal-map-units i')].map((i) => i.getAttribute('data-answer'));
  expect(units()).toEqual([null, null]);

  await userEvent.click(within(dialog).getAllByRole('button', { name: '적용' })[0]);
  await userEvent.click(within(dialog).getAllByRole('button', { name: '거절' })[1]);
  expect(within(map).getByText('답한 것 2 / 2')).toBeInTheDocument();
  expect(units()).toEqual(['accept', 'reject']);
  // The answers are a draft, applied from the bar beside the map.
  expect(within(map).getByRole('status')).toHaveTextContent('변경 2개');

  const row = within(map).getByRole('button', { name: 'Customers: 제안 1건, 카드로 가기' });
  await userEvent.click(row);
  expect(document.activeElement).toHaveAttribute('data-table', 'shop.customers');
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
  serve([]);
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
  await userEvent.click(within(dialog).getByRole('button', { name: /^검토하고 / }));
  expect(screen.getByText('이 프로젝트의 정의: 활동 플레이어 수 (Orders)')).toBeInTheDocument();
});
