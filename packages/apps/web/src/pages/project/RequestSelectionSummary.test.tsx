import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test } from 'vitest';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer, Question, ScopeSelection } from '../../lib/questions';
import { RequestSelectionSummary, type SubmittedSelection } from './RequestSelectionSummary';
import { clarificationOffer } from './clarification-batch';

const scope: ScopeSelection = {
  id: 'original-scope',
  max_selected: 3,
  parts: [
    { index: 2, question: '공통 기기 원장의 기록과 상태' },
    { index: 7, question: 'B 서비스 단말의 기록과 상태' },
    { index: 9, question: 'A 서비스 단말의 기록과 상태' },
  ],
};

function question(id: string, fields: Partial<Question> = {}): Question {
  return {
    id,
    conversation_id: 'conversation',
    question: '공통 기기 원장과 서비스의 기록을 확인합니다.',
    asked_at: '2026-11-01T00:00:00Z',
    finished_at: null,
    status: 'running',
    answer: null,
    error: '',
    term_answer: null,
    knowledge_added: null,
    ...fields,
  };
}

function original(id = 'original', fields: Partial<Question> = {}): Question {
  return question(id, {
    status: 'clarified',
    answer: {
      question: '',
      status: 'needs_clarification',
      spec: null,
      sql: '',
      columns: [],
      rows: [],
      notes: [],
      message: '',
      clarification: { kind: 'choice', term: '', question: '', options: [] },
      scope_selection: scope,
      knowledge_version: 1,
      elapsed_ms: {},
      scanned_bytes: 0,
    } satisfies Answer,
    ...fields,
  });
}

function receipt(id = 'reply', fields: Partial<Question> = {}): Question {
  return question(id, {
    asked_at: '2026-11-01T00:01:00Z',
    term_answer: {
      question_id: 'original',
      option: null,
      text: null,
      scope_selection_id: scope.id,
      selected_parts: [9, 2],
    },
    ...fields,
  });
}

const initial = [original(), receipt()];
const ids = initial.map((item) => item.id);
const draw = (questions = initial, requestIds: readonly string[] = ids) => (
  <RequestSelectionSummary questions={questions} requestIds={requestIds} />
);

function savedEntries(container: HTMLElement) {
  const entries = container.querySelector<HTMLElement>('.request-selection-entries');
  expect(entries).not.toBeNull();
  return within(entries!);
}

function selectedTarget(container: HTMLElement, number: number) {
  const target = container.querySelector<HTMLElement>(
    `.request-selection-targets > .request-selection-target[data-target-number="${number}"]`,
  );
  expect(target).not.toBeNull();
  return target!;
}

test('saved selected questions stay in source order while work changes and after remount', () => {
  const { container, rerender, unmount } = render(draw());
  expect(screen.getByText('선택한 조회 대상 2개')).toBeVisible();
  expect(container.querySelector('details')).toHaveAttribute('open');
  expect(screen.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
    scope.parts[0].question,
    scope.parts[2].question,
  ]);
  expect(screen.queryByText(scope.parts[1].question)).not.toBeInTheDocument();
  expect(screen.queryByRole('button')).not.toBeInTheDocument();
  expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  const completed = [original(), receipt('reply', { status: 'answered' })];
  rerender(draw(completed));
  expect(screen.getAllByRole('listitem')).toHaveLength(2);
  unmount();
  render(draw(completed));
  expect(screen.getByText(scope.parts[0].question)).toBeVisible();
  expect(screen.getByText(scope.parts[2].question)).toBeVisible();
});

test('a manually folded summary stays folded across data polling', async () => {
  const user = userEvent.setup();
  const { container, rerender } = render(draw());
  await user.click(screen.getByText('선택한 조회 대상 2개'));
  expect(container.querySelector('details')).not.toHaveAttribute('open');
  rerender(draw([original(), receipt('reply', { status: 'answered' })]));
  expect(container.querySelector('details')).not.toHaveAttribute('open');
});

test('each nested selection remains recorded once despite duplicate wrapper and worker receipts', () => {
  const nestedScope: ScopeSelection = {
    id: 'nested-scope',
    max_selected: 2,
    parts: [
      { index: 1, question: 'A 서비스 EU 단말' },
      { index: 4, question: 'A 서비스 US 단말' },
    ],
  };
  const nested = original('nested', {
    parent_id: 'reply',
    asked_at: '2026-11-01T00:02:00Z',
    answer: { ...original().answer!, scope_selection: nestedScope },
  });
  const child = receipt('nested-reply', {
    asked_at: '2026-11-01T00:03:00Z',
    term_answer: {
      question_id: nested.id,
      option: null,
      text: null,
      scope_selection_id: nestedScope.id,
      selected_parts: [1, 4],
    },
  });
  const questions = [child, nested, receipt('worker'), receipt(), original()];
  const { container } = render(
    draw(
      questions,
      questions.map((item) => item.id),
    ),
  );
  const saved = savedEntries(container);
  expect(saved.getAllByRole('list', { hidden: true })).toHaveLength(2);
  expect(saved.getAllByRole('listitem', { hidden: true })).toHaveLength(4);
  expect(saved.getByText('A 서비스 EU 단말')).toBeInTheDocument();
  expect(saved.getByText('A 서비스 US 단말')).toBeInTheDocument();
  expect(saved.getByText(scope.parts[0].question)).toBeInTheDocument();
  expect(saved.getByText(scope.parts[2].question)).toBeInTheDocument();
});

test('later submitted scopes remain visible even without ancestry metadata', () => {
  const later = original('later', {
    asked_at: '2026-11-01T00:02:00Z',
    answer: {
      ...original().answer!,
      scope_selection: {
        id: 'later-scope',
        max_selected: 1,
        parts: [{ index: 1, question: '나중에 고른 세부 조회' }],
      },
    },
  });
  const laterReply = receipt('later-reply', {
    term_answer: {
      ...receipt().term_answer!,
      question_id: later.id,
      scope_selection_id: 'later-scope',
      selected_parts: [1],
    },
  });
  const questions = [laterReply, later, ...initial];
  const { container } = render(
    draw(
      questions,
      questions.map((item) => item.id),
    ),
  );
  expect(within(selectedTarget(container, 1)).getByText(scope.parts[0].question)).toBeVisible();
  const saved = savedEntries(container);
  expect(saved.getByText('나중에 고른 세부 조회')).toBeInTheDocument();
  expect(
    within(container.querySelector<HTMLElement>('.request-selection-unassigned')!).getByText(
      '나중에 고른 세부 조회',
    ),
  ).toBeVisible();
});

test.each([
  ['no receipt', [original()], ids],
  ['source outside request', initial, ['reply']],
  ['receipt outside request', initial, ['original']],
  ['other conversation', [original(), receipt('reply', { conversation_id: 'other' })], ids],
  ['hidden source', [original('original', { withheld: 'access.narrowed' }), receipt()], ids],
  ['hidden receipt', [original(), receipt('reply', { withheld: 'access.narrowed' })], ids],
  ['cancelled source', [original('original', { cancel_requested: true }), receipt()], ids],
  ['cancelled receipt', [original(), receipt('reply', { cancel_requested: true })], ids],
  ['ended cancellation', [original(), receipt('reply', { status: 'cancelled' })], ids],
] as const)('does not disclose a selection with %s', (_, questions, requestIds) => {
  const { container } = render(draw([...questions], requestIds));
  expect(container).toBeEmptyDOMElement();
});

test.each<[string, Partial<NonNullable<Question['term_answer']>>]>([
  ['a different scope', { scope_selection_id: 'different' }],
  ['an unknown part', { selected_parts: [2, 99] }],
  ['a repeated part', { selected_parts: [2, 2] }],
  ['a fractional part', { selected_parts: [2.5] }],
  ['no selected parts', { selected_parts: [] }],
  ['no saved scope', { scope_selection_id: undefined }],
  ['no saved indexes', { selected_parts: undefined }],
])('rejects a saved receipt with %s', (_, fields) => {
  const changed = receipt('reply', {
    term_answer: { ...receipt().term_answer!, ...fields },
  });
  const { container } = render(draw([original(), changed]));
  expect(container).toBeEmptyDOMElement();
});

test('rejects selections exceeding the saved limit', () => {
  const source = original('original', {
    answer: {
      ...original().answer!,
      scope_selection: { ...scope, max_selected: 1 },
    },
  });
  const { container } = render(draw([source, receipt()]));
  expect(container).toBeEmptyDOMElement();
});

test('an older unrelated request cannot replace the current selection', () => {
  const old = original('old', {
    asked_at: '2026-10-31T00:00:00Z',
    answer: {
      ...original().answer!,
      scope_selection: {
        id: 'old-scope',
        max_selected: 1,
        parts: [{ index: 0, question: '이전 요청의 질문' }],
      },
    },
  });
  const oldReply = receipt('old-reply', {
    term_answer: {
      ...receipt().term_answer!,
      question_id: old.id,
      scope_selection_id: 'old-scope',
      selected_parts: [0],
    },
  });
  render(draw([old, oldReply, ...initial]));
  expect(screen.queryByText('이전 요청의 질문')).not.toBeInTheDocument();
  expect(within(screen.getByRole('list')).getAllByRole('listitem')).toHaveLength(2);
});

test('a withheld ancestor of the source hides its submitted selection', () => {
  const questions = [
    question('root', { withheld: 'access.narrowed' }),
    question('owner', { agent_turn_id: 'root' }),
    original('original', { parent_id: 'owner' }),
    receipt(),
  ];
  const { container } = render(
    draw(
      questions,
      questions.map((item) => item.id),
    ),
  );
  expect(container).toBeEmptyDOMElement();
});

test('a cancelled ancestor of the receipt hides an otherwise readable selection', () => {
  const questions = [
    question('root', { status: 'cancelled' }),
    question('relay', {
      term_answer: { question_id: 'root', option: null, text: null },
    }),
    original(),
    receipt('reply', { agent_turn_id: 'relay' }),
  ];
  const { container } = render(
    draw(
      questions,
      questions.map((item) => item.id),
    ),
  );
  expect(container).toBeEmptyDOMElement();
});

function answerSource(id = 'company'): Question {
  return original(id, {
    asked_at: '2026-11-01T00:02:00Z',
    parent_id: 'reply',
    question: `${id}에 적용할 범위`,
    answer: {
      ...original().answer!,
      scope_selection: null,
      clarification: {
        kind: 'choice',
        term: '조회 범위',
        question: '조회할 회사 범위를 선택해 주세요.',
        options: [
          { label: '우리 회사 기준', description: '', meaning: '', refers: [] },
          {
            label: '전체 고객사 기준',
            description: '',
            meaning: '',
            refers: [],
          },
        ],
      },
    },
  });
}

test('second-stage options and later free text persist with the first selection through refresh', () => {
  const company = answerSource();
  const own = answerSource('custom');
  const companyReply = question('company-reply', {
    asked_at: '2026-11-01T00:03:00Z',
    term_answer: { question_id: company.id, option: 0, text: null },
  });
  const textReply = question('text-reply', {
    asked_at: '2026-11-01T00:04:00Z',
    term_answer: {
      question_id: own.id,
      option: null,
      text: ' 승인된 단말만\n활성 상태 기준 ',
    },
  });
  const questions = [...initial, company, companyReply, own, textReply];
  const props = { questions, requestIds: questions.map((item) => item.id) };
  const { container, rerender, unmount } = render(<RequestSelectionSummary {...props} />);
  const panel = container.querySelector('details');
  expect(container.querySelector('.request-selection-summary > summary')).toHaveTextContent(
    '선택한 조회 대상 2개',
  );
  expect(within(selectedTarget(container, 1)).getByText(scope.parts[0].question)).toBeVisible();
  expect(savedEntries(container).getByText('우리 회사 기준')).toBeInTheDocument();
  expect(savedEntries(container).getByText('승인된 단말만 활성 상태 기준')).toBeInTheDocument();
  expect(container.querySelectorAll('.request-selection-entry')).toHaveLength(3);
  rerender(<RequestSelectionSummary {...props} questions={[...questions]} />);
  expect(container.querySelector('details')).toBe(panel);
  unmount();
  const remounted = render(<RequestSelectionSummary {...props} />);
  expect(savedEntries(remounted.container).getByText('우리 회사 기준')).toBeInTheDocument();
  expect(
    savedEntries(remounted.container).getByText('승인된 단말만 활성 상태 기준'),
  ).toBeInTheDocument();
});

test('submitted choices stay visible before acknowledgement and merge with their saved receipt', () => {
  const company = answerSource();
  const questions = [...initial, company];
  const submitted: SubmittedSelection[] = [
    {
      questionId: company.id,
      conversationId: company.conversation_id,
      reply: { option: 1 },
      submittedAt: '2026-11-01T00:03:00Z',
      signature: clarificationOffer(company)!.signature,
    },
  ];
  const { container, rerender } = render(
    <RequestSelectionSummary questions={questions} requestIds={questions.map((q) => q.id)} />,
  );
  expect(screen.queryByText('전체 고객사 기준')).not.toBeInTheDocument();
  expect(container.querySelectorAll('.request-selection-entry')).toHaveLength(1);
  rerender(
    <RequestSelectionSummary
      questions={questions}
      requestIds={questions.map((q) => q.id)}
      submitted={submitted}
    />,
  );
  expect(savedEntries(container).getByText('전체 고객사 기준')).toBeInTheDocument();
  expect(container.querySelectorAll('.request-selection-entry')).toHaveLength(2);
  const saved = question('company-reply', {
    term_answer: { question_id: company.id, option: 1, text: null },
  });
  rerender(
    <RequestSelectionSummary
      questions={[...questions, saved]}
      requestIds={[...questions.map((q) => q.id), saved.id]}
      submitted={submitted}
    />,
  );
  expect(savedEntries(container).getAllByText('전체 고객사 기준')).toHaveLength(1);
  expect(container.querySelectorAll('.request-selection-entry')).toHaveLength(2);
});

test('a changed offer never reinterprets a locally submitted option', () => {
  const company = answerSource();
  const submitted: SubmittedSelection[] = [
    {
      questionId: company.id,
      conversationId: company.conversation_id,
      reply: { option: 0 },
      submittedAt: '2026-11-01T00:03:00Z',
      signature: clarificationOffer(company)!.signature,
    },
  ];
  const changed = {
    ...company,
    answer: { ...company.answer!, knowledge_version: 2 },
  };
  const { container } = render(
    <RequestSelectionSummary
      questions={[changed]}
      requestIds={[changed.id]}
      submitted={submitted}
    />,
  );
  expect(container).toBeEmptyDOMElement();
});

test.each([
  { option: 8, text: null },
  { option: -1, text: null },
  { option: 0.5, text: null },
  { option: null, text: '  ' },
  { option: 0, text: 'Another value' },
  { option: 0, text: null, scope_selection_id: 'wrong' },
])('invalid answer receipts are not shown: %j', (reply) => {
  const company = answerSource();
  const saved = question('company-reply', {
    term_answer: { question_id: company.id, ...reply },
  });
  const { container } = render(draw([company, saved], [company.id, saved.id]));
  expect(container).toBeEmptyDOMElement();
});

test('a newer reply replaces the selection for that source without deleting earlier stages', () => {
  const later = receipt('retry', {
    asked_at: '2026-11-01T00:04:00Z',
    term_answer: { ...receipt().term_answer!, selected_parts: [7] },
  });
  const questions = [...initial, later];
  render(
    draw(
      questions,
      questions.map((q) => q.id),
    ),
  );
  expect(screen.getAllByRole('listitem')).toHaveLength(1);
  expect(screen.getByText(scope.parts[1].question)).toBeVisible();
  expect(screen.queryByText(scope.parts[0].question)).toBeNull();
});

test('a newer saved answer wins over an older in-memory submission', () => {
  const company = answerSource();
  const submitted: SubmittedSelection[] = [
    {
      questionId: company.id,
      conversationId: company.conversation_id,
      reply: { option: 0 },
      submittedAt: '2026-11-01T00:03:00Z',
      signature: clarificationOffer(company)!.signature,
    },
  ];
  const saved = question('later-reply', {
    asked_at: '2026-11-01T00:04:00Z',
    term_answer: { question_id: company.id, option: 1, text: null },
  });
  render(
    <RequestSelectionSummary
      questions={[company, saved]}
      requestIds={[company.id, saved.id]}
      submitted={submitted}
    />,
  );
  expect(screen.getByText('전체 고객사 기준')).toBeVisible();
  expect(screen.queryByText('우리 회사 기준')).toBeNull();
});

test.each(['withheld', 'cancelled'] as const)(
  'in-memory selections do not bypass a %s receipt',
  (kind) => {
    const company = answerSource();
    const submitted: SubmittedSelection[] = [
      {
        questionId: company.id,
        conversationId: company.conversation_id,
        reply: { option: 0 },
        submittedAt: '2026-11-01T00:03:00Z',
        signature: clarificationOffer(company)!.signature,
      },
    ];
    const saved = question('hidden-reply', {
      ...(kind === 'withheld' ? { withheld: 'access.narrowed' } : { status: 'cancelled' }),
      term_answer: { question_id: company.id, option: 0, text: null },
    });
    const { container } = render(
      <RequestSelectionSummary
        questions={[company, saved]}
        requestIds={[company.id, saved.id]}
        submitted={submitted}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  },
);

test('unsubmitted confirmations leave the previously submitted history unchanged', () => {
  const company = {
    ...answerSource(),
    status: 'needs_clarification' as const,
    question: scope.parts[2].question,
  };
  const { container, rerender } = render(draw());
  const panel = container.querySelector('details');
  const previousHistory = container.innerHTML;
  const questions = [...initial, company];
  rerender(
    draw(
      questions,
      questions.map((item) => item.id),
    ),
  );
  expect(container.querySelector('details')).toBe(panel);
  expect(container.innerHTML).toBe(previousHistory);
  expect(screen.queryByText('우리 회사 기준')).not.toBeInTheDocument();
  expect(screen.queryByText('전체 고객사 기준')).not.toBeInTheDocument();
  expect(screen.queryByText('현재 선택한 내용')).not.toBeInTheDocument();
  expect(screen.queryByText('제출 전')).not.toBeInTheDocument();
  expect(container.querySelector('[data-selection-id="company"]')).toBeNull();

  // Polling an unanswered confirmation must not turn its offered choices into history.
  rerender(
    draw(
      [...questions],
      questions.map((item) => item.id),
    ),
  );
  expect(container.innerHTML).toBe(previousHistory);
});

test('submitted free text appears once with its target reference before and after acknowledgement', () => {
  const company = {
    ...answerSource(),
    status: 'needs_clarification' as const,
    question: scope.parts[2].question,
  };
  const questions = [...initial, company];
  const props = { questions, requestIds: questions.map((item) => item.id) };
  const longChoice =
    '전체 고객사를 대상으로 조회하되 승인된 단말만 포함합니다.\n' +
    'EU와 US 리전의 업로드 이력을 함께 확인합니다.\n' +
    '상태를 확인할 수 없는 기록은 별도로 표시해 주세요.';
  const submitted: SubmittedSelection[] = [
    {
      questionId: company.id,
      conversationId: company.conversation_id,
      signature: clarificationOffer(company)!.signature,
      reply: { text: longChoice },
      submittedAt: '2026-11-01T00:03:00Z',
    },
  ];
  const { container, rerender } = render(<RequestSelectionSummary {...props} />);
  expect(container.querySelector('[data-selection-id="company"]')).toBeNull();
  expect(container.querySelector('.request-selection-value')).toBeNull();

  rerender(<RequestSelectionSummary {...props} submitted={submitted} />);
  expect(container.querySelectorAll('.request-selection-entry')).toHaveLength(2);
  expect(savedEntries(container).getAllByText(longChoice.replace(/\s+/g, ' '))).toHaveLength(1);
  expect(savedEntries(container).getByText(longChoice.replace(/\s+/g, ' '))).toBeInTheDocument();
  expect(
    container.querySelector('[data-selection-id="company"] .request-selection-subject'),
  ).toHaveTextContent(company.question);
  expect(savedEntries(container).getAllByText(scope.parts[2].question)).toHaveLength(2);
  expect(screen.queryByText('제출 전')).not.toBeInTheDocument();

  const saved = question('company-reply', {
    asked_at: '2026-11-01T00:03:01Z',
    term_answer: { question_id: company.id, option: null, text: longChoice },
  });
  const acknowledged = [...initial, { ...company, status: 'clarified' as const }, saved];
  rerender(
    <RequestSelectionSummary
      questions={acknowledged}
      requestIds={acknowledged.map((item) => item.id)}
      submitted={submitted}
    />,
  );
  expect(container.querySelectorAll('.request-selection-entry')).toHaveLength(2);
  expect(savedEntries(container).getAllByText(longChoice.replace(/\s+/g, ' '))).toHaveLength(1);
  expect(savedEntries(container).getByText(longChoice.replace(/\s+/g, ' '))).toBeInTheDocument();
  expect(
    container.querySelector('[data-selection-id="company"] .request-selection-subject'),
  ).toHaveTextContent(company.question);
});

test('later choices name their own subject while staying grouped under the selected target', () => {
  const company = {
    ...answerSource('company'),
    question: scope.parts[2].question,
  };
  const companyReply = question('company-reply', {
    term_answer: { question_id: company.id, option: 0, text: null },
  });
  const status = {
    ...answerSource('status'),
    question: '선택한 리전의 상태 조건',
    parent_id: company.id,
  };
  const statusReply = question('status-reply', {
    term_answer: {
      question_id: status.id,
      option: null,
      text: '승인 상태만 포함',
    },
  });
  const questions = [...initial, company, companyReply, status, statusReply];
  const { container } = render(
    draw(
      questions,
      questions.map((item) => item.id),
    ),
  );
  expect(savedEntries(container).getByText('선택한 조회 대상 2개')).toBeInTheDocument();
  expect(savedEntries(container).getAllByText(scope.parts[2].question)).toHaveLength(2);
  expect(
    container.querySelector('[data-selection-id="company"] .request-selection-subject'),
  ).toHaveTextContent(company.question);
  expect(
    container.querySelector('[data-selection-id="status"] .request-selection-subject'),
  ).toHaveTextContent(status.question);
  const target = within(selectedTarget(container, 2));
  expect(target.getByText('우리 회사 기준')).toBeVisible();
  expect(target.getByText('승인 상태만 포함')).toBeVisible();
});

test('an ambiguous branch keeps its full subject instead of guessing the selected question', () => {
  const ledger = question('ledger-parent', {
    question: scope.parts[0].question,
  });
  const service = question('service-parent', {
    question: scope.parts[2].question,
  });
  const source = {
    ...answerSource('ambiguous'),
    question: '공통으로 선택할 별도 범위',
    parent_id: ledger.id,
    agent_turn_id: service.id,
  };
  const reply = question('ambiguous-reply', {
    term_answer: { question_id: source.id, option: 1, text: null },
  });
  const questions = [...initial, ledger, service, source, reply];
  const { container } = render(
    draw(
      questions,
      questions.map((item) => item.id),
    ),
  );
  expect(
    container.querySelector('[data-selection-id="ambiguous"] .request-selection-subject'),
  ).toHaveTextContent(source.question);
  expect(savedEntries(container).getByText('전체 고객사 기준')).toBeInTheDocument();
  const unassigned = within(container.querySelector<HTMLElement>('.request-selection-unassigned')!);
  expect(unassigned.getByText(source.question)).toBeVisible();
  expect(unassigned.getByText('전체 고객사 기준')).toBeVisible();
});

test('memoized selection responds to changed request membership and newly withheld source', () => {
  const questions = [original(), receipt()];
  const { container, rerender } = render(draw(questions));
  expect(screen.getByText(scope.parts[0].question)).toBeVisible();
  rerender(draw([...questions], ['original']));
  expect(container).toBeEmptyDOMElement();
  rerender(draw([...questions], [...ids]));
  expect(screen.getByText(scope.parts[0].question)).toBeVisible();
  rerender(draw([{ ...questions[0], withheld: 'access.narrowed' }, questions[1]], [...ids]));
  expect(container).toBeEmptyDOMElement();
});

test('memoized selection replaces labels when the readable catalog changes', () => {
  const id = 'table_' + 'b'.repeat(32);
  const source = original();
  const scoped = {
    ...source,
    answer: {
      ...source.answer!,
      scope_selection: {
        ...scope,
        parts: [{ index: 2, question: `${id} records` }],
      },
    },
  };
  const accepted = receipt('reply', {
    term_answer: { ...receipt().term_answer!, selected_parts: [2] },
  });
  const questions = [scoped, accepted];
  const snapshot = {
    tables: [
      {
        id,
        name: 'devices',
        database: 'demo',
        label: 'Old source label',
        i18n: {},
        columns: [],
      },
    ],
  } as unknown as KnowledgeSnapshot;
  const { rerender } = render(
    <RequestSelectionSummary questions={questions} requestIds={ids} snapshot={snapshot} />,
  );
  expect(screen.getByText('Old source label records')).toBeVisible();
  rerender(
    <RequestSelectionSummary
      questions={[...questions]}
      requestIds={[...ids]}
      snapshot={{
        ...snapshot,
        tables: [{ ...snapshot.tables[0], label: 'New source label' }],
      }}
    />,
  );
  expect(screen.getByText('New source label records')).toBeVisible();
  expect(screen.queryByText('Old source label records')).toBeNull();
});

function regionalSelections({
  usOption = 1,
  usClarification,
}: {
  usOption?: number;
  usClarification?: NonNullable<Answer['clarification']>;
} = {}) {
  const rootReply = receipt('reply', {
    term_answer: { ...receipt().term_answer!, selected_parts: [2, 7, 9] },
  });
  const ledger = { ...answerSource('ledger'), question: scope.parts[0].question };
  const ledgerReply = question('ledger-reply', {
    asked_at: '2026-11-01T00:03:00Z',
    term_answer: { question_id: ledger.id, option: 1, text: null },
  });
  const regions: ScopeSelection = {
    id: 'service-regions',
    max_selected: 2,
    parts: [
      { index: 0, question: 'B 서비스 단말 (EU)' },
      { index: 1, question: 'B 서비스 단말 (US)' },
    ],
  };
  const service = original('service', {
    parent_id: rootReply.id,
    asked_at: '2026-11-01T00:02:00Z',
    question: scope.parts[1].question,
    answer: { ...original().answer!, scope_selection: regions },
  });
  const regionsReply = receipt('regions-reply', {
    asked_at: '2026-11-01T00:03:00Z',
    term_answer: {
      question_id: service.id,
      option: null,
      text: null,
      scope_selection_id: regions.id,
      selected_parts: [0, 1],
    },
  });
  const eu = {
    ...answerSource('eu-company'),
    question: regions.parts[0].question,
    parent_id: regionsReply.id,
    asked_at: '2026-11-01T00:04:00Z',
  };
  const us = {
    ...answerSource('us-company'),
    question: regions.parts[1].question,
    parent_id: regionsReply.id,
    asked_at: '2026-11-01T00:04:00Z',
    ...(usClarification
      ? { answer: { ...answerSource().answer!, clarification: usClarification } }
      : {}),
  };
  const euReply = question('eu-reply', {
    asked_at: '2026-11-01T00:05:00Z',
    term_answer: { question_id: eu.id, option: 1, text: null },
  });
  const usReply = question('us-reply', {
    asked_at: '2026-11-01T00:05:00Z',
    term_answer: { question_id: us.id, option: usOption, text: null },
  });
  return {
    questions: [
      original(),
      rootReply,
      ledger,
      ledgerReply,
      service,
      regionsReply,
      eu,
      euReply,
      us,
      usReply,
    ],
    regions,
  };
}

test('submitted stages show three stable target summaries with complete history folded', async () => {
  const user = userEvent.setup();
  const { questions, regions } = regionalSelections();
  const { container } = render(
    draw(
      questions,
      questions.map((entry) => entry.id),
    ),
  );
  expect(
    container.querySelectorAll('.request-selection-targets > .request-selection-target'),
  ).toHaveLength(3);
  scope.parts.forEach((part, index) => {
    expect(within(selectedTarget(container, index + 1)).getAllByText(part.question)).toHaveLength(
      1,
    );
    expect(within(selectedTarget(container, index + 1)).getByText(part.question)).toBeVisible();
  });
  const history = container.querySelector<HTMLDetailsElement>('.request-selection-history');
  expect(history).not.toHaveAttribute('open');
  expect(history).toHaveTextContent('선택 이력');
  savedEntries(container)
    .getAllByText(regions.parts[0].question)
    .forEach((element) => {
      expect(element).not.toBeVisible();
    });
  const target = selectedTarget(container, 2);
  const values = target.querySelector<HTMLElement>('.request-selection-values')!;
  expect(within(values).getAllByRole('listitem')).toHaveLength(1);
  expect(within(values).getByText('전체 고객사 기준')).toBeVisible();
  const selectedScopes = target.querySelector<HTMLDetailsElement>('.request-selection-scopes');
  expect(selectedScopes).not.toBeNull();
  expect(selectedScopes).not.toHaveAttribute('open');
  expect(selectedScopes!.querySelector('summary')).toHaveTextContent('2');
  await user.click(within(selectedScopes!).getByText(/2/));
  expect(within(selectedScopes!).getByText(regions.parts[0].question)).toBeVisible();
  expect(within(selectedScopes!).getByText(regions.parts[1].question)).toBeVisible();
  await user.click(within(history!).getByText('선택 이력'));
  expect(history).toHaveAttribute('open');
  expect(savedEntries(container).getAllByText('전체 고객사 기준')).toHaveLength(3);
  savedEntries(container)
    .getAllByText(regions.parts[0].question)
    .forEach((element) => {
      expect(element).toBeVisible();
    });
});

test('different regional choices stay separate and retain their branch context', () => {
  const { questions, regions } = regionalSelections({ usOption: 0 });
  const { container } = render(
    draw(
      questions,
      questions.map((entry) => entry.id),
    ),
  );
  const values = selectedTarget(container, 2).querySelector<HTMLElement>(
    '.request-selection-values',
  )!;
  const conditions = [...values.querySelectorAll(':scope > li')];
  expect(conditions).toHaveLength(2);
  const allCompanies = conditions.find((entry) => entry.textContent?.includes('전체 고객사 기준'))!;
  const ownCompany = conditions.find((entry) => entry.textContent?.includes('우리 회사 기준'))!;
  expect(allCompanies).toHaveTextContent(regions.parts[0].question);
  expect(ownCompany).toHaveTextContent(regions.parts[1].question);
});

test('identical visible labels from different clarification offers are not merged', () => {
  const clarification = answerSource().answer!.clarification!;
  const { questions, regions } = regionalSelections({
    usClarification: {
      ...clarification,
      term: '기기 소유 범위',
      question: '소유할 회사를 골라 주세요.',
    },
  });
  const { container } = render(
    draw(
      questions,
      questions.map((entry) => entry.id),
    ),
  );
  const values = selectedTarget(container, 2).querySelector<HTMLElement>(
    '.request-selection-values',
  )!;
  expect(values.querySelectorAll(':scope > li')).toHaveLength(2);
  expect(within(values).getAllByText('전체 고객사 기준')).toHaveLength(2);
  expect(values).toHaveTextContent(regions.parts[0].question);
  expect(values).toHaveTextContent(regions.parts[1].question);
});

test('identically named options in one offer retain their distinct submitted indexes', () => {
  const clarification = answerSource().answer!.clarification!;
  const sameLabelOffer = {
    ...clarification,
    options: clarification.options.map((option) => ({ ...option, label: '전체 고객사 기준' })),
  };
  const { questions } = regionalSelections({ usOption: 0, usClarification: sameLabelOffer });
  const eu = questions.find((entry) => entry.id === 'eu-company')!;
  eu.answer = { ...eu.answer!, clarification: sameLabelOffer };
  const { container } = render(
    draw(
      questions,
      questions.map((entry) => entry.id),
    ),
  );
  const values = selectedTarget(container, 2).querySelector<HTMLElement>(
    '.request-selection-values',
  )!;
  expect(values.querySelectorAll(':scope > li')).toHaveLength(2);
  expect(within(values).getAllByText('전체 고객사 기준')).toHaveLength(2);
});

test('expanded selection history names each regional target and preserves its full question', async () => {
  const user = userEvent.setup();
  const { questions, regions } = regionalSelections();
  const snapshot = {
    tables: regions.parts.map((part, index) => ({
      id: `table_${String(index + 1).repeat(32)}`,
      name: `service_devices_${index}`,
      label: part.question,
      columns: [],
    })),
  } as unknown as KnowledgeSnapshot;
  const { container } = render(
    <RequestSelectionSummary
      questions={questions}
      requestIds={questions.map((entry) => entry.id)}
      snapshot={snapshot}
    />,
  );
  const history = container.querySelector<HTMLDetailsElement>('.request-selection-history')!;
  await user.click(within(history).getByText('선택 이력'));
  for (const [id, text] of [
    ['eu-company', regions.parts[0].question],
    ['us-company', regions.parts[1].question],
  ]) {
    const subject = history.querySelector<HTMLElement>(
      `[data-selection-id="${id}"] .request-selection-subject`,
    )!;
    expect(subject).toBeVisible();
    expect(subject).toHaveTextContent(text);
    expect(subject).toHaveAttribute('title', text);
  }
  expect(within(history).queryByText(/^대상 \d+$/)).not.toBeInTheDocument();
});
