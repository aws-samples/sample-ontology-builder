import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, test, vi } from 'vitest';
import { DecisionInbox } from './DecisionInbox';
import { keys } from '../../lib/query-keys';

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

test.each([403, 404])(
  'a group-only %s removes the selected member detail until the overview is rechecked',
  async (status) => {
    const members = [decision('one'), decision('private')];
    const group = {
      ...members[0],
      group: {
        id: 'group',
        count: 2,
        members: ['table'],
        preview: { items: members, total: 2, next: null },
      },
    };
    let allowed = true;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (raw: string) => {
        const url = new URL(raw, 'http://localhost');
        if (url.searchParams.has('group'))
          return Response.json({ detail: 'Group access withdrawn' }, { status });
        return Response.json({
          items: allowed ? [group] : [decision('remaining')],
          total: 1,
          next: null,
        });
      }),
    );
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <DecisionInbox projectId="p" onClose={() => {}} onOpen={() => {}} />
      </QueryClientProvider>,
    );
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /^Decision private ·/ }));
    expect(screen.getByRole('heading', { name: 'Decision private' })).toBeInTheDocument();
    await act(() => client.invalidateQueries({ queryKey: keys.decisions('p', 'group-members') }));
    await screen.findByText('Group access withdrawn');
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
    expect(screen.queryByText('Different counting criteria')).not.toBeInTheDocument();
    allowed = false;
    await user.click(screen.getByRole('button', { name: '다시 시도' }));
    expect(await screen.findByRole('heading', { name: 'Decision remaining' })).toBeInTheDocument();
    expect(screen.queryByText('Decision private')).not.toBeInTheDocument();
  },
);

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

test('the hint to open a group and the row of pages appear only where there is one', async () => {
  let page: object = { items: [decision('one'), decision('two')], total: 2, next: null };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (raw: string) =>
      Response.json(
        new URL(raw, 'http://localhost').searchParams.has('group')
          ? { items: [decision('one'), decision('two')], total: 2, next: null }
          : page,
      ),
    ),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <DecisionInbox projectId="p" onClose={() => {}} onOpen={() => {}} />
    </QueryClientProvider>,
  );
  await screen.findByRole('article');
  const hint = '묶음을 펼쳐 항목을 고르면 바로 검토할 수 있습니다.';
  expect(screen.queryByText(hint)).toBeNull();
  expect(screen.queryByRole('navigation', { name: '결정 목록 페이지' })).toBeNull();
  const group = { id: 'g', count: 2, members: [] };
  page = { items: [{ ...decision('one'), group }], total: 21, next: 20, grouped: true };
  await act(() => client.invalidateQueries({ queryKey: keys.decisions('p') }));
  expect(await screen.findByText(hint)).toBeVisible();
  expect(screen.getByRole('navigation', { name: '결정 목록 페이지' })).toBeVisible();
});

test('how many there are is said once, and which of them only where there are pages', async () => {
  let page: object = { items: [decision('one'), decision('two')], total: 2, next: null };
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json(page)),
  );
  const show = () =>
    render(
      <QueryClientProvider client={new QueryClient()}>
        <DecisionInbox projectId="p" onClose={() => {}} onOpen={() => {}} />
      </QueryClientProvider>,
    );
  const { unmount } = show();
  expect(await screen.findByText('결정할 항목 2건')).toBeInTheDocument();
  expect(screen.queryByText('1–2 / 2')).toBeNull();
  unmount();

  page = { items: [decision('one'), decision('two')], total: 21, next: 20 };
  show();
  const pages = await screen.findByRole('navigation', { name: '결정 목록 페이지' });
  expect(within(pages).getByText('1–2 / 21')).toBeInTheDocument();
  expect(screen.getAllByText('1–2 / 21')).toHaveLength(1);
});

test('a waiting change shows what the knowledge says now beside what it would say', async () => {
  const { initialKnowledge } = await import('../../lib/knowledge');
  const snapshot = initialKnowledge('p');
  const word = (term: string, meaning: string) => ({
    term,
    meaning,
    synonyms: [],
    refers: [],
    source: '',
    added_by: '',
    added_at: '',
  });
  snapshot.terms = [word('단골', '세 번 넘게 산 손님')];
  const waiting = (id: string, term: string, meaning: string) => ({
    id,
    title: `${term}의 뜻`,
    status: 'pending' as const,
    author: 'mina',
    created_at: '2026-12-01T00:00:00Z',
    base_version: 1,
    applied_version: null,
    decided_by: null,
    changes: [{ kind: 'term.add' as const, term: word(term, meaning) }],
  });
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      Response.json({
        items: [
          { ...decision('change:a'), kind: 'pending' },
          { ...decision('change:b'), kind: 'pending' },
        ],
        total: 2,
        next: null,
      }),
    ),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DecisionInbox
        projectId="p"
        snapshot={snapshot}
        changes={[
          waiting('a', '단골', '다섯 번 넘게 산 손님'),
          waiting('b', '새손님', '처음 산 손님'),
        ]}
        onClose={() => {}}
        onOpen={() => {}}
      />
    </QueryClientProvider>,
  );
  const sides = () => screen.getByRole('region', { name: '무엇이 바뀌나요' });
  await screen.findByRole('article');
  expect(sides()).toHaveTextContent('단골지금세 번 넘게 산 손님바뀌면다섯 번 넘게 산 손님');
  await userEvent.click(screen.getByRole('button', { name: /^Decision change:b/ }));
  expect(sides()).toHaveTextContent('새손님지금아직 정한 내용이 없습니다.바뀌면처음 산 손님');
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

test('expands groups in place, keeps the selected detail when collapsed, and loads more items', async () => {
  const items = Array.from({ length: 25 }, (_, i) => decision(`item-${i + 1}`));
  const group = { ...items[0], group: { id: 'related:a', count: 25, members: ['a', 'b', 'c'] } };
  const calls: string[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      calls.push(url);
      const params = new URL(url, 'http://localhost').searchParams;
      const counts = { all: 26, open: 25, deferred: 1, blocked: 0, now: 25, in_flow: 0, quiet: 0 };
      if (params.get('review_state') === 'in_flow')
        return Response.json({
          items: [],
          total: 0,
          next: null,
          grouped: true,
          decision_total: 0,
          counts,
        });
      if (params.get('group')) {
        const offset = Number(params.get('offset') ?? 0);
        return Response.json({
          items: items.slice(offset, offset + 20),
          total: 25,
          next: offset === 0 ? 20 : null,
          counts,
        });
      }
      return Response.json({
        items: [group],
        total: 1,
        next: null,
        decision_total: 25,
        grouped: true,
        counts,
      });
    }),
  );
  const open = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DecisionInbox projectId="p" onClose={() => {}} onOpen={open} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText('1개 묶음 · 결정 25건')).toBeVisible();
  expect(screen.queryByRole('button', { name: '묶음 열어보기' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '묶음 목록' })).not.toBeInTheDocument();
  const list = screen.getByRole('navigation', { name: '결정 목록' });
  await userEvent.click(await within(list).findByRole('button', { name: /^Decision item-2 ·/ }));
  expect(within(screen.getByRole('article')).getByRole('heading')).toHaveTextContent(
    'Decision item-2',
  );
  const toggle = within(list).getByRole('button', { expanded: true });
  await userEvent.click(toggle);
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  expect(
    within(list).queryByRole('button', { name: /^Decision item-2 ·/ }),
  ).not.toBeInTheDocument();
  expect(within(screen.getByRole('article')).getByRole('heading')).toHaveTextContent(
    'Decision item-2',
  );
  const reads = calls.length;
  await userEvent.click(toggle);
  expect(calls).toHaveLength(reads);
  await userEvent.click(await screen.findByRole('button', { name: '나머지 5건 더 보기' }));
  await userEvent.click(await within(list).findByRole('button', { name: /^Decision item-25 ·/ }));
  expect(within(screen.getByRole('article')).getByRole('heading')).toHaveTextContent(
    'Decision item-25',
  );
  expect(open).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole('button', { name: '변경 내용과 영향 검토' }));
  expect(open).toHaveBeenCalledWith('proposals', 'item-25');
  await userEvent.click(screen.getByRole('button', { name: '질문할 때 0' }));
  await waitFor(() => expect(screen.queryByRole('article')).not.toBeInTheDocument());
  expect(calls.at(-1)).toContain('review_state=in_flow');
});

test('expands prefetched groups instantly and keeps the selected content while a filter loads', async () => {
  const members = [decision('ready-one'), decision('ready-two')];
  const group = {
    ...members[0],
    group: {
      id: 'table:ready',
      count: 2,
      members: ['table'],
      preview: { items: members, total: 2, next: null },
    },
  };
  let finish: ((value: Response) => void) | undefined;
  const fetcher = vi.fn(async (url: string) => {
    const params = new URL(url, 'http://localhost').searchParams;
    if (params.get('review_state') === 'in_flow')
      return new Promise<Response>((resolve) => {
        finish = resolve;
      });
    return Response.json({
      items: [group],
      total: 1,
      next: null,
      grouped: true,
      decision_total: 2,
      counts: { all: 2, open: 2, deferred: 0, blocked: 0, now: 2, in_flow: 0, quiet: 0 },
    });
  });
  vi.stubGlobal('fetch', fetcher);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DecisionInbox projectId="instant" onClose={() => {}} onOpen={() => {}} />
    </QueryClientProvider>,
  );
  const member = await screen.findByRole('button', { name: /^Decision ready-two ·/ });
  await userEvent.click(member);
  const detail = screen.getByRole('article');
  expect(within(detail).getByRole('heading')).toHaveTextContent('Decision ready-two');
  expect(fetcher).toHaveBeenCalledTimes(1);
  const toggle = screen.getByRole('button', { expanded: true });
  await userEvent.click(toggle);
  await userEvent.click(toggle);
  expect(fetcher).toHaveBeenCalledTimes(1);
  await userEvent.click(screen.getByRole('button', { name: '질문할 때 0' }));
  await waitFor(() => expect(finish).toBeDefined());
  expect(screen.getByRole('article')).toBe(detail);
  expect(within(detail).getByRole('heading')).toHaveTextContent('Decision ready-two');
  expect(member).toBeVisible();
  expect(screen.getByText('목록 업데이트 중')).toBeVisible();
  expect(screen.queryByText('검토 목록을 준비하고 있습니다.')).not.toBeInTheDocument();
  await act(async () =>
    finish?.(
      Response.json({
        items: [],
        total: 0,
        next: null,
        grouped: true,
        counts: { all: 2, open: 2, deferred: 0, blocked: 0, now: 2, in_flow: 0, quiet: 0 },
      }),
    ),
  );
  await waitFor(() => expect(screen.queryByRole('article')).not.toBeInTheDocument());
});

test('says where reviews came from and what each choice changes in answers', async () => {
  const card = {
    ...decision('case-1'),
    kind: 'registry',
    category: 'document_vs_metric',
    origin: 'document',
    section: 'in_flow',
    definitions: {
      word: 'Active vendor',
      documents: [
        { document_id: 'd1', document_name: 'Policy.pdf', meaning: 'Ordered in 90 days' },
      ],
      data: [{ metric: 'm1', label: 'Active vendors', conditions: 'active_flag = Y' }],
      terms: [],
    },
  };
  const calls: string[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      calls.push(url);
      return Response.json({
        items: [card],
        total: 1,
        next: null,
        counts: { all: 1, now: 0, in_flow: 1, quiet: 0, deferred: 0 },
        sections_by_origin: { document: { now: 0, in_flow: 1, quiet: 0 } },
      });
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DecisionInbox projectId="p" onClose={() => {}} onOpen={() => {}} />
    </QueryClientProvider>,
  );
  const origins = await screen.findByRole('list', { name: '어디서 생긴 검토인지' });
  expect(origins).toHaveTextContent('문서에서 확인 0 · 질문할 때 1 · 답은 그대로 0');
  expect(calls[0]).toContain('review_state=now');
  const shown = await screen.findByRole('region', { name: '고르면 달라지는 것' });
  expect(shown).toHaveTextContent('지금: 이 말로 묻는 질문은 어느 정의로 셀지 되묻습니다.');
  expect(shown).toHaveTextContent("문서 'Policy.pdf'대로 고르면: Ordered in 90 days");
  expect(shown).toHaveTextContent("지표 'Active vendors'대로 고르면: active_flag = Y");
  expect(shown).toHaveTextContent('질문이 이 말을 쓰면 그때 묻습니다.');
});

test('a document read otherwise than a project term says answers keep the term', async () => {
  const card = {
    ...decision('case-2'),
    kind: 'registry',
    category: 'document_vs_term',
    origin: 'document',
    section: 'quiet',
    definitions: {
      word: 'END DATE',
      documents: [{ document_id: 'd2', document_name: 'Spec.md', meaning: 'Last service day' }],
      data: [],
      terms: [{ term: 'endDate', meaning: '계약 종료일', from: 'source' }],
    },
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ items: [card], total: 1, next: null })),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DecisionInbox projectId="p" onClose={() => {}} onOpen={() => {}} />
    </QueryClientProvider>,
  );
  const shown = await screen.findByRole('region', { name: '고르면 달라지는 것' });
  expect(shown).toHaveTextContent("지금: 답은 프로젝트 용어 'endDate'의 뜻으로 읽습니다.");
  expect(shown).toHaveTextContent('어느 쪽이든 답은 그대로입니다.');
  expect(screen.getByRole('article')).toHaveTextContent(
    '질문은 지금처럼 프로젝트 용어의 뜻으로 읽습니다.',
  );
});
