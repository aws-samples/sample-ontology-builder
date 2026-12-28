import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import i18n from '../../i18n';
import { sending } from '../../lib/questions';
import { ConversationProgress } from './ConversationProgress';
import { QuestionComposer } from './QuestionComposer';
import type { ConversationProgress as Progress } from './conversation-progress';

const result = {
  ...sending('One result', 'demo'),
  id: 'result',
  status: 'answered' as const,
};
const choice = {
  ...sending('Scope to choose', 'demo'),
  id: 'choice',
  status: 'needs_clarification' as const,
};
const base: Progress = {
  answered: [result],
  empty: [],
  unconfirmed: [],
  pending: [choice],
  running: [],
  failed: [],
  cancelled: [],
  unavailable: [],
  preparing: false,
};
const settled: Progress = {
  ...base,
  pending: [],
  empty: [{ ...result, id: 'empty' }],
};

test.each([false, true])(
  'a plain question does not show a selection summary (query started: %s)',
  (started) => {
    const { container } = render(
      <ConversationProgress
        onViewAnswer={vi.fn()}
        progress={{
          ...base,
          answered: [],
          pending: [],
          running: started ? [{ ...result, status: 'running' }] : [],
          preparing: !started,
        }}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  },
);

test('one actual choice shows its action without promising a group of results', () => {
  render(<ConversationProgress onViewAnswer={vi.fn()} progress={{ ...base, answered: [] }} />);
  expect(screen.getByRole('status')).toHaveTextContent('선택을 기다리고 있습니다');
  expect(screen.getByRole('button', { name: '선택하기' })).toBeVisible();
  expect(screen.queryByText('모든 항목의 처리가 끝나면 결과를 함께 표시합니다.')).toBeNull();
});

test('the English choice count agrees with the number of pending items', async () => {
  await i18n.changeLanguage('en');
  try {
    const { rerender } = render(<ConversationProgress onViewAnswer={vi.fn()} progress={base} />);
    expect(screen.getByRole('status')).toHaveTextContent('1 needs your choice');
    rerender(
      <ConversationProgress
        onViewAnswer={vi.fn()}
        progress={{ ...base, pending: [choice, { ...choice, id: 'second-choice' }] }}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent('2 need your choice');
  } finally {
    await i18n.changeLanguage('ko');
  }
});

test('waiting choices withhold completed results and have no working animation', () => {
  const { container } = render(<ConversationProgress onViewAnswer={vi.fn()} progress={base} />);
  expect(screen.getByRole('status')).toHaveTextContent('선택을 기다리고 있습니다');
  expect(screen.getByRole('status')).toHaveTextContent('처리 종료 1개 · 선택 필요 1개');
  expect(screen.getByRole('status')).toHaveTextContent(
    '모든 항목의 처리가 끝나면 결과를 함께 표시합니다.',
  );
  expect(screen.queryByRole('button', { name: '결과 보기' })).toBeNull();
  expect(container.querySelector('.conversation-progress-dot')).toBeNull();
});

test('navigation activates only the saved question tab and never a submit action', async () => {
  const activate = vi.fn();
  const submit = vi.fn();
  const user = userEvent.setup();
  const renderThread = (progress: Progress) => (
    <section className="question-main">
      <div className="question-thread">
        <div className="clarification-group">
          <button type="button" role="tab" onClick={activate}>
            <span data-question-id="choice">Scope</span>
          </button>
          <button type="button" onClick={submit}>
            Submit
          </button>
        </div>
        <div data-question-id="result">Result</div>
      </div>
      <QuestionComposer
        arriving={false}
        ready
        answering={false}
        followUp
        text="Unsent follow-up"
        onText={vi.fn()}
        onSend={submit}
        error={null}
        models={[]}
        model={undefined}
        onChooseModel={vi.fn()}
        stoppable={undefined}
        stopping={false}
        onStop={vi.fn()}
        status={<ConversationProgress onViewAnswer={vi.fn()} progress={progress} />}
      />
    </section>
  );
  const { container, rerender } = render(renderThread(base));
  const group = container.querySelector<HTMLElement>('.clarification-group')!;
  const thread = container.querySelector<HTMLElement>('.question-thread')!;
  thread.scrollTo = vi.fn();
  const card = container.querySelector<HTMLElement>('[data-question-id="result"]')!;
  expect(container.querySelector('.question-composer > .conversation-progress')).not.toBeNull();
  group.scrollIntoView = vi.fn();
  card.scrollIntoView = vi.fn();
  await user.click(screen.getByRole('button', { name: '선택하기' }));
  expect(activate).toHaveBeenCalledOnce();
  expect(thread.scrollTo).toHaveBeenCalledOnce();
  expect(group.scrollIntoView).not.toHaveBeenCalled();
  expect(screen.getByRole('tab')).toHaveFocus();
  expect(screen.queryByRole('button', { name: '결과 보기' })).toBeNull();
  rerender(renderThread(settled));
  await user.click(screen.getByRole('button', { name: '결과 보기' }));
  expect(thread.scrollTo).toHaveBeenCalledTimes(2);
  expect(card.scrollIntoView).not.toHaveBeenCalled();
  expect(card).toHaveFocus();
  expect(screen.getByRole('textbox')).toHaveValue('Unsent follow-up');
  expect(submit).not.toHaveBeenCalled();
});

test('choosing goes to a question back where it is answered, not to the place its answer will have', async () => {
  const user = userEvent.setup();
  const { container } = render(
    <section className="question-main">
      <div className="question-thread">
        <div className="answer-slot" data-question-id="choice" />
        <div className="conversation-choices">
          <div className="clarify" data-question-id="choice">
            Which scope?
          </div>
        </div>
      </div>
      <ConversationProgress onViewAnswer={vi.fn()} progress={base} />
    </section>,
  );
  const thread = container.querySelector<HTMLElement>('.question-thread')!;
  thread.scrollTo = vi.fn();
  await user.click(screen.getByRole('button', { name: '선택하기' }));
  expect(thread.scrollTo).toHaveBeenCalledOnce();
  expect(container.querySelector('.clarify')).toHaveFocus();
});

test('choosing starts at the first displayed pending tab when saved questions arrive out of order', async () => {
  const first = { ...choice, id: 'first', question: 'First scope' };
  const second = { ...choice, id: 'second', question: 'Second scope' };
  const last = { ...choice, id: 'last', question: 'Last scope' };
  const activateFirst = vi.fn();
  const activateSecond = vi.fn();
  const activateLast = vi.fn();
  const activateCompleted = vi.fn();
  const submit = vi.fn();
  const user = userEvent.setup();
  const { container } = render(
    <section className="question-main">
      <div className="question-thread">
        <div className="clarification-group">
          <button type="button" role="tab" onClick={activateCompleted}>
            <span data-question-id="completed">Completed scope</span>
          </button>
          <button type="button" role="tab" onClick={activateFirst}>
            <span data-question-id={first.id}>{first.question}</span>
          </button>
          <button type="button" role="tab" onClick={activateSecond}>
            <span data-question-id={second.id}>{second.question}</span>
          </button>
          <button type="button" role="tab" onClick={activateLast}>
            <span data-question-id={last.id}>{last.question}</span>
          </button>
          <button type="button" onClick={submit}>
            Submit
          </button>
        </div>
      </div>
      <ConversationProgress
        onViewAnswer={vi.fn()}
        progress={{ ...base, answered: [], pending: [last, second, first] }}
      />
    </section>,
  );
  const thread = container.querySelector<HTMLElement>('.question-thread')!;
  thread.scrollTo = vi.fn();
  await user.click(screen.getByRole('button', { name: '선택하기' }));
  expect(activateFirst).toHaveBeenCalledOnce();
  expect(screen.getByRole('tab', { name: first.question })).toHaveFocus();
  expect(activateSecond).not.toHaveBeenCalled();
  expect(activateLast).not.toHaveBeenCalled();
  expect(activateCompleted).not.toHaveBeenCalled();
  expect(thread.scrollTo).toHaveBeenCalledOnce();
  expect(submit).not.toHaveBeenCalled();
});

test('actions follow the input lock and reveal results only after the request settles', () => {
  const unfinished: Progress = {
    ...base,
    empty: [{ ...result, id: 'empty' }],
    unconfirmed: [{ ...result, id: 'unconfirmed' }],
    failed: [{ ...choice, id: 'failed', status: 'failed' }],
    cancelled: [{ ...choice, id: 'cancelled', status: 'cancelled' }],
    unavailable: [{ ...choice, id: 'unavailable', status: 'failed' }],
    running: [{ ...choice, id: 'running', status: 'running' }],
  };
  const { container, rerender } = render(
    <ConversationProgress onViewAnswer={vi.fn()} progress={unfinished} canChoose={false} />,
  );
  expect(screen.getByRole('status')).toHaveTextContent('요청한 항목을 확인하고 있습니다');
  expect(screen.getByRole('status')).toHaveTextContent(
    '처리 종료 6개 · 처리 후 선택 1개 · 처리 중 1개',
  );
  expect(screen.getByRole('status')).not.toHaveTextContent('확인 필요');
  expect(screen.getByRole('status')).not.toHaveTextContent('결과 없음');
  expect(screen.queryByRole('button', { name: '선택하기' })).toBeNull();
  expect(screen.queryByRole('button', { name: '결과 보기' })).toBeNull();
  expect(container.querySelector('.conversation-progress-dot')).not.toBeNull();

  rerender(<ConversationProgress onViewAnswer={vi.fn()} progress={unfinished} canChoose />);
  expect(screen.getByRole('status')).toHaveTextContent('선택을 기다리고 있습니다');
  expect(screen.getByRole('status')).toHaveTextContent(
    '처리 종료 6개 · 선택 필요 1개 · 처리 중 1개',
  );
  expect(screen.getByRole('button', { name: '선택하기' })).toBeEnabled();
  expect(screen.queryByRole('button', { name: '결과 보기' })).toBeNull();
  expect(container.querySelector('.conversation-progress-dot')).toBeNull();
  expect(container.querySelector('.conversation-progress-copy > svg')).not.toBeNull();

  rerender(
    <ConversationProgress
      onViewAnswer={vi.fn()}
      progress={{ ...unfinished, pending: [], running: [] }}
    />,
  );
  expect(screen.getByRole('status')).toHaveTextContent('일부 결과를 확정하지 못했습니다');
  expect(screen.getByRole('status')).toHaveTextContent(
    '답변 1개 · 결과 없음 1개 · 확인 필요 1개 · 답변하지 못함 1개 · 중단 1개 · 접근 제한 1개',
  );
  expect(screen.getByRole('status')).not.toHaveTextContent('처리 종료');
  expect(screen.queryByText('모든 항목의 처리가 끝나면 결과를 함께 표시합니다.')).toBeNull();
  expect(screen.queryByRole('button', { name: '선택하기' })).toBeNull();
  expect(screen.getByRole('button', { name: '결과 보기' })).toBeEnabled();
  expect(container.querySelector('.conversation-progress-dot')).toBeNull();
});

test('a single result needs no group banner while its explanation is being prepared', () => {
  const { rerender } = render(
    <ConversationProgress
      onViewAnswer={vi.fn()}
      progress={{ ...base, pending: [], preparing: true }}
      canChoose={false}
    />,
  );
  expect(screen.queryByRole('status')).toBeNull();
  expect(screen.queryByRole('button', { name: '결과 보기' })).toBeNull();
  rerender(<ConversationProgress onViewAnswer={vi.fn()} progress={settled} />);
  expect(screen.getByRole('button', { name: '결과 보기' })).toBeEnabled();
});

test('a saved result not yet mounted in the thread opens through the result viewer', async () => {
  const view = vi.fn();
  render(<ConversationProgress progress={settled} onViewAnswer={view} />);
  await userEvent.click(screen.getByRole('button', { name: '결과 보기' }));
  expect(view).toHaveBeenCalledExactlyOnceWith('result');
});

test('empty results and unresolved results do not claim all items were confirmed', async () => {
  const view = vi.fn();
  const uncertain = { ...result, id: 'uncertain' };
  const { container } = render(
    <ConversationProgress
      onViewAnswer={view}
      progress={{
        ...base,
        answered: [],
        pending: [],
        empty: [result, result, result, result],
        unconfirmed: [uncertain],
      }}
    />,
  );
  expect(screen.getByRole('status')).toHaveTextContent('일부 결과를 확정하지 못했습니다');
  expect(screen.getByRole('status')).toHaveTextContent('결과 없음 4개 · 확인 필요 1개');
  expect(screen.queryByText('요청한 항목을 모두 확인했습니다')).toBeNull();
  expect(container.querySelector('.lucide-check')).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: '결과 보기' }));
  expect(view).toHaveBeenCalledExactlyOnceWith('uncertain');
});

test('normal empty results still have a result viewer and a neutral completion message', () => {
  render(
    <ConversationProgress
      onViewAnswer={vi.fn()}
      progress={{ ...base, answered: [], pending: [], empty: [result, result] }}
    />,
  );
  expect(screen.getByRole('status')).toHaveTextContent('요청한 조회가 완료되었습니다');
  expect(screen.getByRole('status')).toHaveTextContent('결과 없음 2개');
  expect(screen.getByRole('button', { name: '결과 보기' })).toBeEnabled();
});
