import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import type { TableKnowledge } from '../../lib/knowledge';
import { DraftProvider } from './DraftContext';
import { JoinAddButton } from './JoinAdd';
import { draftKey } from './knowledge-draft';

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

const tables = [
  { id: 'dw.orders', name: 'orders', label: '주문', columns: [{ name: 'shop', label: '매장' }] },
  { id: 'dw.shops', name: 'shops', label: '매장', columns: [{ name: 'code', label: '매장 코드' }] },
] as unknown as TableKnowledge[];

const measured = {
  kind: 'join.add',
  child_table: 'dw.orders',
  parent_table: 'dw.shops',
  pairs: [['shop', 'code']],
  measured: {
    cardinality: 'N:1',
    inner_safe: true,
    coverage: 0.995,
    child_rows: 1000,
    matched_rows: 995,
    measured_at: '2026-11-20T00:00:00Z',
  },
};

async function chooseSides(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole('button', { name: '조인 추가' }));
  await user.selectOptions(screen.getByLabelText('가리키는 테이블'), 'dw.orders');
  await user.selectOptions(screen.getByLabelText('가리키는 컬럼'), 'shop');
  await user.selectOptions(screen.getByLabelText('가리켜지는 테이블'), 'dw.shops');
  await user.selectOptions(screen.getByLabelText('키 컬럼'), 'code');
}

const wrap = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <JoinAddButton projectId="p1" tables={tables} />
      </DraftProvider>
    </QueryClientProvider>,
  );

test('a join is measured on the data before it goes into the draft, as measured', async () => {
  const user = userEvent.setup();
  const sent: unknown[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      sent.push(JSON.parse(String(init?.body)));
      return Response.json(measured);
    }),
  );
  wrap();
  await chooseSides(user);
  const save = screen.getByRole('button', { name: '변경에 담기' });
  expect(save).toBeDisabled();
  await user.click(screen.getByRole('button', { name: '데이터로 측정' }));
  expect(
    await screen.findByText(/행 1,000개 중 995개\(99.5%\)가 짝을 찾았습니다/),
  ).toBeInTheDocument();
  expect(sent).toEqual([
    {
      kind: 'join.add',
      child_table: 'dw.orders',
      parent_table: 'dw.shops',
      pairs: [['shop', 'code']],
    },
  ]);
  await user.click(save);
  expect(JSON.parse(localStorage.getItem(draftKey('p1'))!).changes).toEqual([measured]);
});

test('a join the data does not bear out says why and is not added', async () => {
  const user = userEvent.setup();
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      Response.json(
        { detail: '[join.not_found] 대부분의 행이 부모를 찾지 못했습니다' },
        { status: 422 },
      ),
    ),
  );
  wrap();
  await chooseSides(user);
  await user.click(screen.getByRole('button', { name: '데이터로 측정' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('부모를 찾지 못했습니다');
  expect(screen.getByRole('button', { name: '변경에 담기' })).toBeDisabled();
});
