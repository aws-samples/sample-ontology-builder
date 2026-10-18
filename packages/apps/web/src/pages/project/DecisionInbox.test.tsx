import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, test, vi } from 'vitest';
import { DecisionInbox } from './DecisionInbox';

const decision = (id: string) => ({
  id,
  title: `Decision ${id}`,
  reason: 'Different counting criteria',
  members: [],
  kind: 'proposals',
  impact: 'unknown',
  basis: 'a'.repeat(64),
  state: 'open',
  state_revision: 0,
  assignee: '',
});
afterEach(() => vi.unstubAllGlobals());

test('lists all decisions, selects a detail, and opens the selected review', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      Response.json({ items: [decision('one'), decision('two')], total: 2, next: null }),
    ),
  );
  const open = vi.fn(),
    close = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DecisionInbox projectId="p" onClose={close} onOpen={open} />
    </QueryClientProvider>,
  );
  const list = await screen.findByRole('navigation', { name: '결정 목록' });
  expect(within(list).getAllByRole('button')).toHaveLength(2);
  await userEvent.click(within(list).getByRole('button', { name: /^Decision two/ }));
  const detail = screen.getByRole('article', { name: '선택한 결정' });
  expect(within(detail).getByRole('heading')).toHaveTextContent('Decision two');
  await userEvent.click(within(detail).getByRole('button', { name: '변경 내용과 영향 검토' }));
  expect(close).toHaveBeenCalled();
  expect(open).toHaveBeenCalledWith('proposals', 'two');
});

test('paging does not remove an in-progress reason and a successful save survives refresh failure', async () => {
  let finish: ((response: Response) => void) | undefined;
  let saved = false;
  const bodies: unknown[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === 'PUT') {
        bodies.push(JSON.parse(String(init.body)));
        saved = true;
        return Response.json({});
      }
      if (saved) return Response.json({ detail: 'Refresh unavailable' }, { status: 503 });
      if (url.includes('offset=20'))
        return new Promise<Response>((resolve) => {
          finish = resolve;
        });
      return Response.json({ items: [decision('one')], total: 21, next: 20 });
    }),
  );
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <DecisionInbox projectId="p" onClose={() => {}} onOpen={() => {}} />
    </QueryClientProvider>,
  );
  await userEvent.click(await screen.findByRole('button', { name: '보류·담당자 관리' }));
  await userEvent.type(screen.getByLabelText('판단 이유'), 'Await the owner');
  await userEvent.type(screen.getByLabelText('담당자'), 'mina');
  await userEvent.click(screen.getByRole('button', { name: '다음 판단' }));
  await waitFor(() => expect(finish).toBeDefined());
  expect(screen.getByLabelText('판단 이유')).toHaveValue('Await the owner');
  await act(async () =>
    finish?.(Response.json({ items: [decision('two')], total: 21, next: null })),
  );
  expect(screen.getByLabelText('판단 이유')).toHaveValue('Await the owner');
  await userEvent.click(screen.getByRole('button', { name: '팀에 보류로 저장' }));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(bodies[0]).toMatchObject({
    id: 'one',
    reason: 'Await the owner',
    assignee: 'mina',
    state: 'deferred',
    revision: 0,
  });
  await waitFor(() => expect(screen.getByRole('article')).toHaveTextContent('팀에서 보류 중'));
  expect(screen.getByRole('article')).toHaveTextContent('Await the owner');
});
