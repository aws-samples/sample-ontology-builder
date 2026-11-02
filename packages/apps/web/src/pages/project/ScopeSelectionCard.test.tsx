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
  expect(screen.getByText('5 / 5개 선택')).toBeInTheDocument();
  expect(
    screen.getByText(
      '요청하신 내용을 확인할 조회 대상이 5개 있습니다. 포함할 대상을 확인한 뒤 조회를 시작해 주세요.',
    ),
  ).toBeVisible();
  expect(screen.queryByRole('tab', { name: /^질문 \d+$/ })).toBeNull();
  expect(onReply).not.toHaveBeenCalled();
  expect(screen.queryByRole('button', { name: '선택한 대상 조회' })).toBeNull();
  await user.click(screen.getByRole('tab', { name: '대상 2' }));
  await user.click(screen.getByRole('radio', { name: /제외/ }));
  await user.click(screen.getByRole('tab', { name: '대상 4' }));
  expect(onReply).not.toHaveBeenCalled();
  await user.click(screen.getByRole('tab', { name: '검토' }));
  const review = within(screen.getByRole('tabpanel'));
  expect(review.getByRole('heading', { name: '조회 대상 검토' })).toBeVisible();
  const rows = review.getAllByRole('listitem');
  expect(rows).toHaveLength(5);
  for (const [index, part] of scope.parts.entries()) {
    const status = index === 1 ? '제외됨' : '포함됨';
    expect(
      within(rows[index]).getByRole('button', {
        name: `${index + 1}. ${part.question} (${status})`,
      }),
    ).toBeVisible();
  }
  await user.click(review.getByRole('button', { name: '2. 저장된 질문 2 (제외됨)' }));
  expect(screen.getByRole('tab', { name: '대상 2' })).toHaveAttribute('aria-selected', 'true');
  expect(screen.getByRole('radio', { name: /제외/ })).toHaveAttribute('aria-checked', 'true');
  expect(onReply).not.toHaveBeenCalled();
  await user.click(screen.getByRole('tab', { name: '검토' }));
  await user.dblClick(screen.getByRole('button', { name: '선택한 대상 조회' }));
  expect(onReply).toHaveBeenCalledExactlyOnceWith({
    scope_selection_id: 'a'.repeat(64),
    selected_parts: [2, 9, 12, 20],
  });
  expect(screen.queryByRole('checkbox')).toBeNull();
});

test('a maximum-limited scope starts empty and prevents empty or excessive submissions', async () => {
  const { user, onReply } = setup({ ...scope, max_selected: 2 });
  expect(screen.getByText('0 / 5개 선택')).toBeInTheDocument();
  expect(
    screen.getByText(
      '요청하신 내용을 확인할 조회 대상이 5개 있습니다. 최대 2개를 포함할 수 있습니다. 확인 후 조회를 시작해 주세요.',
    ),
  ).toBeVisible();
  expect(screen.getByText('조회할 대상을 하나 이상 포함해 주세요.')).toBeVisible();
  expect(screen.queryByRole('button', { name: '모두 포함' })).toBeNull();
  await user.click(screen.getByRole('tab', { name: '검토' }));
  expect(screen.getByRole('button', { name: '선택한 대상 조회' })).toBeDisabled();
  await user.click(screen.getByRole('tab', { name: '대상 1' }));
  await user.click(screen.getByRole('radio', { name: /^포함/ }));
  await user.click(screen.getByRole('tab', { name: '대상 2' }));
  await user.click(screen.getByRole('radio', { name: /^포함/ }));
  await user.click(screen.getByRole('tab', { name: '대상 3' }));
  expect(screen.getByRole('radio', { name: /^포함/ })).toBeDisabled();
  expect(screen.getByText(/최대 2개를 포함했습니다/)).toBeInTheDocument();
  await user.click(screen.getByRole('tab', { name: '검토' }));
  await user.click(screen.getByRole('button', { name: '선택한 대상 조회' }));
  expect(onReply).toHaveBeenCalledExactlyOnceWith({
    scope_selection_id: 'a'.repeat(64),
    selected_parts: [2, 7],
  });
});

test('failure restores submission while keeping the chosen scope, and a new ID resets it', async () => {
  const { user, onReply, rerender, props } = setup();
  await user.click(screen.getByRole('radio', { name: /제외/ }));
  await user.click(screen.getByRole('tab', { name: '검토' }));
  await user.click(screen.getByRole('button', { name: '선택한 대상 조회' }));
  rerender(<ClarifyCard {...props} failed />);
  expect(screen.getByRole('alert')).toHaveTextContent('선택은 유지');
  expect(screen.getByText('4 / 5개 선택')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '선택한 대상 조회' }));
  expect(onReply).toHaveBeenCalledTimes(2);
  expect(onReply.mock.calls[1][0]).toEqual(onReply.mock.calls[0][0]);
  rerender(<ClarifyCard {...props} question={asked({ ...scope, id: 'b'.repeat(64) })} />);
  expect(screen.getByRole('tab', { name: '대상 1' })).toHaveAttribute('aria-selected', 'true');
  expect(screen.getByText('5 / 5개 선택')).toBeInTheDocument();
  expect(screen.queryByRole('alert')).toBeNull();
});

test('keyboard tab and radio navigation selects without submitting', async () => {
  const { user, onReply } = setup();
  screen.getByRole('tab', { name: '대상 1' }).focus();
  await user.keyboard('{ArrowRight}');
  expect(screen.getByRole('tab', { name: '대상 2' })).toHaveFocus();
  const include = screen.getByRole('radio', { name: /^포함/ });
  include.focus();
  await user.keyboard('{ArrowRight}{Enter}');
  expect(screen.getByRole('radio', { name: /제외/ })).toHaveAttribute('aria-checked', 'true');
  expect(onReply).not.toHaveBeenCalled();
  screen.getByRole('tab', { name: '대상 2' }).focus();
  await user.keyboard('{End}');
  expect(screen.getByRole('tab', { name: '검토' })).toHaveFocus();
  expect(onReply).not.toHaveBeenCalled();
  await user.keyboard('{Home}');
  expect(screen.getByRole('tab', { name: '대상 1' })).toHaveFocus();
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
  expect(screen.getByRole('status')).toHaveTextContent('선택한 대상의 조회를 요청했습니다.');
  expect(screen.queryByRole('tablist')).toBeNull();
  expect(screen.queryByText('5 / 5개 선택')).toBeNull();
});

test('review lists skipped questions too and include-all stays a local shortcut', async () => {
  const { user, onReply } = setup();
  await user.click(screen.getByRole('radio', { name: /제외/ }));
  await user.click(screen.getByRole('button', { name: '모두 포함' }));
  expect(screen.getByText('5 / 5개 선택')).toBeInTheDocument();
  await user.click(screen.getByRole('tab', { name: '검토' }));
  expect(within(screen.getByRole('tabpanel')).getAllByRole('listitem')).toHaveLength(5);
  expect(onReply).not.toHaveBeenCalled();
});

test('a locally submitted scope collapses immediately when clarified, even while other work is busy', async () => {
  const { props, user, rerender } = setup();
  await user.click(screen.getByRole('tab', { name: '검토' }));
  await user.click(screen.getByRole('button', { name: '선택한 대상 조회' }));
  rerender(<ClarifyCard {...props} busy question={{ ...props.question, status: 'clarified' }} />);
  expect(screen.getByRole('status')).toHaveTextContent('선택한 대상의 조회를 요청했습니다.');
  expect(screen.queryByText('조회 요청 중…')).toBeNull();
  expect(screen.queryByRole('tablist')).toBeNull();
});

test('known identifiers are displayed as labels while the saved scope stays unchanged', async () => {
  const id = `table_${'a'.repeat(32)}`;
  const original = `구매 요청(${id})의 요청 상태(state)를 확인합니다.`;
  const selection = {
    id: 'c'.repeat(64),
    max_selected: 1,
    parts: [{ index: 8, question: original }],
  };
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
  const onReply = vi.fn();
  const user = userEvent.setup();
  const saved = asked(selection);
  render(
    <ClarifyCard question={saved} snapshot={snapshot} canReply busy={false} onReply={onReply} />,
  );
  expect(
    screen.getByRole('heading', { name: '구매 요청의 요청 상태를 확인합니다.' }),
  ).toBeInTheDocument();
  expect(screen.queryByText(original)).toBeNull();
  await user.click(screen.getByRole('tab', { name: '검토' }));
  expect(
    screen.getByRole('button', { name: '1. 구매 요청의 요청 상태를 확인합니다. (포함됨)' }),
  ).toBeVisible();
  await user.click(screen.getByRole('button', { name: '선택한 대상 조회' }));
  expect(onReply).toHaveBeenCalledExactlyOnceWith({
    scope_selection_id: selection.id,
    selected_parts: [8],
  });
  expect(saved.answer?.scope_selection?.parts[0].question).toBe(original);
});

test('accepted transport with failed runtime intake restores the submitted scope for retry', async () => {
  const { user, onReply, rerender, props } = setup();
  await user.click(screen.getByRole('radio', { name: /제외/ }));
  await user.click(screen.getByRole('tab', { name: '검토' }));
  await user.click(screen.getByRole('button', { name: '선택한 대상 조회' }));
  // HTTP 202 succeeded, but its runtime ended before admitting the original choice.
  rerender(<ClarifyCard {...props} busy />);
  rerender(<ClarifyCard {...props} />);
  const retry = screen.getByRole('button', { name: '선택한 대상 조회' });
  expect(retry).toBeEnabled();
  expect(screen.getByText('4 / 5개 선택')).toBeVisible();
  await user.dblClick(retry);
  expect(onReply).toHaveBeenCalledTimes(2);
  expect(onReply.mock.calls[1][0]).toEqual(onReply.mock.calls[0][0]);
});

test('successful admission never reopens a submitted scope when the request becomes idle', async () => {
  const { user, onReply, rerender, props } = setup();
  await user.click(screen.getByRole('tab', { name: '검토' }));
  await user.click(screen.getByRole('button', { name: '선택한 대상 조회' }));
  rerender(<ClarifyCard {...props} busy />);
  const accepted = { ...props.question, status: 'clarified' as const };
  rerender(<ClarifyCard {...props} question={accepted} busy />);
  rerender(<ClarifyCard {...props} question={accepted} />);
  expect(screen.queryByRole('button', { name: '선택한 대상 조회' })).toBeNull();
  expect(screen.queryByRole('alert')).toBeNull();
  expect(onReply).toHaveBeenCalledOnce();
});

test('unrelated work does not mark an untouched scope as a failed submission', () => {
  const { rerender, props, onReply } = setup();
  rerender(<ClarifyCard {...props} busy />);
  rerender(<ClarifyCard {...props} />);
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.getByRole('tab', { name: '대상 1' })).toHaveAttribute('aria-selected', 'true');
  expect(onReply).not.toHaveBeenCalled();
});
