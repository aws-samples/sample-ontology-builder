import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { projectGraphApi } from '../../lib/project-graph';
import { DataDocuments } from './DataDocuments';

afterEach(() => vi.restoreAllMocks());

const show = (of: { table: string } | { metric: string }, open = vi.fn()) => {
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <DataDocuments projectId="p" of={of} onOpenDocument={open} />
    </QueryClientProvider>,
  );
  return open;
};

test('a metric shows the documents defining it, how each compared, and opens one', async () => {
  const read = vi.spyOn(projectGraphApi, 'dataConnections').mockResolvedValue({
    node: 'm',
    documents: [
      {
        document_id: 'policy',
        name: 'policy.pdf',
        node: 'doc:policy',
        reasons: [
          {
            kind: 'term',
            own: { id: 's', kind: 'statement', label: 'Active vendor' },
            evidence: null,
          },
        ],
        compared: [
          {
            word: 'Active vendor',
            meaning: 'A vendor with an approved order in 90 days',
            verdict: 'different',
            reason: '문서는 조건을 더합니다',
          },
        ],
      },
    ],
  });
  const open = show({ metric: 'shop.vendor.active' });
  expect(await screen.findByText('다르게 정의')).toBeVisible();
  expect(screen.getByText('문서는 조건을 더합니다')).toBeVisible();
  expect(read).toHaveBeenCalledWith('p', { metric: 'shop.vendor.active' }, expect.anything());
  await userEvent.click(screen.getByRole('button', { name: 'policy.pdf 열기' }));
  expect(open).toHaveBeenCalledWith('policy');
});

test('a table with no document says so', async () => {
  vi.spyOn(projectGraphApi, 'dataConnections').mockResolvedValue({ node: 't', documents: [] });
  show({ table: 'shop.vendor' });
  expect(await screen.findByText(/아직 이 테이블을 설명하거나/)).toBeVisible();
});
