import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import type { Question, ScopeSelection } from '../../lib/questions';
import { ClarifyCard } from './ClarifyCard';
import { readScopeSelection } from './ScopeSelectionCard';

const scope: ScopeSelection = {
  id: 'a'.repeat(64),
  max_selected: 5,
  parts: [2, 7, 9, 12, 20].map((index, position) => ({
    index,
    question: `저장된 질문 ${position + 1}`,
  })),
};
const asked = (selection: unknown = scope): Question =>
  ({
    id: 'q-scope',
    question: '여러 항목을 확인해 주세요.',
    status: 'needs_clarification',
    answer: {
      status: 'needs_clarification',
      scope_selection: selection,
      clarification: {
        kind: 'choice',
        term: '긴 원래 질문',
        question: '기존의 긴 설명입니다.',
        options: [],
      },
    },
  }) as unknown as Question;

function setup(selection: unknown = scope) {
  const onReply = vi.fn();
  const props = { question: asked(selection), canReply: true, busy: false, failed: false, onReply };
  const view = render(<ClarifyCard {...props} />);
  return { ...view, props, onReply, user: userEvent.setup() };
}

test('tab selections stay local until one review submission with saved indexes only', async () => {
  const { user, onReply } = setup();
  expect(screen.queryByText('기존의 긴 설명입니다.')).toBeNull();
  expect(screen.queryByText('긴 원래 질문')).toBeNull();
  expect(screen.getByText('5 / 5개 포함')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '제출' })).toBeNull();
  await user.click(screen.getByRole('tab', { name: '질문 2' }));
  await user.click(screen.getByRole('radio', { name: /제외/ }));
  await user.click(screen.getByRole('tab', { name: '질문 4' }));
  expect(onReply).not.toHaveBeenCalled();
  await user.click(screen.getByRole('tab', { name: '검토' }));
  expect(screen.getAllByRole('listitem')).toHaveLength(5);
  expect(screen.getByText('질문 2 · 제외됨')).toBeInTheDocument();
  await user.dblClick(screen.getByRole('button', { name: '제출' }));
  expect(onReply).toHaveBeenCalledExactlyOnceWith({
    scope_selection_id: 'a'.repeat(64),
    selected_parts: [2, 9, 12, 20],
  });
  expect(screen.queryByRole('checkbox')).toBeNull();
});

test('a maximum-limited scope starts empty and prevents empty or excessive submissions', async () => {
  const { user, onReply } = setup({ ...scope, max_selected: 2 });
  expect(screen.getByText('0 / 5개 포함')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '모두 포함' })).toBeNull();
  await user.click(screen.getByRole('tab', { name: '검토' }));
  expect(screen.getByRole('button', { name: '제출' })).toBeDisabled();
  await user.click(screen.getByRole('tab', { name: '질문 1' }));
  await user.click(screen.getByRole('radio', { name: /^포함/ }));
  await user.click(screen.getByRole('tab', { name: '질문 2' }));
  await user.click(screen.getByRole('radio', { name: /^포함/ }));
  await user.click(screen.getByRole('tab', { name: '질문 3' }));
  expect(screen.getByRole('radio', { name: /^포함/ })).toBeDisabled();
  expect(screen.getByText(/최대 2개를 선택했습니다/)).toBeInTheDocument();
  await user.click(screen.getByRole('tab', { name: '검토' }));
  await user.click(screen.getByRole('button', { name: '제출' }));
  expect(onReply).toHaveBeenCalledExactlyOnceWith({
    scope_selection_id: 'a'.repeat(64),
    selected_parts: [2, 7],
  });
});

test('failure restores submission while keeping the chosen scope, and a new ID resets it', async () => {
  const { user, onReply, rerender, props } = setup();
  await user.click(screen.getByRole('radio', { name: /제외/ }));
  await user.click(screen.getByRole('tab', { name: '검토' }));
  await user.click(screen.getByRole('button', { name: '제출' }));
  rerender(<ClarifyCard {...props} failed />);
  expect(screen.getByRole('alert')).toHaveTextContent('선택은 유지');
  expect(screen.getByText('4 / 5개 포함')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '제출' }));
  expect(onReply).toHaveBeenCalledTimes(2);
  expect(onReply.mock.calls[1][0]).toEqual(onReply.mock.calls[0][0]);
  rerender(<ClarifyCard {...props} question={asked({ ...scope, id: 'b'.repeat(64) })} />);
  expect(screen.getByRole('tab', { name: '질문 1' })).toHaveAttribute('aria-selected', 'true');
  expect(screen.getByText('5 / 5개 포함')).toBeInTheDocument();
  expect(screen.queryByRole('alert')).toBeNull();
});

test('keyboard tab and radio navigation selects without submitting', async () => {
  const { user, onReply } = setup();
  screen.getByRole('tab', { name: '질문 1' }).focus();
  await user.keyboard('{ArrowRight}');
  expect(screen.getByRole('tab', { name: '질문 2' })).toHaveFocus();
  const include = screen.getByRole('radio', { name: /^포함/ });
  include.focus();
  await user.keyboard('{ArrowRight}{Enter}');
  expect(screen.getByRole('radio', { name: /제외/ })).toHaveAttribute('aria-checked', 'true');
  expect(onReply).not.toHaveBeenCalled();
  screen.getByRole('tab', { name: '질문 2' }).focus();
  await user.keyboard('{End}');
  expect(screen.getByRole('tab', { name: '검토' })).toHaveFocus();
  expect(onReply).not.toHaveBeenCalled();
  await user.keyboard('{Home}');
  expect(screen.getByRole('tab', { name: '질문 1' })).toHaveFocus();
});

test.each([{ busy: true }, { canReply: false }])(
  'locked scope cannot change or submit: %j',
  (over) => {
    const { props, rerender, onReply } = setup();
    rerender(<ClarifyCard {...props} {...over} />);
    for (const tab of screen.getAllByRole('tab')) expect(tab).toBeDisabled();
    for (const button of screen.getAllByRole('button')) expect(button).toBeDisabled();
    expect(onReply).not.toHaveBeenCalled();
  },
);

test.each([
  null,
  {},
  { ...scope, parts: [] },
  { ...scope, id: '' },
  { ...scope, max_selected: 0 },
  { ...scope, max_selected: 1.5 },
  {
    ...scope,
    parts: [
      { index: 0, question: 'A' },
      { index: 0, question: 'B' },
    ],
  },
])('invalid metadata retains the existing clarification path: %j', (selection) => {
  setup(selection);
  expect(readScopeSelection(selection)).toBeUndefined();
  expect(screen.getByText('기존의 긴 설명입니다.')).toBeInTheDocument();
  expect(screen.queryByRole('tablist')).toBeNull();
});

test('historical submitted scope does not invent which parts were selected', () => {
  const { props, rerender } = setup();
  rerender(<ClarifyCard {...props} question={{ ...props.question, status: 'clarified' }} />);
  expect(screen.getByRole('status')).toHaveTextContent('답변 범위를 제출했습니다.');
  expect(screen.queryByRole('tablist')).toBeNull();
  expect(screen.queryByText('5 / 5개 포함')).toBeNull();
});

test('review lists skipped questions too and include-all stays a local shortcut', async () => {
  const { user, onReply } = setup();
  await user.click(screen.getByRole('radio', { name: /제외/ }));
  await user.click(screen.getByRole('button', { name: '모두 포함' }));
  expect(screen.getByText('5 / 5개 포함')).toBeInTheDocument();
  await user.click(screen.getByRole('tab', { name: '검토' }));
  expect(within(screen.getByRole('tabpanel')).getAllByRole('listitem')).toHaveLength(5);
  expect(onReply).not.toHaveBeenCalled();
});
