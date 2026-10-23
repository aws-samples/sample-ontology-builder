import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, test, vi } from 'vitest';
import { DecisionInbox } from './DecisionInbox';

const decision = (id: string) => ({
  id,
  title: `Decision ${id}`,
  reason: 'Different counting criteria',
  members: [],
  kind: 'proposals',
  impact: 'unknown',
  basis: 'a'.repeat(64),
  state: 'open',
  state_revision: 0,
  assignee: '',
});
afterEach(() => vi.unstubAllGlobals());

test('lists all decisions, selects a detail, and opens the selected review', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      Response.json({ items: [decision('one'), decision('two')], total: 2, next: null }),
    ),
  );
  const open = vi.fn(),
    close = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DecisionInbox projectId="p" onClose={close} onOpen={open} />
    </QueryClientProvider>,
  );
  const list = await screen.findByRole('navigation', { name: '결정 목록' });
  expect(within(list).getAllByRole('button')).toHaveLength(2);
  await userEvent.click(within(list).getByRole('button', { name: /^Decision two/ }));
  const detail = screen.getByRole('article', { name: '선택한 결정' });
  expect(within(detail).getByRole('heading')).toHaveTextContent('Decision two');
  await userEvent.click(within(detail).getByRole('button', { name: '변경 내용과 영향 검토' }));
  expect(close).toHaveBeenCalled();
  expect(open).toHaveBeenCalledWith('proposals', 'two');
});

test('paging does not remove an in-progress reason and a successful save survives refresh failure', async () => {
  let finish: ((response: Response) => void) | undefined;
  let saved = false;
  const bodies: unknown[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === 'PUT') {
        bodies.push(JSON.parse(String(init.body)));
        saved = true;
        return Response.json({});
      }
      if (saved) return Response.json({ detail: 'Refresh unavailable' }, { status: 503 });
      if (url.includes('offset=20'))
        return new Promise<Response>((resolve) => {
          finish = resolve;
        });
      return Response.json({ items: [decision('one')], total: 21, next: 20 });
    }),
  );
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <DecisionInbox projectId="p" onClose={() => {}} onOpen={() => {}} />
    </QueryClientProvider>,
  );
  await userEvent.click(await screen.findByRole('button', { name: '보류·담당자 관리' }));
  await userEvent.type(screen.getByLabelText('판단 이유'), 'Await the owner');
  await userEvent.type(screen.getByLabelText('담당자'), 'mina');
  await userEvent.click(screen.getByRole('button', { name: '다음 판단' }));
  await waitFor(() => expect(finish).toBeDefined());
  expect(screen.getByLabelText('판단 이유')).toHaveValue('Await the owner');
  await act(async () =>
    finish?.(Response.json({ items: [decision('two')], total: 21, next: null })),
  );
  expect(screen.getByLabelText('판단 이유')).toHaveValue('Await the owner');
  await userEvent.click(screen.getByRole('button', { name: '팀에 보류로 저장' }));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(bodies[0]).toMatchObject({
    id: 'one',
    reason: 'Await the owner',
    assignee: 'mina',
    state: 'deferred',
    revision: 0,
  });
  await waitFor(() => expect(screen.getByRole('article')).toHaveTextContent('팀에서 보류 중'));
  expect(screen.getByRole('article')).toHaveTextContent('Await the owner');
});

test('decision guidance follows the display language while original evidence and review IDs are preserved', async () => {
  const { default: i18n } = await import('../../i18n');
  const { initialKnowledge } = await import('../../lib/knowledge');
  const form = (label: string) => ({
    label,
    description: '',
    synonyms: [],
    origin: 'generated' as const,
    basis: '',
    needs_review: false,
  });
  const snapshot = initialKnowledge('p');
  snapshot.metrics = [
    {
      id: 'm1',
      name: 'active_vendor_count',
      label: '활성 공급업체 수',
      description: '',
      synonyms: [],
      table: 'vendors',
      aggregation: 'count',
      target_column: null,
      filters: [],
      time_column: null,
      unknowns: [],
      status: 'valid',
      problems: [],
      proposed: null,
      i18n: { en: form('Active Vendor Count'), ja: form('有効な仕入先数') },
    },
  ];
  const definition = {
    ...decision('definition-case'),
    kind: 'registry',
    title: "'활성 공급사'을(를) 어떤 정의로 볼까요?",
    reason: '문서의 정의와 프로젝트에서 사용 중인 정의가 다릅니다. 원문 근거.',
    members: ['document:doc1'],
    definitions: {
      word: '활성 공급사',
      documents: [
        {
          document_id: 'doc1',
          document_name: 'vendor-policy.pdf',
          meaning: '최근 6개월 내 구매한 활성 공급사',
        },
      ],
      data: [{ metric: 'm1', label: '활성 공급업체 수', conditions: '활성 여부 = true' }],
    },
  };
  const pair = {
    ...decision('definition_pair:m1|m2'),
    title: '같은 지표의 다른 계산',
    reason: '같은 기준에서 비교한 두 계산 결과가 다릅니다.',
    members: ['m1', 'm2'],
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ items: [definition, pair], total: 2, next: null })),
  );
  const open = vi.fn();
  await i18n.changeLanguage('en');
  try {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <DecisionInbox projectId="p" snapshot={snapshot} onClose={() => {}} onOpen={open} />
      </QueryClientProvider>,
    );
    const heading = await screen.findByRole('heading', {
      name: 'Which definition should apply to Active Vendor Count?',
    });
    expect(heading).toBeVisible();
    expect(screen.getByText(/The document defines this differently/)).toBeVisible();
    const quote = screen.getByText('최근 6개월 내 구매한 활성 공급사');
    expect(quote).not.toBeVisible();
    await userEvent.click(
      screen.getByText('Document definition · original text · vendor-policy.pdf'),
    );
    expect(quote).toBeVisible();
    await act(() => i18n.changeLanguage('ja'));
    expect(
      screen.getByRole('heading', { name: '有効な仕入先数にはどの定義を適用しますか？' }),
    ).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: '変更内容と影響を確認' }));
    expect(open).toHaveBeenCalledWith('registry', 'definition-case');
    await act(() => i18n.changeLanguage('en'));
    await userEvent.click(
      screen.getByRole('button', { name: /Different calculations of the same metric/ }),
    );
    expect(
      screen.getByRole('heading', {
        name: 'Different calculations of the same metric · Active Vendor Count',
      }),
    ).toBeVisible();
    expect(screen.getByText(/The two calculations produced different results/)).toBeVisible();
    expect(pair.title).toBe('같은 지표의 다른 계산');
    expect(definition.reason).toContain('원문 근거');
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});

test("a document's definition reads its prepared words in the screen language, none asked", async () => {
  const { default: i18n } = await import('../../i18n');
  const meaning = '최근 6개월 내 구매한 활성 공급사';
  const definition = {
    ...decision('definition-case'),
    kind: 'registry',
    title: "'활성 공급사'을(를) 어떤 정의로 볼까요?",
    reason: '문서의 정의와 프로젝트에서 사용 중인 정의가 다릅니다.',
    members: ['document:doc1'],
    definitions: {
      word: '활성 공급사',
      documents: [
        {
          document_id: 'doc1',
          document_name: 'vendor-policy.pdf',
          meaning,
          // Prepared with the document's analysis: English ready, Japanese not yet.
          texts: {
            base: 'ko',
            forms: {
              en: {
                label: 'Active supplier',
                description: 'An active supplier that purchased in the last 6 months',
                synonyms: [],
              },
            },
            languages: { en: 'ready', ja: 'preparing' },
          },
        },
      ],
      data: [],
    },
  };
  const fetched = vi.fn(async () => Response.json({ items: [definition], total: 1, next: null }));
  vi.stubGlobal('fetch', fetched);
  await i18n.changeLanguage('en');
  try {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <DecisionInbox projectId="p" onClose={() => {}} onOpen={() => {}} />
      </QueryClientProvider>,
    );
    expect(
      await screen.findByText('An active supplier that purchased in the last 6 months'),
    ).toBeVisible();
    // The words it was written in stay under the original.
    expect(screen.getByText(meaning)).not.toBeVisible();
    const calls = fetched.mock.calls.length;
    await act(() => i18n.changeLanguage('ja'));
    expect(screen.queryByText(/An active supplier/)).toBeNull();
    expect(screen.getByText('翻訳を準備中')).toBeVisible();
    expect(fetched.mock.calls.length).toBe(calls);
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});
