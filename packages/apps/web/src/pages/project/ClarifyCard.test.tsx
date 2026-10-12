import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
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
