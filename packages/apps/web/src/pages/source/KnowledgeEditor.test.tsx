import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import type { KnowledgeSnapshot, TableKnowledge, TermKnowledge } from '../../lib/knowledge';
import { DraftBar } from './DraftBar';
import { DraftProvider } from './DraftContext';
import { ConceptBindButton, ConceptEdit, TableEdit, TermEdit } from './KnowledgeEditor';
import { PendingChanges } from './PendingChanges';
import { sideKnowledge } from '../../test-knowledge';
import { waitUntil } from '../../test-wait';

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
    vi.fn(async (url: string, init?: RequestInit) => {
      const side = sideKnowledge(url, snapshot.version);
      if (side) return side;
      sent.push(JSON.parse(String(init?.body)));
      return Response.json(
        { id: 'change-1', status: canApply ? 'applied' : 'pending' },
        { status: 201 },
      );
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply={canApply}>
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
  await userEvent.click(screen.getByRole('button', { name: '검토하고 적용' }));
  expect(screen.getByText('매출: 이름 → 공통 매출')).toBeInTheDocument();
  // What it would do is read first; applying waits for it.
  const apply = screen.getByRole('button', { name: '적용하기 (v8)' });
  await waitUntil(() => expect(apply).toBeEnabled());
  await userEvent.click(apply);
  await waitUntil(() =>
    expect(sent).toEqual([
      {
        title: '',
        changes: [{ kind: 'table.update', table: 'dw.sales', label: '공통 매출' }],
        apply: true,
        // Checked on the version shown, with the impact the person read.
        base_version: 7,
        impact_token: 'impact-7-a',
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
  await waitUntil(() => expect(sent).toHaveLength(1));
  expect((sent[0] as { apply: boolean }).apply).toBe(false);
});

test('a draft outlives closing the knowledge window', async () => {
  renderEditor(true);
  await userEvent.click(screen.getByRole('button', { name: '매출 편집' }));
  await userEvent.clear(screen.getByLabelText('이름'));
  await userEvent.type(screen.getByLabelText('이름'), '공통 매출');
  await userEvent.click(screen.getByRole('button', { name: '변경에 담기' }));
  cleanup();

  renderEditor(true);
  expect(screen.getByText('변경 1개')).toBeInTheDocument();
});

test('words waiting for review are chosen and applied together as one version', async () => {
  const word = (term: string, id: string) => ({
    id,
    title: `대화에서 배운 용어: ${term}`,
    changes: [{ kind: 'term.add', term: { term, meaning: '게임' } }],
    status: 'pending',
    author: 'alice',
    created_at: '2026-09-24T05:00:00Z',
    base_version: 7,
    applied_version: null,
    decided_by: null,
    origin: 'conversation:c1',
  });
  const sent: unknown[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const side = sideKnowledge(url, snapshot.version);
      if (side) return side;
      if (url.endsWith('/knowledge/changes/apply')) {
        sent.push(JSON.parse(String(init?.body)));
        return Response.json({ changes: [] });
      }
      return Response.json({
        changes: [word('하늘별', 'c-1'), word('아이언윙', 'c-2'), word('보류', 'c-3')],
      });
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <PendingChanges projectId="p1" snapshot={snapshot} />
      </DraftProvider>
    </QueryClientProvider>,
  );
  expect(await screen.findByText('검토 대기 제안 3')).toBeInTheDocument();
  expect(screen.getByText('용어 하늘별: 게임')).toBeInTheDocument();
  expect(screen.getByLabelText('대화에서 배운 용어: 보류 적용에 포함')).not.toBeChecked();
  await userEvent.click(screen.getByLabelText('대화에서 배운 용어: 하늘별 적용에 포함'));
  await userEvent.click(screen.getByLabelText('대화에서 배운 용어: 아이언윙 적용에 포함'));
  const apply = screen.getByRole('button', { name: '선택한 2건 적용 (v8)' });
  await waitUntil(() => expect(apply).toBeEnabled());
  await userEvent.click(apply);
  await waitUntil(() =>
    expect(sent).toEqual([{ ids: ['c-1', 'c-2'], base_version: 7, impact_token: 'impact-7-a' }]),
  );
});

test('a concept is renamed, merged into another, or tied to the columns that name it', async () => {
  const payment = {
    name: 'payment',
    label: '결제',
    synonyms: ['구매'],
    identifiers: [],
    bindings: [],
    key_size: 2,
    problems: [],
  };
  const order = { ...payment, name: 'order', label: '주문', synonyms: [] };
  const sales = {
    ...table,
    columns: [
      { name: 'txn_id', label: '거래ID' },
      { name: 'line_id', label: '상세ID' },
    ],
  } as unknown as TableKnowledge;
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <ConceptEdit concept={payment} concepts={[payment, order]} />
        <ConceptBindButton concept={payment} tables={[sales]} />
        <DraftBar projectId="p1" snapshot={snapshot} />
      </DraftProvider>
    </QueryClientProvider>,
  );
  await userEvent.click(screen.getByRole('button', { name: '결제 편집' }));
  await userEvent.clear(screen.getByLabelText('이름'));
  await userEvent.type(screen.getByLabelText('이름'), '결제 건');
  await userEvent.selectOptions(
    screen.getByLabelText('같은 것을 가리키는 다른 개념과 합치기'),
    'order',
  );
  await userEvent.click(screen.getByRole('button', { name: '변경에 담기' }));

  await userEvent.click(screen.getByRole('button', { name: '식별 컬럼 잇기' }));
  await userEvent.selectOptions(screen.getByLabelText('테이블'), 'dw.sales');
  expect(screen.getByText(/컬럼 2개가 함께 하나를 가리킵니다/)).toBeInTheDocument();
  await userEvent.click(screen.getByLabelText(/거래ID/));
  await userEvent.click(screen.getByLabelText(/상세ID/));
  await userEvent.click(screen.getByRole('button', { name: '변경에 담기' }));

  // Kept with the version it was begun on.
  expect(JSON.parse(localStorage.getItem('knoria:draft:p1')!)).toEqual({
    base: snapshot.version,
    changes: [
      { kind: 'concept.update', concept: 'payment', label: '결제 건', synonyms: ['구매'] },
      { kind: 'concept.merge', concept: 'payment', into: 'order' },
      {
        kind: 'concept.bind',
        concept: 'payment',
        table: 'dw.sales',
        columns: ['txn_id', 'line_id'],
      },
    ],
  });
  expect(screen.getByText('변경 3개')).toBeInTheDocument();
});

test('applying waits for what the change would do, and a change that would break an answer waits for a person', async () => {
  let release: (response: Response) => void = () => {};
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      if (url.includes('/evaluations/latest?')) return Response.json(null);
      if (url.endsWith('/knowledge/impact'))
        return new Promise<Response>((done) => (release = done));
      return Response.json({ id: 'change-1', status: 'applied' }, { status: 201 });
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <TableEdit table={table} />
        <DraftBar projectId="p1" snapshot={snapshot} />
      </DraftProvider>
    </QueryClientProvider>,
  );
  await userEvent.click(screen.getByRole('button', { name: '매출 편집' }));
  await userEvent.type(screen.getByLabelText('설명'), '결제 한 줄');
  await userEvent.click(screen.getByRole('button', { name: '변경에 담기' }));
  await userEvent.click(screen.getByRole('button', { name: '검토하고 적용' }));
  const apply = screen.getByRole('button', { name: '적용하기 (v8)' });
  expect(apply).toBeDisabled();
  release(
    Response.json({
      base_version: 7,
      reached: [],
      reached_total: 0,
      questions_read: 3,
      counts: { same: 2, changes: 0, breaks: 1, mends: 0 },
      differing: [],
      safe: false,
      impact_token: 'read-7',
    }),
  );
  await screen.findByText(/지금까지의 질문 3개/);
  expect(apply).toBeDisabled();
});

test('a draft begun on another version says so and is looked at again before it is applied', async () => {
  localStorage.setItem(
    'knoria:draft:p1',
    JSON.stringify({ base: 5, changes: [{ kind: 'table.update', table: 'dw.sales', label: 'x' }] }),
  );
  renderEditor(true);
  expect(screen.getByText(/v5에서 만든 초안입니다. 지금 지식은 v7/)).toBeInTheDocument();
  cleanup();
  // A draft kept before versions were kept: its base is not known.
  localStorage.setItem(
    'knoria:draft:p1',
    JSON.stringify([{ kind: 'table.update', table: 'dw.sales', label: 'x' }]),
  );
  renderEditor(true);
  expect(screen.getByText(/\?에서 만든 초안입니다/)).toBeInTheDocument();
});

test('an apply refused because the knowledge moved on says so, and the knowledge is read again', async () => {
  const reads: string[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const side = sideKnowledge(url, snapshot.version);
      if (side) return side;
      reads.push(`${init?.method ?? 'GET'} ${url}`);
      return Response.json(
        {
          detail: {
            code: 'knowledge.base_moved',
            base_version: 7,
            active_version: 8,
            message: 'x',
          },
        },
        { status: 409 },
      );
    }),
  );
  const client = new QueryClient();
  const invalidate = vi.spyOn(client, 'invalidateQueries');
  render(
    <QueryClientProvider client={client}>
      <DraftProvider projectId="p1" canApply>
        <TableEdit table={table} />
        <DraftBar projectId="p1" snapshot={snapshot} />
      </DraftProvider>
    </QueryClientProvider>,
  );
  await userEvent.click(screen.getByRole('button', { name: '매출 편집' }));
  await userEvent.type(screen.getByLabelText('설명'), '결제 한 줄');
  await userEvent.click(screen.getByRole('button', { name: '변경에 담기' }));
  await userEvent.click(screen.getByRole('button', { name: '검토하고 적용' }));
  const apply = screen.getByRole('button', { name: '적용하기 (v8)' });
  await waitUntil(() => expect(apply).toBeEnabled());
  await userEvent.click(apply);
  expect(await screen.findByText(/지식이 v7에서 v8로 바뀌었습니다/)).toBeInTheDocument();
  expect(invalidate).toHaveBeenCalledWith({ queryKey: ['project', 'p1', 'knowledge'] });
});

test("U04: a defined concept's edit changes its other words only, never its sentence", async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => sideKnowledge(url) ?? Response.json(null)),
  );
  const term = {
    term: 'VIP',
    meaning: 'VIP는 많이 산 고객',
    synonyms: [],
    refers: [],
    source: '',
    added_by: '',
    added_at: '',
    structure: { table: null, conditions: [], related_rows: [], unmapped: [] },
  } as TermKnowledge;
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <TermEdit term={term} />
      </DraftProvider>
    </QueryClientProvider>,
  );
  await userEvent.click(screen.getByRole('button', { name: 'VIP 편집' }));
  expect(screen.queryByRole('textbox', { name: '뜻' })).toBeNull();
  expect(screen.getByText(/정의한 개념의 문장은 '다시 정의'로 바꿉니다/)).toBeInTheDocument();
  await userEvent.type(screen.getByRole('textbox', { name: /같은 뜻의 다른 말/ }), '우수 고객');
  await userEvent.click(screen.getByRole('button', { name: '변경에 담기' }));
  expect(JSON.parse(localStorage.getItem('knoria:draft:p1')!).changes).toEqual([
    { kind: 'term.update', term: 'VIP', synonyms: ['우수 고객'] },
  ]);
});
