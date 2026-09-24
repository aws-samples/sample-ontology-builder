import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import type { KnowledgeSnapshot, TableKnowledge } from '../../lib/knowledge';
import { DraftBar, DraftProvider, TableEdit } from './KnowledgeEditor';

const table = {
  id: 'dw.sales',
  name: 'sales',
  label: '매출',
  description: '',
  columns: [],
} as unknown as TableKnowledge;
const snapshot = { version: 7, tables: [table], metrics: [] } as unknown as KnowledgeSnapshot;

afterEach(() => vi.unstubAllGlobals());

function renderEditor(canApply: boolean) {
  const sent: unknown[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      sent.push(JSON.parse(String(init?.body)));
      return Response.json(
        { id: 'change-1', status: canApply ? 'applied' : 'pending' },
        { status: 201 },
      );
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider canApply={canApply}>
        <TableEdit table={table} />
        <DraftBar projectId="p1" snapshot={snapshot} />
      </DraftProvider>
    </QueryClientProvider>,
  );
  return sent;
}

test('an edit waits in the draft until it is reviewed and applied', async () => {
  const sent = renderEditor(true);
  await userEvent.click(screen.getByRole('button', { name: '매출 편집' }));
  const name = screen.getByLabelText('이름');
  await userEvent.clear(name);
  await userEvent.type(name, '공통 매출');
  await userEvent.click(screen.getByRole('button', { name: '변경에 담기' }));

  expect(screen.getByText('변경 1개')).toBeInTheDocument();
  expect(sent).toEqual([]);
  await userEvent.click(screen.getByRole('button', { name: '검토하고 반영' }));
  expect(screen.getByText('매출: 이름 → 공통 매출')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '반영하기 (v8)' }));
  await vi.waitFor(() =>
    expect(sent).toEqual([
      {
        title: '',
        changes: [{ kind: 'table.update', table: 'dw.sales', label: '공통 매출' }],
        apply: true,
      },
    ]),
  );
});

test('without edit rights the draft is sent as a proposal', async () => {
  const sent = renderEditor(false);
  await userEvent.click(screen.getByRole('button', { name: '매출 편집' }));
  await userEvent.type(screen.getByLabelText('설명'), '결제 한 줄');
  await userEvent.click(screen.getByRole('button', { name: '변경에 담기' }));
  await userEvent.click(screen.getByRole('button', { name: '검토하고 제안' }));
  await userEvent.click(screen.getByRole('button', { name: '제안 보내기' }));
  await vi.waitFor(() => expect(sent).toHaveLength(1));
  expect((sent[0] as { apply: boolean }).apply).toBe(false);
});
