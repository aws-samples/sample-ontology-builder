import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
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
  expect(screen.getByText('0 / 2개 준비됨')).toBeInTheDocument();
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

test('new questions and changed offers preserve unrelated drafts but invalidate review', async () => {
  const { user, props, rerender } = setup();
  await chooseBoth(user);
  const added = question('동부');
  rerender(<ClarificationGroup {...props} questions={[south, north, added]} />);
  expect(screen.getByRole('tab', { name: added.question })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect(screen.getByText('2 / 3개 준비됨')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '답변 제출하고 계속' })).toBeNull();
  await user.click(screen.getByRole('radio', { name: /^일반 비품/ }));
  await user.click(screen.getByRole('tab', { name: '검토' }));
  const changed = { ...south, answer: { ...south.answer!, knowledge_version: 13 } };
  rerender(<ClarificationGroup {...props} questions={[changed, north, added]} />);
  expect(screen.getByRole('tab', { name: south.question })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect(screen.getByText('2 / 3개 준비됨')).toBeInTheDocument();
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
  expect(screen.getByText('2 / 2개 준비됨')).toBeInTheDocument();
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
  expect(screen.getAllByRole('status').at(-1)!).toHaveTextContent('반영됨');
  expect(screen.queryByRole('button', { name: '답변 제출하고 계속' })).toBeNull();
  // The batch turn can finish with a per-item error after HTTP intake succeeded.
  rerender(<ClarificationGroup {...props} questions={[accepted, north]} />);
  expect(screen.getByRole('alert')).toHaveTextContent('아직 반영되지 않은');
  expect(screen.getByText('1 / 1개 준비됨')).toBeInTheDocument();
  await user.click(screen.getByRole('tab', { name: '검토' }));
  await user.click(screen.getByRole('button', { name: '답변 제출하고 계속' }));
  expect(props.onReply).toHaveBeenCalledExactlyOnceWith(north.id, { option: 1, remember: false });
  expect(props.onReplyBatch).toHaveBeenCalledOnce();
  rerender(
    <ClarificationGroup {...props} questions={[accepted, { ...north, status: 'clarified' }]} />,
  );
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
