import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, expect, test, vi } from 'vitest';
import { keys } from '../../lib/query-keys';
import { PendingKnowledge } from './PendingKnowledge';

afterEach(() => vi.unstubAllGlobals());

test('only pending candidates are counted and their review is linked beside the question', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(keys.knowledge.versions('p'), {
    versions: [
      { version: 8, status: 'candidate' },
      { version: 9, status: 'published' },
      { version: 10, status: 'candidate' },
      { version: 11, status: 'discarded' },
    ],
  });
  const fetcher = vi.fn(async () => Response.json({ versions: [] }));
  vi.stubGlobal('fetch', fetcher);
  render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <PendingKnowledge projectId="p" enabled />
      </QueryClientProvider>
    </MemoryRouter>,
  );
  expect(screen.getByText(/지식 후보가 2개/)).toBeInTheDocument();
  expect(screen.getByRole('link').getAttribute('href')).toContain('version=10');
  await waitFor(() => expect(screen.queryByRole('link')).toBeNull());
  expect(
    fetcher.mock.calls.every((args: unknown[]) => !args[1] || !(args[1] as RequestInit).method),
  ).toBe(true);
});

test('an inaccessible project does not fetch or reveal cached candidates', () => {
  const client = new QueryClient();
  client.setQueryData(keys.knowledge.versions('p'), {
    versions: [{ version: 8, status: 'candidate' }],
  });
  const fetcher = vi.fn();
  vi.stubGlobal('fetch', fetcher);
  const { container } = render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <PendingKnowledge projectId="p" enabled={false} />
      </QueryClientProvider>
    </MemoryRouter>,
  );
  expect(container).toBeEmptyDOMElement();
  expect(fetcher).not.toHaveBeenCalled();
});
