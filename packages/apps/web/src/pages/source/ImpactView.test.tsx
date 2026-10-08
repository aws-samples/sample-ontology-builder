import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { overlapping, type ChangeSet } from '../../lib/knowledge';
import { ImpactView } from './ImpactView';
import { VersionChanges } from './VersionChanges';
import { waitUntil } from '../../test-wait';

afterEach(() => vi.unstubAllGlobals());

const client = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });

test('a confirmed question that would answer differently holds applying until it is meant', async () => {
  const sent: unknown[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      sent.push(JSON.parse(String(init?.body)));
      return Response.json({
        base_version: 7,
        reached: [
          { kind: 'metric', id: 'dw.sales.rows', label: '결제 건수', how: 'removed', through: '' },
        ],
        reached_total: 1,
        questions_read: 12,
        counts: { same: 11, changes: 0, breaks: 1, mends: 0 },
        differing: [
          {
            question_id: 'q1',
            question: '어제 결제 건수',
            confirmed: true,
            how: 'breaks',
            before_sql: 'SELECT 1',
            after_sql: '',
            error: '없는 지표',
            compared: null,
          },
        ],
        safe: false,
      });
    }),
  );
  const allowed = vi.fn();
  render(
    <QueryClientProvider client={client()}>
      <ImpactView projectId="p1" changes={[]} applies={['change-1']} onAllowed={allowed} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText('어제 결제 건수')).toBeInTheDocument();
  expect(screen.getByText('적용하면 (v8)')).toBeInTheDocument();
  expect(sent[0]).toEqual({ changes: [], applies: ['change-1'], run: false });
  expect(allowed).toHaveBeenLastCalledWith(false);
  await userEvent.click(screen.getByRole('checkbox'));
  expect(allowed).toHaveBeenLastCalledWith(true);
});

test('a version tells what it changed, and an editor goes back to it after confirming', async () => {
  const posted: string[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === 'POST') {
        posted.push(url);
        return Response.json({ version: 9 });
      }
      return Response.json({
        version: { version: 5, origin: 'change:c1' },
        previous: 4,
        sources: [
          { id: 'c1', title: "문서 'memo.md'에서 제안", origin: 'document:d1', author: 'bob' },
        ],
        reached: [{ kind: 'term', id: 'NPU', label: 'NPU', how: 'added', through: '' }],
      });
    }),
  );
  const restored = vi.fn();
  render(
    <QueryClientProvider client={client()}>
      <VersionChanges projectId="p1" version={5} current={8} canEdit onRestored={restored} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText(/문서 'memo.md'에서 제안/)).toBeInTheDocument();
  expect(screen.getByText(/NPU/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /v5로 되돌리기/ }));
  expect(posted).toEqual([]);
  await userEvent.click(screen.getByRole('button', { name: '되돌리기' }));
  await waitUntil(() => expect(restored).toHaveBeenCalledWith(9));
  expect(posted).toEqual(['/api/projects/p1/knowledge/versions/5/restore']);
});

test('a candidate version is not offered to go back to: an operator promotes it', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      Response.json({
        version: { version: 9, origin: 'analysis-1', status: 'candidate' },
        previous: 8,
        sources: [],
        reached: [{ kind: 'term', id: 'NPU', label: 'NPU', how: 'added', through: '' }],
      }),
    ),
  );
  render(
    <QueryClientProvider client={client()}>
      <VersionChanges projectId="p1" version={9} current={8} canEdit onRestored={vi.fn()} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText(/NPU/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /v9로 되돌리기/ })).toBeNull();
});

test('waiting change sets that say the same thing are found together', () => {
  const set = (id: string, term: string): ChangeSet => ({
    id,
    title: id,
    changes: [{ kind: 'term.remove', term }],
    status: 'pending',
    author: 'a',
    created_at: '',
    base_version: 1,
    applied_version: null,
    decided_by: null,
  });
  expect(
    overlapping([set('a', 'NPU'), set('b', 'ARPPU'), set('c', 'NPU')]).map((s) => s.id),
  ).toEqual(['a', 'c']);
});
