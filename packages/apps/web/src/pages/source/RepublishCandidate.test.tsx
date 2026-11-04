import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { afterEach, expect, test, vi } from 'vitest';
import { RepublishCandidate } from './RepublishCandidate';

afterEach(() => vi.unstubAllGlobals());

test('rebuilding asks once, preserves the current version and links the resulting candidate', async () => {
  const posts: string[] = [];
  let job: unknown = null;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === 'POST') {
        posts.push(url);
        job = { id: 'publication-1', status: 'succeeded', version: 4, error: '' };
      }
      return Response.json(job);
    }),
  );
  render(
    <MemoryRouter>
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <RepublishCandidate projectId="p" version={2} current={3} candidate />
      </QueryClientProvider>
    </MemoryRouter>,
  );
  const start = await screen.findByRole('button', { name: '현재 지식 위에서 후보 다시 준비' });
  await userEvent.click(start);
  expect(posts).toEqual([]);
  expect(screen.getByText(/완료된 후보는 별도로 검토하고 적용합니다/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '현재 지식 위에서 후보 다시 준비' }));
  expect(await screen.findByRole('link')).toHaveAttribute('href', '/?open=knowledge&version=4');
  expect(posts).toEqual(['/api/projects/p/knowledge/versions/2/republish']);
});
