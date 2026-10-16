import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { RejectionMemory } from './RejectionMemory';

afterEach(() => vi.unstubAllGlobals());

test('clearing remembered exclusion keeps a past decision and does not apply knowledge', async () => {
  const sent: { url: string; body: unknown }[] = [];
  let cleared = false;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === 'POST') {
        sent.push({ url, body: JSON.parse(String(init.body)) });
        cleared = true;
        return Response.json({ forgotten: true });
      }
      return Response.json({
        items: cleared
          ? []
          : [
              {
                title: 'Profile definition',
                scope: 'document:d',
                key: 'a'.repeat(64),
                change_id: 'change-1',
                reason: 'Incorrect interpretation',
                by: 'alice',
              },
            ],
        next: null,
      });
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RejectionMemory projectId="p" canEdit />
    </QueryClientProvider>,
  );
  await userEvent.click(screen.getByRole('button', { name: '숨긴 제안 관리' }));
  expect(await screen.findByText('Incorrect interpretation')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '다시 제안 허용' }));
  expect(sent).toEqual([
    {
      url: '/api/projects/p/knowledge/changes/remembered/reopen',
      body: { scope: 'document:d', key: 'a'.repeat(64), change_id: 'change-1' },
    },
  ]);
  expect(await screen.findByText('숨긴 제안이 없습니다')).toBeVisible();
});
