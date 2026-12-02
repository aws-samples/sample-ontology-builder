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
  expect(screen.getByText('a.pdf ↔ b.pdf: 다르게 적힌 정의 1')).toBeInTheDocument();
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

test('no two cards or pills lie over each other, of two documents or of many', async () => {
  const { layout } = await import('./DocumentMap');
  const size = (id: string) => (id.startsWith('d:') ? [168, 38] : [120, 24]);
  const overlaps = (placed: { id: string; x: number; y: number }[]) =>
    placed.flatMap((a, i) =>
      placed.slice(i + 1).flatMap((b) => {
        const [aw, ah] = size(a.id);
        const [bw, bh] = size(b.id);
        const apart = Math.abs(a.x - b.x) >= (aw + bw) / 2 || Math.abs(a.y - b.y) >= (ah + bh) / 2;
        return apart ? [] : [`${a.id}~${b.id}`];
      }),
    );
  const two: Read = {
    documents: [
      { document_id: 'a', node: 'doc:a', name: 'DVD 대여점 운영 가이드.pdf', differs: true },
      { document_id: 'b', node: 'doc:b', name: '2026년 10월 월간 보고.pdf', differs: true },
    ],
    data: [],
    links: [{ a: 'a', b: 'b', kinds: { term_different: 1 }, differs: true }],
    truncated: false,
  };
  expect(overlaps([...layout(two, false).at.values()])).toEqual([]);
  const ids = Array.from({ length: 12 }, (_, i) => `d${i}`);
  const many: Read = {
    documents: ids.map((id) => ({ document_id: id, node: `doc:${id}`, name: id, differs: false })),
    data: Array.from({ length: 8 }, (_, i) => ({
      id: `t${i}`,
      kind: 'table',
      label: `table ${i}`,
      documents: ids.filter((_, j) => j % (i + 2) === 0),
    })),
    links: ids.flatMap((a, i) =>
      ids.slice(i + 1, i + 4).map((b) => ({ a, b, kinds: { shared_data: 1 }, differs: false })),
    ),
    truncated: false,
  };
  expect(overlaps([...layout(many, false).at.values()])).toEqual([]);
});
