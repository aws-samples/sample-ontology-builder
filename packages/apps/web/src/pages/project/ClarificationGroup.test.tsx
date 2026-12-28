import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { expect, test, vi } from 'vitest';
import { sending, type Question, type ScopeSelection } from '../../lib/questions';
import { ClarificationGroup } from './ClarificationGroup';

function question(id: string, scope?: ScopeSelection): Question {
  return {
    ...sending(`${id} 구매 현황의 집계 기준을 확인합니다.`, 'c'),
    id,
    status: 'needs_clarification',
    answer: {
      question: '',
      status: 'needs_clarification',
      spec: null,
      sql: '',
      columns: [],
      rows: [],
      notes: [],
      message: '',
      knowledge_version: 12,
      elapsed_ms: {},
      scanned_bytes: 0,
      clarification: {
        kind: 'choice',
        term: '구매 유형',
        question: `${id} 구매 유형을 고르세요.`,
        options: [
          { label: '일반 비품', description: '비품 구매', meaning: '', refers: [] },
          { label: '업무용 장비', description: '장비 구매', meaning: '', refers: [] },
        ],
      },
      ...(scope ? { scope_selection: scope } : {}),
    },
  };
}
const south = question('남부');
const north = question('북부');
function setup(questions = [south, north]) {
  const props = {
    questions,
    canReply: true,
    busy: false,
    failed: false,
    onReply: vi.fn(),
    onReplyBatch: vi.fn(),
  };
  return { ...render(<ClarificationGroup {...props} />), props, user: userEvent.setup() };
}
async function chooseBoth(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole('radio', { name: /^일반 비품/ }));
  await user.click(screen.getByRole('tab', { name: north.question }));
  await user.click(screen.getByRole('radio', { name: /^업무용 장비/ }));
  await user.click(screen.getByRole('tab', { name: '검토' }));
}

test('independent choices submit exact snapshots once, only after final review', async () => {
  const { user, props } = setup();
  expect(screen.getByText('선택 완료 0 / 2')).toBeInTheDocument();
  expect(
    screen.getByText('조회 조건을 고른 뒤 검토·제출하면 조회를 이어갑니다.'),
  ).toBeInTheDocument();
  expect(screen.getAllByRole('radio').some((input) => (input as HTMLInputElement).checked)).toBe(
    false,
  );
  await user.click(screen.getByRole('tab', { name: '검토' }));
  expect(screen.getByRole('button', { name: '답변 제출하고 계속' })).toBeDisabled();
  await user.click(screen.getByRole('tab', { name: south.question }));
  await chooseBoth(user);
  expect(props.onReplyBatch).not.toHaveBeenCalled();
  await user.dblClick(screen.getByRole('button', { name: '답변 제출하고 계속' }));
  expect(props.onReply).not.toHaveBeenCalled();
  expect(props.onReplyBatch).toHaveBeenCalledExactlyOnceWith(
    [south, north].map((q, index) => ({
      question_id: q.id,
      knowledge_version: 12,
      clarification: q.answer!.clarification,
      scope_selection: null,
      reply: { option: index, remember: false },
    })),
  );
  await user.click(screen.getByRole('button', { name: '선택 기록' }));
  expect(screen.getAllByRole('status').at(-1)!).toHaveTextContent('답변 반영 중');
});

test('scope selection is an independent checklist, and term learning remains opt-in', async () => {
  const scope = question('범위', {
    id: 'a'.repeat(64),
    max_selected: 1,
    parts: [
      { index: 2, question: '신규 요청 건수' },
      { index: 8, question: '완료된 요청 건수' },
    ],
  });
  const term = {
    ...north,
    answer: {
      ...north.answer!,
      clarification: { ...north.answer!.clarification!, kind: 'term' as const },
    },
  };
  const { props, user } = setup([scope, term]);
  expect(screen.getAllByRole('tablist')).toHaveLength(1);
  await user.click(screen.getByRole('checkbox', { name: '완료된 요청 건수' }));
  expect(screen.getByRole('checkbox', { name: '신규 요청 건수' })).toBeDisabled();
  await user.click(screen.getByRole('tab', { name: north.question }));
  await user.click(screen.getByRole('radio', { name: /^일반 비품/ }));
  await user.click(screen.getByRole('checkbox', { name: /지식에 기억하기/ }));
  await user.click(screen.getByRole('tab', { name: '검토' }));
  await user.click(screen.getByRole('button', { name: '답변 제출하고 계속' }));
  expect(props.onReplyBatch.mock.calls[0][0].map((item: { reply: unknown }) => item.reply)).toEqual(
    [
      { scope_selection_id: 'a'.repeat(64), selected_parts: [8] },
      { option: 0, remember: true },
    ],
  );
});

test("a number for each value Knoria proposed is this analysis's assumption: never kept", async () => {
  const proposing = question('등급');
  proposing.answer!.clarification = {
    kind: 'term',
    reads_as: 'mapping',
    term: '평균 등급 점수',
    question: '등급마다 몇 점으로 셀까요?',
    options: [{ label: "'A' → 4, 'B' → 3", description: '', meaning: '', refers: [] }],
  };
  const { user, props } = setup([proposing, north]);
  expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  expect(screen.getByRole('tabpanel')).toHaveTextContent('이번 분석의 가정');
  await user.click(screen.getByRole('radio', { name: /^'A' → 4/ }));
  await user.click(screen.getByRole('tab', { name: north.question }));
  await user.click(screen.getByRole('radio', { name: /^업무용 장비/ }));
  await user.click(screen.getByRole('tab', { name: '검토' }));
  await user.click(screen.getByRole('button', { name: '답변 제출하고 계속' }));
  expect(props.onReplyBatch.mock.calls[0][0].map((item: { reply: unknown }) => item.reply)).toEqual(
    [
      { option: 0, remember: false },
      { option: 1, remember: false },
    ],
  );
});

test('a question with nothing to choose shows the field for its answer at once', async () => {
  const open = question('지수');
  open.answer!.clarification = {
    kind: 'term',
    reads_as: 'computed',
    term: '위험 지수',
    question: '"위험 지수"는 어떻게 계산하나요?',
    options: [],
  };
  const { user } = setup([open, north]);
  expect(screen.queryByRole('radio')).not.toBeInTheDocument();
  const words = screen.getByRole('textbox', { name: '위험 지수의 뜻' });
  expect(words).toHaveAttribute('placeholder', expect.stringContaining('뜻을 문장으로'));
  await user.type(words, '연체일 합계');
  expect(screen.getByText('선택 완료 1 / 2')).toBeInTheDocument();
});

test('new questions and changed offers preserve unrelated drafts but invalidate review', async () => {
  const { user, props, rerender } = setup();
  await chooseBoth(user);
  const added = question('동부');
  rerender(<ClarificationGroup {...props} questions={[south, north, added]} />);
  expect(screen.getByRole('tab', { name: added.question })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect(screen.getByText('선택 완료 2 / 3')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '답변 제출하고 계속' })).toBeNull();
  await user.click(screen.getByRole('radio', { name: /^일반 비품/ }));
  await user.click(screen.getByRole('tab', { name: '검토' }));
  const changed = { ...south, answer: { ...south.answer!, knowledge_version: 13 } };
  rerender(<ClarificationGroup {...props} questions={[changed, north, added]} />);
  expect(screen.getByRole('tab', { name: south.question })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect(screen.getByText('선택 완료 2 / 3')).toBeInTheDocument();
  await user.click(screen.getByRole('tab', { name: north.question }));
  expect(screen.getByRole('radio', { name: /^업무용 장비/ })).toBeChecked();
  expect(props.onReplyBatch).not.toHaveBeenCalled();
});

test('failed intake keeps drafts for a reviewed retry', async () => {
  const { user, props, rerender } = setup();
  await chooseBoth(user);
  await user.click(screen.getByRole('button', { name: '답변 제출하고 계속' }));
  rerender(<ClarificationGroup {...props} failed />);
  expect(screen.getByRole('alert')).toHaveTextContent('선택은 유지');
  expect(screen.getByText('선택 완료 2 / 2')).toBeInTheDocument();
  await user.click(screen.getByRole('tab', { name: '검토' }));
  await user.click(screen.getByRole('button', { name: '답변 제출하고 계속' }));
  expect(props.onReplyBatch).toHaveBeenCalledTimes(2);
  expect(props.onReplyBatch.mock.calls[1][0]).toEqual(props.onReplyBatch.mock.calls[0][0]);
});

test('sequential acknowledgements stay grouped and unaccepted dispatch retries only the remaining child', async () => {
  const { user, props, rerender } = setup();
  await chooseBoth(user);
  await user.click(screen.getByRole('button', { name: '답변 제출하고 계속' }));
  rerender(<ClarificationGroup {...props} busy />);
  const accepted = { ...south, status: 'clarified' as const };
  rerender(<ClarificationGroup {...props} questions={[accepted, north]} busy />);
  await user.click(screen.getByRole('button', { name: '선택 기록' }));
  expect(screen.getAllByRole('status').at(-1)!).toHaveTextContent('반영됨');
  expect(screen.queryByRole('button', { name: '답변 제출하고 계속' })).toBeNull();
  // The batch turn can finish with a per-item error after HTTP intake succeeded.
  rerender(<ClarificationGroup {...props} questions={[accepted, north]} />);
  expect(screen.getByRole('alert')).toHaveTextContent('아직 반영되지 않은');
  expect(screen.getByText('선택 완료 1 / 1')).toBeInTheDocument();
  await user.click(screen.getByRole('tab', { name: '검토' }));
  await user.click(screen.getByRole('button', { name: '답변 제출하고 계속' }));
  expect(props.onReply).toHaveBeenCalledExactlyOnceWith(north.id, { option: 1, remember: false });
  expect(props.onReplyBatch).toHaveBeenCalledOnce();
  rerender(
    <ClarificationGroup {...props} questions={[accepted, { ...north, status: 'clarified' }]} />,
  );
  await user.click(screen.getByRole('button', { name: '선택 기록' }));
  expect(screen.getAllByRole('status').at(-1)!).toHaveTextContent('선택한 답변을 반영했습니다.');
  expect(screen.queryByText('답변 반영 중…')).toBeNull();
});

test('keyboard selections and newlines never submit before the final button', async () => {
  const { user, props } = setup();
  screen.getByRole('tab', { name: south.question }).focus();
  await user.keyboard('{ArrowRight}');
  expect(screen.getByRole('tab', { name: north.question })).toHaveFocus();
  await user.click(screen.getByRole('radio', { name: '직접 입력' }));
  const text = screen.getByRole('textbox');
  await user.type(text, '두 줄의 설명{Enter}계속 작성');
  expect(text).toHaveValue('두 줄의 설명\n계속 작성');
  expect(props.onReplyBatch).not.toHaveBeenCalled();
  expect(props.onReply).not.toHaveBeenCalled();
});

test.each([{ busy: true }, { canReply: false }])(
  'the global agent lock disables choices and final submission: %j',
  async (overrides) => {
    const { props, rerender, user } = setup();
    await chooseBoth(user);
    rerender(<ClarificationGroup {...props} {...overrides} />);
    expect(screen.getByRole('button', { name: '답변 제출하고 계속' })).toBeDisabled();
    expect(
      screen.getByText(/이전 요청이 끝날 때까지 선택·제출이 잠겨 있습니다/),
    ).toBeInTheDocument();
    expect(screen.queryByText('답변 선택을 기다리고 있습니다.')).not.toBeInTheDocument();
    await user.click(screen.getByRole('tab', { name: south.question }));
    for (const input of within(screen.getByRole('tabpanel')).getAllByRole('radio'))
      expect(input).toBeDisabled();
    expect(props.onReplyBatch).not.toHaveBeenCalled();
  },
);

test('readable group subjects do not rewrite the exact scope snapshot sent to the server', async () => {
  const id = `table_${'a'.repeat(32)}`;
  const raw = `구매 요청(${id})의 요청 상태(state)를 확인합니다.`;
  const scoped = question('범위', {
    id: 'c'.repeat(64),
    max_selected: 1,
    parts: [{ index: 2, question: raw }],
  });
  scoped.question = raw;
  const before = JSON.stringify(scoped);
  const snapshot = {
    tables: [
      {
        id,
        name: 'requests',
        label: '구매 요청',
        columns: [{ name: 'state', label: '요청 상태' }],
      },
    ],
  } as unknown as import('../../lib/knowledge').KnowledgeSnapshot;
  const props = {
    questions: [scoped, north],
    snapshot,
    canReply: true,
    busy: false,
    onReply: vi.fn(),
    onReplyBatch: vi.fn(),
  };
  const user = userEvent.setup();
  render(<ClarificationGroup {...props} />);
  expect(
    screen.getByRole('tab', { name: '구매 요청의 요청 상태를 확인합니다.' }),
  ).toBeInTheDocument();
  expect(
    screen.getByRole('checkbox', { name: '구매 요청의 요청 상태를 확인합니다.' }),
  ).toBeChecked();
  await user.click(screen.getByRole('tab', { name: north.question }));
  await user.click(screen.getByRole('radio', { name: /^일반 비품/ }));
  await user.click(screen.getByRole('tab', { name: '검토' }));
  await user.click(screen.getByRole('button', { name: '답변 제출하고 계속' }));
  expect(props.onReplyBatch).toHaveBeenCalledOnce();
  expect(props.onReplyBatch.mock.calls[0][0][0].scope_selection.parts[0].question).toBe(raw);
  expect(JSON.stringify(scoped)).toBe(before);
});

test('new sibling offers keep the active item and its unsubmitted choice in place', async () => {
  const { user, props, rerender } = setup();
  await user.click(screen.getByRole('radio', { name: /^일반 비품/ }));
  await user.click(screen.getByRole('tab', { name: north.question }));
  await user.click(screen.getByRole('radio', { name: /^업무용 장비/ }));
  const added = question('동부');
  rerender(<ClarificationGroup {...props} questions={[south, north, added]} />);
  expect(screen.getByRole('tab', { name: north.question })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect(screen.getByRole('heading', { name: north.question })).toBeInTheDocument();
  expect(screen.getByRole('radio', { name: /^업무용 장비/ })).toBeChecked();
  expect(screen.getByText('선택 완료 2 / 3')).toBeInTheDocument();
  expect(props.onReply).not.toHaveBeenCalled();
  expect(props.onReplyBatch).not.toHaveBeenCalled();
});

test('four long questions use short numbered tabs with their full accessible subjects', async () => {
  const questions = ['북부', '남부', '동부', '서부'].map((name) => ({
    ...question(name),
    question: `같은 긴 설명으로 시작하는 구매 요청의 여러 조건을 확인합니다. ${name}의 적용 기준은 무엇인가요?`,
  }));
  const { user, props } = setup(questions);
  expect(screen.getAllByRole('tab')).toHaveLength(5);
  for (const [index, item] of questions.entries()) {
    const tab = screen.getByRole('tab', { name: item.question });
    expect(within(tab).getByText(`항목 ${index + 1}`)).toBeInTheDocument();
    expect(within(tab).getByTitle(item.question)).toHaveAttribute('data-question-id', item.id);
  }
  await user.click(screen.getByRole('radio', { name: /^일반 비품/ }));
  expect(screen.getByText('선택 완료 1 / 4')).toBeInTheDocument();
  await user.click(screen.getByRole('tab', { name: '검토' }));
  expect(
    screen.getByRole('button', {
      name: (name) => name.includes(questions[0].question),
    }),
  ).toHaveTextContent('선택 완료');
  expect(screen.getByRole('button', { name: '답변 제출하고 계속' })).toBeDisabled();
  expect(props.onReplyBatch).not.toHaveBeenCalled();
});

test('untouched choices start at the first displayed item as asynchronous offers arrive and reorder', () => {
  const east = question('동부');
  const { props, rerender } = setup([north, east]);
  expect(screen.getByRole('tab', { name: north.question })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  rerender(<ClarificationGroup {...props} questions={[south, east, north]} />);
  expect(screen.getByRole('tab', { name: south.question })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect(screen.getByRole('heading', { name: south.question })).toBeInTheDocument();
  expect(screen.getByText('선택 완료 0 / 3')).toBeInTheDocument();
  expect(props.onReply).not.toHaveBeenCalled();
  expect(props.onReplyBatch).not.toHaveBeenCalled();
});

test('explicitly visiting a tab keeps that item through later arrivals even before choosing an answer', async () => {
  const east = question('동부');
  const { user, props, rerender } = setup([south, north]);
  await user.click(screen.getByRole('tab', { name: north.question }));
  rerender(<ClarificationGroup {...props} questions={[east, south, north]} />);
  expect(screen.getByRole('tab', { name: north.question })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect(screen.getByRole('heading', { name: north.question })).toBeInTheDocument();
  expect(screen.getByText('선택 완료 0 / 3')).toBeInTheDocument();
  expect(props.onReply).not.toHaveBeenCalled();
  expect(props.onReplyBatch).not.toHaveBeenCalled();
});

test('editing an answer keeps its tab when earlier items arrive', async () => {
  const { user, props, rerender } = setup([north]);
  await user.click(screen.getByRole('radio', { name: '직접 입력' }));
  await user.type(screen.getByRole('textbox'), '작성 중인 답변');
  rerender(<ClarificationGroup {...props} questions={[south, north]} />);
  expect(screen.getByRole('tab', { name: north.question })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect(screen.getByRole('textbox')).toHaveValue('작성 중인 답변');
  expect(props.onReply).not.toHaveBeenCalled();
  expect(props.onReplyBatch).not.toHaveBeenCalled();
});

function LocatedGroup(props: Parameters<typeof ClarificationGroup>[0]) {
  const [choiceHost, setChoiceHost] = useState<HTMLDivElement | null>(null);
  return (
    <>
      <ClarificationGroup
        {...props}
        choiceHost={choiceHost}
        historyId="located-group"
        historyLabel="Submitted purchase choices"
      />
      <div data-testid="current-choices" ref={setChoiceHost} />
    </>
  );
}

test('submitted choices move into history immediately and failed partial intake restores their drafts', async () => {
  const props = {
    questions: [south, north],
    canReply: true,
    busy: false,
    failed: false,
    onReply: vi.fn(),
    onReplyBatch: vi.fn(),
  };
  const user = userEvent.setup();
  const { container, rerender } = render(<LocatedGroup {...props} />);
  const choices = screen.getByTestId('current-choices');
  expect(within(choices).getByRole('region', { name: '확인할 사항' })).toBeVisible();
  expect(container.querySelector('[data-kind="selection"]')).toBeNull();
  await chooseBoth(user);
  await user.click(screen.getByRole('button', { name: '답변 제출하고 계속' }));

  expect(choices).toBeEmptyDOMElement();
  const record = container.querySelector('[data-record-id="located-group"]')!;
  const trigger = within(record as HTMLElement).getByRole('button', { name: '선택 기록' });
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  expect(screen.queryByRole('region', { name: '답변 제출됨' })).toBeNull();
  await user.click(trigger);
  const dialog = screen.getByRole('dialog', { name: '선택 기록' });
  expect(dialog).toHaveTextContent('Submitted purchase choices');
  expect(dialog.querySelector('.clarification-group')).toHaveAttribute('aria-label', '답변 제출됨');
  expect(dialog.querySelector('.clarification-group-submitted')).toHaveTextContent('답변 반영 중');
  expect(dialog.querySelector('input, textarea')).toBeNull();
  expect(props.onReplyBatch).toHaveBeenCalledOnce();

  const accepted = { ...south, status: 'clarified' as const };
  rerender(<LocatedGroup {...props} questions={[accepted, north]} busy />);
  expect(choices).toBeEmptyDOMElement();
  expect(container.querySelector('[data-record-id="located-group"]')).toBe(record);
  expect(dialog.querySelectorAll('.clarification-group-submitted small')[0]).toHaveTextContent(
    '반영됨',
  );
  expect(dialog.querySelectorAll('.clarification-group-submitted small')[1]).toHaveTextContent(
    '답변 반영 중',
  );

  rerender(<LocatedGroup {...props} questions={[accepted, north]} failed />);
  expect(container.querySelector('[data-kind="selection"]')).toBeNull();
  expect(within(choices).getByRole('region', { name: '확인할 사항' })).toBeVisible();
  expect(within(choices).getByRole('alert')).toHaveTextContent('선택은 유지');
  expect(within(choices).getByText('선택 완료 1 / 1')).toBeVisible();
  await user.click(within(choices).getByRole('tab', { name: north.question }));
  expect(within(choices).getByRole('radio', { name: /^업무용 장비/ })).toBeChecked();
  await user.click(within(choices).getByRole('tab', { name: '검토' }));
  await user.click(within(choices).getByRole('button', { name: '답변 제출하고 계속' }));
  expect(props.onReply).toHaveBeenCalledExactlyOnceWith(north.id, {
    option: 1,
    remember: false,
  });
  expect(props.onReplyBatch).toHaveBeenCalledOnce();
  expect(choices).toBeEmptyDOMElement();
  expect(container.querySelectorAll('[data-record-id="located-group"]')).toHaveLength(1);
});

test('groups containing only scope questions name the current task before becoming a submitted receipt', async () => {
  const scopes = [south, north].map((item, index) =>
    question(item.id, {
      id: String(index + 1).repeat(64),
      max_selected: 1,
      parts: [{ index, question: `${item.id} 조회 항목` }],
    }),
  );
  const { user, props } = setup(scopes);
  expect(screen.getByText('선택 2 / 2 · 제출 전')).toBeVisible();
  expect(screen.queryByText('선택 완료 2 / 2')).toBeNull();
  expect(props.onReply).not.toHaveBeenCalled();
  expect(props.onReplyBatch).not.toHaveBeenCalled();
  expect(screen.getByRole('region', { name: '조회할 대상을 확인해 주세요' })).toBeVisible();
  expect(screen.getByRole('heading', { name: '조회할 대상을 확인해 주세요' })).toBeVisible();
  expect(
    screen.getByText(
      '요청하신 내용을 여러 대상으로 나누어 조회하려고 합니다. 각 항목에서 포함할 대상을 확인해 주세요.',
    ),
  ).toBeVisible();
  expect(screen.queryByRole('region', { name: '확인할 사항' })).toBeNull();
  await user.click(screen.getByRole('tab', { name: '검토' }));
  expect(props.onReplyBatch).not.toHaveBeenCalled();
  await user.click(screen.getByRole('button', { name: '선택한 대상 조회' }));
  expect(props.onReplyBatch).toHaveBeenCalledOnce();
  await user.click(screen.getByRole('button', { name: '선택 기록' }));
  expect(screen.getByRole('region', { name: '답변 제출됨' })).toBeVisible();
  expect(screen.getByRole('heading', { name: '답변 제출됨' })).toBeVisible();
});

test('an explicit shared-choice action fills only untouched identical offers and still requires review', async () => {
  const same = {
    ...north,
    answer: { ...north.answer!, clarification: south.answer!.clarification },
  };
  const props = {
    questions: [south, same],
    canReply: true,
    busy: false,
    onReply: vi.fn(),
    onReplyBatch: vi.fn(),
  };
  render(<ClarificationGroup {...props} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole('radio', { name: /^일반 비품/ }));
  await user.click(screen.getByRole('button', { name: '같은 답을 1개 항목에도 적용' }));
  expect(screen.getByText('선택 완료 2 / 2')).toBeVisible();
  expect(props.onReplyBatch).not.toHaveBeenCalled();
  await user.click(screen.getByRole('tab', { name: '검토' }));
  expect(screen.getAllByText('일반 비품', { exact: true })).toHaveLength(2);
  await user.click(screen.getByRole('button', { name: '답변 제출하고 계속' }));
  expect(props.onReplyBatch).toHaveBeenCalledExactlyOnceWith(
    [south, same].map((q) => ({
      question_id: q.id,
      knowledge_version: 12,
      clarification: q.answer!.clarification,
      scope_selection: null,
      reply: { option: 0, remember: false },
    })),
  );
});

test('shared choices never overwrite another selected answer or infer equivalence from matching labels', async () => {
  const same = {
    ...north,
    answer: { ...north.answer!, clarification: south.answer!.clarification },
  };
  const different = question('다른 기준');
  different.answer!.clarification = {
    ...south.answer!.clarification!,
    options: south.answer!.clarification!.options.map((option) => ({
      ...option,
      meaning: 'Different population',
    })),
  };
  const { user } = setup([south, same, different]);
  await user.click(screen.getByRole('tab', { name: same.question }));
  await user.click(screen.getByRole('radio', { name: /^업무용 장비/ }));
  await user.click(screen.getByRole('tab', { name: south.question }));
  await user.click(screen.getByRole('radio', { name: /^일반 비품/ }));
  expect(screen.queryByRole('button', { name: /같은 답을/ })).toBeNull();
  await user.click(screen.getByRole('tab', { name: same.question }));
  expect(screen.getByRole('radio', { name: /^업무용 장비/ })).toBeChecked();
  await user.click(screen.getByRole('tab', { name: different.question }));
  expect(screen.getByRole('radio', { name: /^일반 비품/ })).not.toBeChecked();
});

test.each(['version', 'term', 'text'] as const)(
  'shared choices exclude %s differences',
  async (kind) => {
    const first = {
      ...south,
      answer: { ...south.answer!, clarification: { ...south.answer!.clarification! } },
    };
    const same = {
      ...north,
      answer: { ...north.answer!, clarification: { ...south.answer!.clarification! } },
    };
    if (kind === 'version') same.answer.knowledge_version += 1;
    if (kind === 'term') {
      first.answer.clarification.kind = 'term';
      same.answer.clarification.kind = 'term';
    }
    const { user } = setup([first, same]);
    await user.click(
      screen.getByRole('radio', { name: kind === 'text' ? '직접 입력' : /^일반 비품/ }),
    );
    expect(screen.queryByRole('button', { name: /같은 답을/ })).toBeNull();
  },
);
