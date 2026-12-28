import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import { KnowledgeReviewInbox } from './KnowledgeReviewInbox';
import { waitUntil } from '../../test-wait';
import { keys } from '../../lib/query-keys';
import i18n from '../../i18n';

vi.mock('../source/EvidenceReview', () => ({ EvidenceReview: () => null }));
vi.mock('../documents/DocumentDetail', () => ({ DocumentDetail: () => null }));
vi.mock('./KnowledgeReviewTools', () => ({ KnowledgeReviewTools: () => null }));
afterEach(() => vi.unstubAllGlobals());

test('the definitions tab shows loading before it asks the reader to select a case', async () => {
  let finish!: (response: Response) => void;
  vi.stubGlobal(
    'fetch',
    vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          finish = resolve;
        }),
    ),
  );
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <KnowledgeReviewInbox projectId="p" canEdit embedded />
    </QueryClientProvider>,
  );
  expect(screen.getByRole('status')).toHaveTextContent('정의와 근거를 불러오고 있습니다');
  expect(screen.queryByText('검토할 항목을 선택하세요')).toBeNull();
  const item = { id: 'root', target: '매출', question: '매출', revision: 1, state: 'open' };
  await act(async () => finish(Response.json({ items: [{ ...item, candidates: 2 }], next: null })));
  expect(await screen.findByText('검토할 항목을 선택하세요')).toBeVisible();
  expect(screen.queryByRole('status')).toBeNull();
  // Everything is on this page: there are no pages to turn.
  expect(screen.queryByRole('navigation')).toBeNull();
});

test('with nothing to judge, the definitions tab says what comes here and asks for no choice', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ items: [], next: null })),
  );
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <KnowledgeReviewInbox projectId="p" canEdit embedded />
    </QueryClientProvider>,
  );
  expect(
    await screen.findByRole('heading', { name: '새로 판단할 항목이 없습니다.' }),
  ).toBeVisible();
  expect(screen.getByText(/다르게 설명한 문서가 있으면 여기에 모입니다/)).toHaveTextContent(
    '처리한 판단도 보기',
  );
  expect(screen.queryByText('검토할 항목을 선택하세요')).toBeNull();
  expect(screen.queryByRole('button')).toBeNull();
  // Once past decisions are shown as well, the note no longer points at the box already ticked.
  await userEvent.click(screen.getByRole('checkbox', { name: '처리한 판단도 보기' }));
  await waitFor(() =>
    expect(screen.getByText(/여기에 모입니다/)).not.toHaveTextContent('처리한 판단도 보기'),
  );
});

test('unavailable candidates remain readable in English and become applicable after a refresh', async () => {
  const item = {
    id: 'root',
    target: 'Ratio',
    question: 'Ratio',
    revision: 1,
    state: 'open',
    candidates: 1,
  };
  let applicable = false;
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (raw: string) => {
      const path = new URL(raw, 'http://localhost').pathname;
      if (path.endsWith('/cases')) return Response.json({ items: [item], next: null });
      if (path.endsWith('/cases/root'))
        return Response.json({
          case: item,
          next: null,
          candidates: [
            {
              id: 'candidate',
              label: 'Ratio',
              status: 'open',
              semantic_revision: 1,
              support_revision: 1,
              supports: 1,
              contradictions: 0,
              value: { description: 'Original proposed ratio' },
              applicability: {
                applicable,
                issues: applicable
                  ? []
                  : [{ code: 'missing_denominator', reference: 'metric-retired' }],
              },
            },
          ],
        });
      return Response.json({ items: [], next: null });
    }),
  );
  try {
    await i18n.changeLanguage('en');
    render(
      <QueryClientProvider client={cache}>
        <KnowledgeReviewInbox projectId="p" canEdit />
      </QueryClientProvider>,
    );
    await userEvent.click(await screen.findByRole('button', { name: /Ratio/ }));
    await userEvent.click(await screen.findByRole('radio', { name: 'Original proposed ratio' }));
    await userEvent.type(
      screen.getByLabelText(i18n.t('review:registry.reason')),
      'Use the reviewed ratio',
    );
    const adopt = screen.getByRole('button', { name: i18n.t('review:registry.adopt') });
    expect(adopt).toBeDisabled();
    expect(
      screen.getByText('The denominator metric is unavailable: metric-retired'),
    ).toBeInTheDocument();
    applicable = true;
    await act(() => cache.invalidateQueries({ queryKey: keys.review.case('p', 'root', '') }));
    await waitFor(() => expect(adopt).toBeEnabled());
    expect(screen.queryByText('Cannot apply to the current knowledge')).not.toBeInTheDocument();
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});

test.each([
  ['en', 'target_removed', /Closed because its target or premise disappeared in knowledge v9/],
  [
    'en',
    'analysis_replaced',
    /analysis published in knowledge v9 no longer proposes a different calculation/,
  ],
  ['ko', 'analysis_replaced', /지식 v9의 분석에서 이 지표에 다른 계산을 제안하지 않아/],
  ['ja', 'analysis_replaced', /ナレッジ v9 の分析でこの指標に異なる計算が提案されなくなったため/],
] as const)(
  'superseded reviews show their %s reason %s and cannot be adopted',
  async (language, reason, note) => {
    const superseded = {
      reason,
      knowledge_version: 9,
      previous_version: 8,
      references: ['metric-retired'],
    };
    const item = {
      id: 'root',
      target: 'Old metric',
      question: 'Old metric',
      revision: 2,
      state: 'resolved',
      candidates: 1,
      superseded,
    };
    vi.stubGlobal(
      'fetch',
      vi.fn(async (raw: string) => {
        const path = new URL(raw, 'http://localhost').pathname;
        if (path.endsWith('/cases')) return Response.json({ items: [item], next: null });
        if (path.endsWith('/cases/root'))
          return Response.json({
            case: item,
            next: null,
            candidates: [
              {
                id: 'candidate',
                label: 'Old metric',
                status: 'open',
                semantic_revision: 1,
                support_revision: 1,
                supports: 1,
                contradictions: 0,
                value: { description: 'Preserved original definition' },
                applicability: {
                  applicable: false,
                  issues: [{ code: 'superseded', reference: 'root' }],
                },
              },
            ],
          });
        return Response.json({ items: [], next: null });
      }),
    );
    try {
      await i18n.changeLanguage(language);
      render(
        <QueryClientProvider client={new QueryClient()}>
          <KnowledgeReviewInbox projectId="p" canEdit />
        </QueryClientProvider>,
      );
      expect(
        await screen.findByText(i18n.t('review:registry.state.superseded')),
      ).toBeInTheDocument();
      await userEvent.click(screen.getByRole('button', { name: /Old metric/ }));
      expect(await screen.findByText(note)).toBeInTheDocument();
      await userEvent.click(screen.getByRole('radio', { name: 'Preserved original definition' }));
      await userEvent.type(
        screen.getByLabelText(i18n.t('review:registry.reason')),
        'The old proposal remains visible',
      );
      expect(screen.getByRole('button', { name: i18n.t('review:registry.adopt') })).toBeDisabled();
    } finally {
      await act(() => i18n.changeLanguage('ko'));
    }
  },
);

test('candidate suggestion explanations follow the language while source words and judgments stay intact', async () => {
  const item = {
    id: 'root',
    question: 'Activity definition',
    target: 'Activity',
    revision: 1,
    state: 'open',
    candidates: 1,
  };
  const candidate = {
    id: 'candidate',
    label: 'Activity',
    status: 'open',
    semantic_revision: 1,
    support_revision: 1,
    supports: 1,
    contradictions: 0,
    case_revision: 1,
    value: { description: 'Source definition of activity' },
  };
  const reasons = [
    '적용 범위가 다릅니다. 같은 정의로 합치지 않습니다.',
    '같은 대상과 범위에 다른 정의가 있습니다.',
    '표현이 겹치는 후보입니다. 동일성은 확인되지 않았습니다.',
  ];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (raw: string) => {
      const path = new URL(raw, 'http://localhost').pathname;
      if (path.endsWith('/cases')) return Response.json({ items: [item], next: null });
      if (path.endsWith('/cases/root'))
        return Response.json({ case: item, candidates: [candidate], next: null });
      if (path.endsWith('/suggestions'))
        return Response.json({
          items: reasons.map((reason, index) => ({
            other_candidate_id: `other-${index}`,
            other: { ...candidate, id: `other-${index}`, label: `Alternative ${index}` },
            reasons: [reason, '공통 표현: active_count, 고객', 'Source diagnostic: 별도 범위'],
            comparison_basis: 'basis',
            judgment: {
              relation: 'related',
              reason: '담당자가 남긴 판단',
              revision: 1,
              basis: 'basis',
            },
          })),
        });
      return Response.json({ items: [], next: null });
    }),
  );
  const { container } = render(
    <QueryClientProvider client={new QueryClient()}>
      <KnowledgeReviewInbox projectId="p" canEdit />
    </QueryClientProvider>,
  );
  await userEvent.click(await screen.findByRole('button', { name: /Activity/ }));
  await userEvent.click(await screen.findByRole('radio', { name: candidate.value.description }));
  await screen.findAllByText(/공통 표현: active_count, 고객/);
  try {
    for (const [language, expected] of [
      [
        'en',
        [
          'The scopes differ; these definitions are not merged.',
          'Different definitions exist for the same subject and scope.',
          'The wording overlaps, but equivalence has not been established.',
          'Shared wording: active_count, 고객',
        ],
      ],
      [
        'ja',
        [
          '適用範囲が異なるため、同じ定義として統合しません。',
          '同じ対象と範囲に異なる定義があります。',
          '表現は重なりますが、同一性は確認されていません。',
          '共通の表現：active_count, 고객',
        ],
      ],
    ] as const) {
      await act(() => i18n.changeLanguage(language));
      for (const text of expected) expect(container).toHaveTextContent(text);
      expect(container).toHaveTextContent('Source diagnostic: 별도 범위');
      expect(container).toHaveTextContent('담당자가 남긴 판단');
      for (const reason of reasons) expect(container).not.toHaveTextContent(reason);
    }
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});

test.each(
  (['page', 'filter'] as const).flatMap((action) =>
    (['different', 'empty', 'error'] as const).map((result) => ({ action, result })),
  ),
)(
  'keeps the selected review through $action loading and a $result list',
  async ({ action, result }) => {
    const item = {
      id: 'root',
      question: 'Employment definition',
      target: 'Employment',
      revision: 1,
      state: 'open',
      candidates: 1,
    };
    const candidate = {
      id: 'candidate',
      label: 'Employment',
      status: 'open',
      semantic_revision: 1,
      support_revision: 1,
      supports: 1,
      contradictions: 0,
      case_revision: 1,
      value: { description: 'Person works for organization' },
    };
    let finish: ((response: Response) => void) | undefined;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (raw: string) => {
        const url = new URL(raw, 'http://localhost');
        if (url.pathname.endsWith('/cases')) {
          if (
            url.searchParams.get('after') ||
            url.searchParams.get('include_resolved') === 'true'
          ) {
            return new Promise<Response>((resolve) => {
              finish = resolve;
            });
          }
          return Response.json({ items: [item], next: 'second-page' });
        }
        if (url.pathname.endsWith('/cases/root')) {
          return Response.json({ case: item, candidates: [candidate], next: null });
        }
        return Response.json({ items: [], next: null });
      }),
    );
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <KnowledgeReviewInbox projectId="p" canEdit />
      </QueryClientProvider>,
    );
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /Employment/ }));
    await user.click(await screen.findByRole('radio', { name: candidate.value.description }));
    const reason = screen.getByLabelText('판단 이유');
    await user.type(reason, '원천 정의와 담당자 확인 후 선택');
    if (action === 'page') {
      await user.click(
        within(screen.getByRole('navigation', { name: '검토 항목' })).getByRole('button', {
          name: '다음 판단',
        }),
      );
    } else {
      await user.click(screen.getByLabelText('처리한 판단도 보기'));
    }
    await waitFor(() => expect(finish).toBeDefined());
    const unchanged = () => {
      expect(screen.getByLabelText('판단 이유')).toBe(reason);
      expect(reason).toHaveValue('원천 정의와 담당자 확인 후 선택');
      expect(screen.getByRole('radio', { name: candidate.value.description })).toBeChecked();
    };
    unchanged();
    finish!(
      result === 'error'
        ? Response.json({ detail: 'List failed' }, { status: 500 })
        : Response.json({
            items: result === 'empty' ? [] : [{ ...item, id: 'other', target: 'Other' }],
            next: null,
          }),
    );
    if (result === 'error') await screen.findByRole('alert');
    else if (result === 'different') await screen.findByRole('button', { name: /Other/ });
    else await screen.findByText('새로 판단할 항목이 없습니다.');
    unchanged();
  },
);

function setup(canEdit = true) {
  const sent: { selected: { id: string; support_revision: number; case_revision: number }[] }[] =
    [];
  let revision = 1;
  const candidate = {
    id: 'r',
    label: 'Employment',
    status: 'open',
    semantic_revision: 1,
    support_revision: 3,
    supports: 3,
    contradictions: 0,
    case_revision: 1,
    value: { description: 'Person works for organization' },
    requires: [{ target: 'person', case_id: 'dependency' }],
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (raw: string, init?: RequestInit) => {
      const url = new URL(raw, 'http://localhost');
      if (url.pathname.endsWith('/decisions')) {
        const body = JSON.parse(String(init?.body));
        sent.push(body);
        revision += 1;
        candidate.status = body.action === 'reject' ? 'rejected' : 'open';
        candidate.case_revision = revision;
        return Response.json({ id: 'decision', state: 'applied', action: body.action });
      }
      if (url.pathname.endsWith('/cases'))
        return Response.json({
          items: [
            {
              id: 'root',
              question: 'Employment definition',
              revision,
              state: 'open',
              candidates: 1,
            },
          ],
          next: null,
        });
      if (url.pathname.endsWith('/cases/root'))
        return Response.json({
          case: {
            id: 'root',
            question: 'Employment definition',
            revision,
            state: 'open',
            candidates: 1,
          },
          candidates: [candidate],
          next: null,
        });
      if (url.pathname.endsWith('/cases/dependency'))
        return Response.json({
          case: { id: 'dependency', revision: 4 },
          candidates: [
            {
              id: 'person',
              label: 'Person',
              status: 'open',
              semantic_revision: 2,
              support_revision: 7,
              supports: 7,
              contradictions: 0,
              case_revision: 4,
              value: { description: 'A human being' },
            },
          ],
          next: null,
        });
      return Response.json({ items: [], next: null });
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <KnowledgeReviewInbox projectId="p" canEdit={canEdit} />
    </QueryClientProvider>,
  );
  return {
    sent,
    client,
    change: () => {
      revision = 2;
    },
  };
}

test('excludes selected prerequisites when rejecting the root alternative', async () => {
  const { sent } = setup();
  await userEvent.click(await screen.findByRole('button', { name: /Employment definition/ }));
  await userEvent.click(await screen.findByRole('radio', { name: /Person works/ }));
  await userEvent.type(screen.getByLabelText('판단 이유'), '업무 담당자 확인');
  expect(screen.getByRole('button', { name: '선택한 정의 검토' })).toBeDisabled();
  await userEvent.click(await screen.findByRole('radio', { name: 'A human being' }));
  expect(screen.getByRole('button', { name: '선택한 정의 검토' })).toBeEnabled();
  await userEvent.click(
    screen.getByRole('button', { name: '프로젝트 공통 기준으로 채택하지 않음' }),
  );
  await waitUntil(() => sent.length === 1);
  expect(sent[0].selected).toEqual([
    { id: 'r', semantic_revision: 1, support_revision: 3, case_revision: 1 },
  ]);
});

test('one filled button leads a definition case, and every other action stays within reach', async () => {
  setup();
  await userEvent.click(await screen.findByRole('button', { name: /Employment definition/ }));
  const detail = await screen.findByRole('article', { name: '판단 상세' });
  await within(detail).findByRole('radio', { name: /Person works/ });
  const buttons = within(detail).getAllByRole('button');
  expect(
    buttons
      .filter((button) => button.classList.contains('button-primary'))
      .map((button) => button.textContent),
  ).toEqual(['선택한 정의 검토']);
  expect(buttons.map((button) => button.textContent)).toEqual(
    expect.arrayContaining([
      '원문 근거',
      '프로젝트 공통 기준으로 채택하지 않음',
      '별개로 유지',
      '보류',
      '다시 검토',
    ]),
  );
});

test('blocks stale choices when another alternative arrives', async () => {
  const { change, client } = setup();
  await userEvent.click(await screen.findByRole('button', { name: /Employment definition/ }));
  await userEvent.click(await screen.findByRole('radio', { name: /Person works/ }));
  await userEvent.type(screen.getByLabelText('판단 이유'), '선택');
  change();
  await client.invalidateQueries({ queryKey: keys.review.case('p', 'root') });
  expect(await screen.findByText(/검토한 뒤 정의나 반례가 바뀌었습니다/)).toBeInTheDocument();
  expect(
    screen.getByRole('button', { name: '프로젝트 공통 기준으로 채택하지 않음' }),
  ).toBeDisabled();
});

test('viewers cannot select or prepare a definition', async () => {
  setup(false);
  await userEvent.click(await screen.findByRole('button', { name: /Employment definition/ }));
  expect(await screen.findByRole('radio', { name: /Person works/ })).toBeDisabled();
  expect(screen.queryByRole('button', { name: '선택한 정의 검토' })).not.toBeInTheDocument();
});

test('own rejection clears selection so it can be selected again for reopening', async () => {
  const { sent } = setup();
  await userEvent.click(await screen.findByRole('button', { name: /Employment definition/ }));
  await userEvent.click(await screen.findByRole('radio', { name: /Person works/ }));
  await userEvent.type(screen.getByLabelText('판단 이유'), '검토 결과 제외');
  await userEvent.click(
    screen.getByRole('button', { name: '프로젝트 공통 기준으로 채택하지 않음' }),
  );
  await waitUntil(() => sent.length === 1);
  const radio = screen.getByRole('radio', { name: /Person works/ });
  expect(radio).not.toBeChecked();
  await userEvent.click(radio);
  expect(screen.getByRole('button', { name: '다시 검토' })).toBeEnabled();
  await userEvent.click(screen.getByRole('button', { name: '다시 검토' }));
  await waitUntil(() => sent.length === 2);
  expect(sent[1]).toMatchObject({ revision: 2, action: 'reopen' });
});

test('real impact view sends only publication and evaluation receipt fields', async () => {
  const sent: unknown[] = [];
  let prepared = false;
  const candidate = {
    id: 'term',
    label: 'Active',
    status: 'open',
    semantic_revision: 1,
    support_revision: 1,
    case_revision: 1,
    supports: 1,
    contradictions: 0,
    value: { meaning: 'Paid in seven days' },
  };
  const decision = { id: 'decision', state: 'prepared', action: 'adopt' };
  const impact = {
    base_version: 1,
    impact_token: 'impact-proof',
    reached: [],
    reached_total: 0,
    questions_read: 1,
    confirmed_read: 1,
    counts: { same: 1, changes: 0, breaks: 0, mends: 0 },
    differing: [],
    safe: true,
    results_compared: 1,
    results_unchecked: 0,
    conflicts: [],
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (raw: string, init?: RequestInit) => {
      const path = new URL(raw, 'http://localhost').pathname;
      if (path.endsWith('/evaluations/latest'))
        return Response.json({
          id: 'evaluation',
          revision: 7,
          status: 'completed',
          summary: { regressed: 0, changed: 0, unverified: 0, failed: 0, passed: 1, total: 1 },
        });
      if (path.endsWith('/knowledge/impact')) return Response.json(impact);
      if (path.endsWith('/decisions/decision/impact'))
        return Response.json({ ...impact, summary: 'Checked', changes: [] });
      if (path.endsWith('/apply')) {
        sent.push(JSON.parse(String(init?.body)));
        return Response.json({ ...decision, state: 'applied' });
      }
      if (path.endsWith('/decisions')) {
        prepared = true;
        return Response.json(decision);
      }
      const item = {
        id: 'case',
        question: 'Active definition',
        revision: 1,
        candidates: 1,
        state: prepared ? 'prepared' : 'open',
        current_decision: prepared ? 'decision' : '',
      };
      if (path.endsWith('/cases')) return Response.json({ items: [item], next: null });
      if (path.endsWith('/cases/case'))
        return Response.json({
          case: item,
          candidates: [candidate],
          next: null,
          decision: prepared ? decision : null,
        });
      return Response.json({ items: [], next: null });
    }),
  );
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <KnowledgeReviewInbox projectId="p" canEdit />
    </QueryClientProvider>,
  );
  await userEvent.click(await screen.findByRole('button', { name: /Active definition/ }));
  await userEvent.click(await screen.findByRole('radio', { name: 'Paid in seven days' }));
  await userEvent.type(screen.getByLabelText('판단 이유'), '확인했습니다');
  await userEvent.click(screen.getByRole('button', { name: '선택한 정의 검토' }));
  const confirm = await screen.findByRole('button', { name: '확인한 변경 반영' });
  // Decided: applying it is now the step that leads.
  expect(confirm).toHaveClass('button-primary');
  expect(screen.getByRole('button', { name: '선택한 정의 검토' })).not.toHaveClass(
    'button-primary',
  );
  await waitUntil(() => !(confirm as HTMLButtonElement).disabled);
  await userEvent.click(confirm);
  await waitUntil(() => sent.length === 1);
  expect(sent[0]).toEqual({
    base_version: 1,
    impact_token: 'impact-proof',
    evaluation_id: 'evaluation',
    evaluation_revision: 7,
    acknowledge_unverified: false,
  });
});
