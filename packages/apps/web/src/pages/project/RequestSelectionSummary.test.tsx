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

test('saved selected questions stay in source order while work changes and after remount', () => {
  const { container, rerender, unmount } = render(draw());
  expect(screen.getByText('선택한 질문 2개')).toBeVisible();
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
  await user.click(screen.getByText('선택한 질문 2개'));
  expect(container.querySelector('details')).not.toHaveAttribute('open');
  rerender(draw([original(), receipt('reply', { status: 'answered' })]));
  expect(container.querySelector('details')).not.toHaveAttribute('open');
});

test('each nested selection remains visible once despite duplicate wrapper and worker receipts', () => {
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
  render(
    draw(
      questions,
      questions.map((item) => item.id),
    ),
  );
  expect(screen.getAllByRole('list')).toHaveLength(2);
  expect(screen.getAllByRole('listitem')).toHaveLength(4);
  expect(screen.getByText('A 서비스 EU 단말')).toBeVisible();
  expect(screen.getByText('A 서비스 US 단말')).toBeVisible();
  expect(screen.getByText(scope.parts[0].question)).toBeVisible();
  expect(screen.getByText(scope.parts[2].question)).toBeVisible();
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
  render(
    draw(
      questions,
      questions.map((item) => item.id),
    ),
  );
  expect(screen.getByText(scope.parts[0].question)).toBeVisible();
  expect(screen.getByText('나중에 고른 세부 조회')).toBeVisible();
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
  expect(screen.getByText('선택한 내용')).toBeVisible();
  expect(screen.getByText(scope.parts[0].question)).toBeVisible();
  expect(screen.getByText('우리 회사 기준')).toBeVisible();
  expect(screen.getByText('승인된 단말만 활성 상태 기준')).toBeVisible();
  expect(container.querySelectorAll('.request-selection-entry')).toHaveLength(3);
  rerender(<RequestSelectionSummary {...props} questions={[...questions]} />);
  expect(container.querySelector('details')).toBe(panel);
  unmount();
  render(<RequestSelectionSummary {...props} />);
  expect(screen.getByText('우리 회사 기준')).toBeVisible();
  expect(screen.getByText('승인된 단말만 활성 상태 기준')).toBeVisible();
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
    <RequestSelectionSummary
      questions={questions}
      requestIds={questions.map((q) => q.id)}
      submitted={submitted}
    />,
  );
  expect(screen.getByText('전체 고객사 기준')).toBeVisible();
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
  expect(screen.getAllByText('전체 고객사 기준')).toHaveLength(1);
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

test('current choices are shown before review, clearly separate from submitted values', () => {
  const company = { ...answerSource(), status: 'needs_clarification' as const };
  const questions = [...initial, company];
  const requestIds = questions.map((item) => item.id);
  const draft = {
    questionId: company.id,
    conversationId: company.conversation_id,
    signature: clarificationOffer(company)!.signature,
    reply: { option: 0 },
  };
  const { container, rerender } = render(
    <RequestSelectionSummary questions={questions} requestIds={requestIds} drafts={[draft]} />,
  );
  expect(screen.getByText('우리 회사 기준')).toBeVisible();
  expect(screen.getByText('제출 전')).toBeVisible();
  const entry = container.querySelector('[data-selection-id="company"]');
  expect(entry).toHaveAttribute('data-draft');
  rerender(
    <RequestSelectionSummary
      questions={questions}
      requestIds={requestIds}
      drafts={[{ ...draft, reply: { option: 1 } }]}
    />,
  );
  expect(screen.queryByText('우리 회사 기준')).toBeNull();
  expect(screen.getByText('전체 고객사 기준')).toBeVisible();
  rerender(
    <RequestSelectionSummary
      questions={questions}
      requestIds={requestIds}
      submitted={[{ ...draft, reply: { option: 1 }, submittedAt: '2026-11-01T00:03:00Z' }]}
    />,
  );
  expect(screen.getByText('전체 고객사 기준')).toBeVisible();
  expect(screen.queryByText('제출 전')).toBeNull();
  expect(container.querySelector('[data-selection-id="company"]')).toBe(entry);
});

test('later choices refer to the first selected question without repeating its full text', () => {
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
  expect(screen.getByText('선택한 질문 2개')).toBeVisible();
  expect(screen.getAllByText(scope.parts[2].question)).toHaveLength(1);
  expect(
    container.querySelector('[data-selection-id="company"] .request-selection-subject'),
  ).toHaveTextContent('질문 2');
  expect(
    container.querySelector('[data-selection-id="status"] .request-selection-subject'),
  ).toHaveTextContent('질문 2');
  expect(screen.getByText('우리 회사 기준')).toBeVisible();
  expect(screen.getByText('승인 상태만 포함')).toBeVisible();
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
  expect(screen.getByText('전체 고객사 기준')).toBeVisible();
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
