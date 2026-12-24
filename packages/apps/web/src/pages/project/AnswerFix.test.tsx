import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { FixDraft, Question } from '../../lib/questions';
import { AnswerFix, changesOf, fieldsOf, readWith } from './AnswerFix';
import { waitUntil } from '../../test-wait';

afterEach(() => vi.unstubAllGlobals());

const snapshot = {
  project_id: 'p1',
  version: 4,
  base_language: 'ko',
  tables: [
    {
      id: 'dw.sales',
      database: 'dw',
      name: 'sales',
      label: '결제',
      columns: [
        { name: 'amt', label: '금액' },
        { name: 'refunded', label: '환불 여부', values: ['Y', 'N'] },
      ],
    },
  ],
  metrics: [
    {
      id: 'dw.sales.revenue',
      label: '매출',
      table: 'dw.sales',
      aggregation: 'sum',
      target_column: 'amt',
      filters: [],
      synonyms: [],
    },
  ],
  terms: [],
  concepts: [],
  joins: [],
  code_domains: [],
} as unknown as KnowledgeSnapshot;

const question = {
  id: 'q1',
  project_id: 'p1',
  question: '지난달 매출',
  status: 'answered',
  answer: { sql: 'SELECT 1', spec: { measures: [{ metric: 'dw.sales.revenue', label: '매출' }] } },
} as unknown as Question;

const refundsOut = {
  kind: 'metric.update',
  metric: 'dw.sales.revenue',
  filters: [{ column: 'refunded', op: 'not in', value: ['Y'] }],
};

function served(sent: { url: string; body: unknown }[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const body = init?.body ? JSON.parse(String(init.body)) : null;
      sent.push({ url, body });
      if (url.includes('/evaluations/latest?')) return Response.json(null);
      if (url.endsWith('/fix'))
        return Response.json({
          kind: 'rule',
          changes: [refundsOut],
          said: '환불된 결제를 뺐습니다',
          read_with: ['document:doc-1'],
        });
      if (url.endsWith('/knowledge/impact'))
        return Response.json({
          base_version: 4,
          impact_token: 'fix-read',
          reached: [],
          reached_total: 1,
          questions_read: 9,
          confirmed_read: 1,
          counts: { same: 8, changes: 1, breaks: 0, mends: 0 },
          results: { same: 0, differs: 1, unchecked: 0, breaks: 0 },
          differing: [],
          safe: true,
          focus: {
            question_id: 'q1',
            question: '지난달 매출',
            confirmed: false,
            how: 'changes',
            before_sql: 'SELECT 1',
            after_sql: 'SELECT 2',
            error: '',
            compared: {
              columns: ['매출'],
              before: [['1234']],
              after: [['1189']],
              same: false,
              error: '',
            },
          },
        });
      return Response.json(
        { id: 'change-1', status: 'applied', applied_version: 5 },
        { status: 201 },
      );
    }),
  );
}

test('a fix is chosen, filled by Claude, previewed on its own question and applied', async () => {
  const user = userEvent.setup();
  const sent: { url: string; body: unknown }[] = [];
  served(sent);
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <AnswerFix question={question} snapshot={snapshot} />
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole('button', { name: '고치기' }));
  const sheet = screen.getByRole('dialog', { name: '답에서 지식 고치기' });
  // What was wrong first (optional); choosing a kind fills it at once.
  await user.type(within(sheet).getByLabelText(/무엇이 틀렸나요\?/), '환불이 들어가 있어요');
  await user.click(within(sheet).getByRole('radio', { name: /빠진 조건/ }));
  expect(await within(sheet).findByText('환불된 결제를 뺐습니다')).toBeInTheDocument();
  expect(sent.find((s) => s.url.endsWith('/fix'))!.body).toEqual({
    kind: 'rule',
    note: '환불이 들어가 있어요',
    language: 'ko',
    returns_read: true,
  });
  // What Claude filled shows in the fields, marked until changed.
  const column = within(sheet).getByLabelText('컬럼');
  expect(column).toHaveValue('refunded');
  expect(column.closest('label')).toHaveAttribute('data-filled');
  expect(within(sheet).getByLabelText('값 (쉼표로 구분)')).toHaveValue('Y');
  await user.click(within(sheet).getByRole('button', { name: '바뀐 답 미리 보기' }));
  // This question's answer, before and after.
  expect(await within(sheet).findByText('1189')).toBeInTheDocument();
  expect(within(sheet).getByText('1234')).toBeInTheDocument();
  expect(sent.find((s) => s.url.endsWith('/knowledge/impact'))!.body).toMatchObject({
    changes: [refundsOut],
    focus: 'q1',
  });
  const apply = within(sheet).getByRole('button', { name: '적용' });
  await waitUntil(() => expect(apply).toBeEnabled());
  await user.click(apply);
  expect(await within(sheet).findByText(/적용했습니다 · 지식 v5/)).toBeInTheDocument();
  expect(sent.find((s) => s.url.endsWith('/knowledge/changes'))!.body).toMatchObject({
    changes: [refundsOut],
    apply: true,
    base_version: 4,
    impact_token: 'fix-read',
    // Claude's words: kept to those who may read what it had read.
    read_with: ['document:doc-1'],
  });
});

test("what Claude had read is sent with its words, and not with the person's own", () => {
  const read_with = ['document:doc-1'];
  const filled: FixDraft = { kind: 'rule', changes: [refundsOut as never], said: '', read_with };
  const unfilled: FixDraft = { kind: 'term', changes: [], said: '두 매출은 같습니다', read_with };
  expect(readWith(null, 'term')).toBeUndefined();
  expect(readWith(filled, 'rule')).toEqual(read_with);
  expect(readWith(unfilled, 'term')).toBeUndefined();
  // What it said without filling the form is given as a link's evidence.
  expect(readWith(unfilled, 'meaning')).toEqual(read_with);
});

test('a form filled by hand means the same changes, and says nothing until it says enough', () => {
  const fields = fieldsOf(refundsOut as never, '');
  expect(changesOf('rule', fields, snapshot)).toEqual([refundsOut]);
  expect(changesOf('rule', { ...fields, values: '' }, snapshot)).toEqual([]);
  expect(changesOf('metric', { ...fields, aggregation: 'avg', column: '' }, snapshot)).toEqual([
    { kind: 'metric.update', metric: 'dw.sales.revenue', aggregation: 'avg' },
  ]);
  expect(
    changesOf('synonym', { ...fields, target: 'metric:dw.sales.revenue', words: '매상' }, snapshot),
  ).toEqual([{ kind: 'metric.update', metric: 'dw.sales.revenue', synonyms: ['매상'] }]);
});

test('a kind that does not fit says which does, and fills it as that kind', async () => {
  const user = userEvent.setup();
  const asked: unknown[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (!url.endsWith('/fix')) return Response.json(null);
      const body = JSON.parse(String(init?.body));
      asked.push(body);
      return Response.json(
        body.kind === 'synonym'
          ? {
              kind: 'synonym',
              changes: [],
              said: "'지난달'이 어느 기간인지의 문제라 '이 단어의 뜻'으로 고치는 게 맞아요.",
              suggested: 'term',
            }
          : { kind: 'term', changes: [], said: '' },
      );
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AnswerFix question={question} snapshot={snapshot} />
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole('button', { name: '고치기' }));
  await user.click(screen.getByRole('radio', { name: /다른 이름/ }));
  expect(await screen.findByText(/이 단어의 뜻'으로 고치는 게 맞아요/)).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: "'이 단어의 뜻'(으)로 바꿔서 채우기" }));
  expect(
    await screen.findByText(
      '질문에 나온 말과 그 뜻을 적으세요. 특정 행을 가리키면 테이블·컬럼·값도 고르세요.',
    ),
  ).toBeInTheDocument();
  expect(asked).toEqual([
    { kind: 'synonym', note: '', language: 'ko', returns_read: true },
    { kind: 'term', note: '', language: 'ko', returns_read: true },
  ]);
  // Nothing filled: what to do is said, the form is the person's.
  expect(await screen.findByText('위 안내대로 아래 칸을 직접 골라 주세요.')).toBeInTheDocument();
});

test("a word's column may be on a table the answer did not read", async () => {
  const user = userEvent.setup();
  const wider = {
    ...snapshot,
    tables: [
      ...snapshot.tables,
      {
        id: 'dw.film',
        database: 'dw',
        name: 'film',
        label: '영화',
        columns: [{ name: 'rating', label: '등급', values: ['G', 'PG', 'R'] }],
      },
    ],
  } as unknown as KnowledgeSnapshot;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      url.endsWith('/fix')
        ? Response.json({ kind: 'term', changes: [], said: '' })
        : Response.json(null),
    ),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AnswerFix question={question} snapshot={wider} />
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole('button', { name: '고치기' }));
  await user.click(screen.getByRole('radio', { name: /이 단어의 뜻/ }));
  const table = await screen.findByLabelText('테이블');
  const offered = within(table)
    .getAllByRole('option')
    .map((o) => o.textContent);
  // The answer's table first, then every other table the person may read.
  expect(offered.slice(1)).toEqual(['결제', '영화']);
  await user.selectOptions(table, 'dw.film');
  const column = screen.getByLabelText('컬럼');
  expect(within(column).getByRole('option', { name: '등급' })).toBeInTheDocument();
});
