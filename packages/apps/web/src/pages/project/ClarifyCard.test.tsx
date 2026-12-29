import { act, fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import i18n from '../../i18n';
import { QUESTION_CHARACTERS } from '../../lib/question-limit';
import type { Question } from '../../lib/questions';
import { ClarifyCard } from './ClarifyCard';

const asked = {
  id: 'q1',
  question: '지난달 활성 사용자',
  status: 'needs_clarification',
  answer: {
    status: 'needs_clarification',
    clarification: {
      kind: 'term',
      term: '활성',
      question: '활성 사용자는 무엇인가요?',
      options: [
        { label: '로그인한 사용자', description: '', meaning: 'login', refers: [] },
        { label: '결제한 사용자', description: '', meaning: 'paid', refers: [] },
        { label: '방문한 사용자', description: '', meaning: 'visit', refers: [] },
      ],
    },
  },
} as unknown as Question;

const card = () => {
  const onReply = vi.fn();
  render(<ClarifyCard question={asked} canReply busy={false} onReply={onReply} />);
  return onReply;
};

test('Enter on a focused option sends that option, not the one checked before it', async () => {
  const onReply = card();
  const options = screen.getAllByRole('radio');
  await userEvent.click(options[0]);
  options[2].focus();
  await userEvent.keyboard('{Enter}');
  expect(onReply).toHaveBeenCalledTimes(1);
  expect(onReply).toHaveBeenCalledWith({ option: 2, remember: false });
});

test('the options are one Tab stop; the arrows move and check, and Enter sends the one reached', async () => {
  const onReply = card();
  const options = screen.getAllByRole('radio');
  expect(options.map((o) => o.tabIndex)).toEqual([0, -1, -1, -1]);
  options[0].focus();
  await userEvent.keyboard('{ArrowDown}{ArrowDown}');
  expect(options[2]).toHaveFocus();
  expect(options[2]).toHaveAttribute('aria-checked', 'true');
  expect(options.map((o) => o.tabIndex)).toEqual([-1, -1, 0, -1]);
  await userEvent.keyboard('{ArrowUp}');
  expect(options[1]).toHaveFocus();
  // Past the first, the last: the words of one's own.
  await userEvent.keyboard('{ArrowUp}{ArrowUp}');
  expect(options[3]).toHaveFocus();
  await userEvent.keyboard('{ArrowDown}{Enter}');
  expect(onReply).toHaveBeenCalledWith({ option: 0, remember: false });
});

test("Enter on one's own words chooses them and waits for the words; a number key checks without sending", async () => {
  const onReply = card();
  const options = screen.getAllByRole('radio');
  options[3].focus();
  await userEvent.keyboard('{Enter}');
  expect(onReply).not.toHaveBeenCalled();
  const words = screen.getByRole('textbox');
  await userEvent.type(words, '7일 안에 두 번 이상 접속{Enter}');
  expect(onReply).toHaveBeenCalledWith({ text: '7일 안에 두 번 이상 접속', remember: false });
});

test('own words past the limit stay as written, say their length and the limit, and wait to be shortened', async () => {
  const onReply = card();
  await userEvent.click(screen.getAllByRole('radio')[3]);
  const words = screen.getByRole('textbox');
  const long = '접'.repeat(QUESTION_CHARACTERS + 1);
  fireEvent.change(words, { target: { value: long } });
  expect(words).toHaveValue(long);
  expect(screen.getByRole('alert')).toHaveTextContent(
    '10,001자입니다. 10,000자까지 보낼 수 있으니 줄여 주세요.',
  );
  const send = screen.getByRole('button', { name: i18n.t('project:clarify.answerAndAsk') });
  expect(send).toBeDisabled();
  await userEvent.type(words, '{Enter}');
  expect(onReply).not.toHaveBeenCalled();
  fireEvent.change(words, { target: { value: long.slice(1) } });
  expect(screen.queryByRole('alert')).toBeNull();
  await userEvent.click(send);
  expect(onReply).toHaveBeenCalledWith({ text: long.slice(1), remember: false });
});

test('a number key checks its option without sending it', async () => {
  const onReply = card();
  screen.getAllByRole('radio')[0].focus();
  await userEvent.keyboard('2');
  expect(screen.getAllByRole('radio')[1]).toHaveAttribute('aria-checked', 'true');
  expect(onReply).not.toHaveBeenCalled();
});

test('an option shows the values it means, never the table or column it refers to', () => {
  const referring = {
    ...asked,
    answer: {
      ...asked.answer,
      clarification: {
        ...asked.answer?.clarification,
        options: [
          {
            label: '단말 상태 (Removed)',
            description: '',
            meaning: '',
            refers: [{ table: 'mdm.devices', column: 'device_state', values: ['Removed'] }],
          },
          {
            label: '기록 일수',
            description: '',
            meaning: '',
            refers: [{ table: 'mdm.devices', column: 'day', values: [] }],
          },
        ],
      },
    },
  } as unknown as Question;
  const { container } = render(
    <ClarifyCard question={referring} canReply busy={false} onReply={vi.fn()} />,
  );
  const chips = [...container.querySelectorAll('.clarify-refers code')].map((c) => c.textContent);
  expect(chips).toEqual(['Removed']);
  expect(container.textContent).not.toMatch(/devices|device_state|\bday\b/);
});

test('an accepted clarification supplies a read-only receipt without a nested disclosure', () => {
  const onReply = vi.fn();
  const { container } = render(
    <ClarifyCard
      question={{ ...asked, status: 'clarified' }}
      canReply
      busy={false}
      onReply={onReply}
    />,
  );
  expect(screen.queryByRole('radio')).toBeNull();
  expect(screen.queryByRole('button', { name: '답하기' })).toBeNull();
  expect(container.querySelector('details')).toBeNull();
  expect(screen.getByText('선택한 답변을 제출했습니다.')).toBeVisible();
  expect(screen.getByText('활성 사용자는 무엇인가요?')).toBeVisible();
  expect(onReply).not.toHaveBeenCalled();
});

test('a card made read-only ignores number, arrow, and Enter keys without changing its draft', async () => {
  const onReply = vi.fn();
  const props = { question: asked, canReply: true, busy: false, onReply };
  const { rerender } = render(<ClarifyCard {...props} />);
  const options = screen.getAllByRole('radio');
  await userEvent.click(options[0]);
  rerender(<ClarifyCard {...props} canReply={false} />);
  for (const key of ['2', 'ArrowDown', 'Enter']) {
    fireEvent.keyDown(options[0], { key });
    expect(options[0]).toHaveAttribute('aria-checked', 'true');
    expect(options[1]).toHaveAttribute('aria-checked', 'false');
    expect(onReply).not.toHaveBeenCalled();
  }
  rerender(<ClarifyCard {...props} />);
  options[0].focus();
  await userEvent.keyboard('{Enter}');
  expect(onReply).toHaveBeenCalledExactlyOnceWith({ option: 0, remember: false });
});

test('a read-only text draft cannot be submitted through its own Enter handler', async () => {
  const onReply = vi.fn();
  const props = { question: asked, canReply: true, busy: false, onReply };
  const { rerender } = render(<ClarifyCard {...props} />);
  await userEvent.click(screen.getAllByRole('radio')[3]);
  const words = screen.getByRole('textbox');
  await userEvent.type(words, '최근 일주일 안에 접속');
  rerender(<ClarifyCard {...props} canReply={false} />);
  fireEvent.keyDown(words, { key: 'Enter' });
  expect(onReply).not.toHaveBeenCalled();
  expect(words).toHaveValue('최근 일주일 안에 접속');
  rerender(<ClarifyCard {...props} />);
  words.focus();
  await userEvent.keyboard('{Enter}');
  expect(onReply).toHaveBeenCalledExactlyOnceWith({
    text: '최근 일주일 안에 접속',
    remember: false,
  });
});

test('back-to-back Enter submits once, and a failed reply restores the same choice for retry', async () => {
  const onReply = vi.fn();
  const props = { question: asked, canReply: true, busy: false, failed: false, onReply };
  const { rerender } = render(<ClarifyCard {...props} />);
  const option = screen.getAllByRole('radio')[1];
  act(() => {
    fireEvent.keyDown(option, { key: 'Enter' });
    fireEvent.keyDown(option, { key: 'Enter' });
    fireEvent.keyDown(option, { key: '3' });
    fireEvent.keyDown(option, { key: 'ArrowDown' });
  });
  expect(onReply).toHaveBeenCalledExactlyOnceWith({ option: 1, remember: false });
  expect(option).toBeDisabled();
  expect(option).toHaveAttribute('aria-checked', 'true');
  fireEvent.keyDown(option, { key: 'Enter' });
  expect(onReply).toHaveBeenCalledTimes(1);
  rerender(<ClarifyCard {...props} failed />);
  expect(option).toBeEnabled();
  expect(option).toHaveAttribute('aria-checked', 'true');
  option.focus();
  await userEvent.keyboard('{Enter}');
  expect(onReply).toHaveBeenCalledTimes(2);
  expect(onReply.mock.calls[1][0]).toEqual(onReply.mock.calls[0][0]);
});

test('a busy pending card still allows draft navigation but waits to submit', async () => {
  const onReply = vi.fn();
  const props = { question: asked, canReply: true, busy: true, onReply };
  const { rerender } = render(<ClarifyCard {...props} />);
  const options = screen.getAllByRole('radio');
  options[0].focus();
  await userEvent.keyboard('2{ArrowDown}{Enter}');
  expect(options[1]).toHaveAttribute('aria-checked', 'true');
  expect(onReply).not.toHaveBeenCalled();
  rerender(<ClarifyCard {...props} busy={false} />);
  await userEvent.keyboard('{Enter}');
  expect(onReply).toHaveBeenCalledExactlyOnceWith({ option: 1, remember: false });
});

test('runtime failure after transport acceptance restores a direct clarification without erasing its value', async () => {
  const onReply = vi.fn();
  const props = { question: asked, canReply: true, busy: false, onReply };
  const { rerender } = render(<ClarifyCard {...props} />);
  await userEvent.click(screen.getAllByRole('radio')[1]);
  await userEvent.click(screen.getByRole('button', { name: '답하기' }));
  rerender(<ClarifyCard {...props} busy />);
  rerender(<ClarifyCard {...props} />);
  expect(screen.getAllByRole('radio')[1]).toHaveAttribute('aria-checked', 'true');
  const retry = screen.getByRole('button', { name: '답하기' });
  expect(retry).toBeEnabled();
  await userEvent.dblClick(retry);
  expect(onReply).toHaveBeenCalledTimes(2);
  expect(onReply.mock.calls[1][0]).toEqual(onReply.mock.calls[0][0]);
});

test("a number for each value Knoria proposed is this analysis's assumption: never kept", async () => {
  const proposing = {
    ...asked,
    answer: {
      ...asked.answer,
      clarification: {
        kind: 'term',
        reads_as: 'mapping',
        term: '평균 등급 점수',
        question: '등급마다 몇 점으로 셀까요?',
        options: [
          { label: "'A' → 4, 'B' → 3, 'C' → 2", description: '', meaning: '', refers: [] },
          { label: "'A' → 3, 'B' → 2, 'C' → 1", description: '', meaning: '', refers: [] },
        ],
      },
    },
  } as unknown as Question;
  const onReply = vi.fn();
  const { container } = render(
    <ClarifyCard question={proposing} canReply busy={false} onReply={onReply} />,
  );
  expect(container.querySelector('.clarify-remember')).toBeNull();
  expect(container.querySelector('.clarify-actions')).toHaveTextContent('이번 분석의 가정');
  const options = screen.getAllByRole('radio');
  options[0].focus();
  await userEvent.keyboard('{Enter}');
  expect(onReply).toHaveBeenCalledExactlyOnceWith({ option: 0, remember: false });
});

test('with nothing to choose there is only the answer to write, its hint in the field', async () => {
  const open = {
    ...asked,
    answer: {
      ...asked.answer,
      clarification: { ...asked.answer!.clarification!, options: [] },
    },
  } as unknown as Question;
  const onReply = vi.fn();
  render(<ClarifyCard question={open} canReply busy={false} onReply={onReply} />);
  expect(screen.queryByRole('radiogroup')).not.toBeInTheDocument();
  const words = screen.getByRole('textbox', { name: '활성의 뜻' });
  expect(words).toHaveAttribute('placeholder', expect.stringContaining('뜻을 문장으로'));
  expect(words).not.toHaveFocus();
  expect(screen.getByRole('button', { name: '답하기' })).toBeDisabled();
  await userEvent.type(words, '30일 안에 접속한 사람{Enter}');
  expect(onReply).toHaveBeenCalledExactlyOnceWith({
    text: '30일 안에 접속한 사람',
    remember: false,
  });
});

test('a sole visible relationship still needs a choice and accepts a reply in words', async () => {
  const onReply = vi.fn();
  const question = {
    ...asked,
    answer: {
      ...asked.answer,
      clarification: {
        kind: 'choice',
        term: 'Area',
        question: 'Which relationship?',
        options: [{ label: 'Origin', description: '', meaning: 'Origin', refers: [] }],
      },
    },
  } as unknown as Question;
  render(<ClarifyCard question={question} canReply busy={false} onReply={onReply} />);
  const [route, words] = screen.getAllByRole('radio');
  expect(route).toHaveAttribute('aria-checked', 'false');
  expect(words).toHaveAttribute('aria-checked', 'false');
  const send = screen.getByRole('button', { name: i18n.t('project:clarify.answerAndAsk') });
  expect(send).toBeDisabled();
  await userEvent.click(words);
  expect(screen.getByRole('textbox')).toBeVisible();
  await userEvent.click(route);
  expect(onReply).not.toHaveBeenCalled();
  await userEvent.click(send);
  expect(onReply).toHaveBeenCalledWith({ option: 0, remember: false });
});
