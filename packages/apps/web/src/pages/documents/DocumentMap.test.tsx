import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { projectGraphApi, type DocumentMap as Read } from '../../lib/project-graph';
import { DocumentMap } from './DocumentMap';

const read: Read = {
  documents: [
    { document_id: 'a', node: 'doc:a', name: 'a.pdf', differs: true },
    { document_id: 'b', node: 'doc:b', name: 'b.pdf', differs: true },
    { document_id: 'c', node: 'doc:c', name: 'c.pdf', differs: false },
  ],
  data: [{ id: 'row', kind: 'entity', label: '계정 123', documents: ['a', 'c'] }],
  links: [
    { a: 'a', b: 'b', kinds: { term_different: 1 }, differs: true },
    { a: 'a', b: 'c', kinds: { shared_data: 1, namesake: 1 }, differs: false },
  ],
  truncated: false,
};

afterEach(() => vi.restoreAllMocks());

test('the map draws the documents and data; conflicts only keeps those worded otherwise', async () => {
  vi.spyOn(projectGraphApi, 'documentMap').mockResolvedValue(read);
  const open = vi.fn();
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <DocumentMap projectId="p" onOpenDocument={open} />
    </QueryClientProvider>,
  );
  const card = await screen.findByRole('button', { name: 'a.pdf' });
  expect(screen.getByRole('button', { name: 'c.pdf' })).toBeInTheDocument();
  expect(screen.getByText('계정 123')).toBeInTheDocument();
  expect(screen.getByText('a.pdf — b.pdf: 다르게 적힌 정의 1')).toBeInTheDocument();
  // Once to light what it connects to, again to open it.
  await userEvent.click(card);
  expect(open).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole('button', { name: 'a.pdf' }));
  expect(open).toHaveBeenCalledWith('a');
  await userEvent.click(screen.getByRole('checkbox', { name: '충돌만 보기' }));
  expect(screen.queryByRole('button', { name: 'c.pdf' })).toBeNull();
  expect(screen.queryByText('계정 123')).toBeNull();
  expect(screen.getByRole('button', { name: 'b.pdf' })).toBeInTheDocument();
});
