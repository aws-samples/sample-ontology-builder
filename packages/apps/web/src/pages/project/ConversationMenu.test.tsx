import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { expect, test, vi } from 'vitest';
import { HeaderSlotContext } from '../../app/HeaderSlot';
import type { Conversation } from '../../lib/questions';
import { ConversationMenu } from './ConversationMenu';

const two = [
  { id: 'c1', title: '첫 대화', created_at: '', updated_at: '2026-09-28T10:00:00Z' },
  { id: 'c2', title: '둘째 대화', created_at: '', updated_at: '2026-09-29T10:00:00Z' },
];

function Top({
  conversations = two,
  current = 'c2',
  onPick = () => {},
  onNew = () => {},
}: {
  conversations?: Conversation[];
  current?: string | null;
  onPick?: (id: string) => void;
  onNew?: () => void;
}) {
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  return (
    <HeaderSlotContext.Provider value={slot}>
      <div ref={setSlot} />
      <button type="button">elsewhere</button>
      <ConversationMenu
        conversations={conversations}
        current={current}
        onPick={onPick}
        onNew={onNew}
      />
    </HeaderSlotContext.Provider>
  );
}

test('the history opens onto the conversation open now, and Escape gives the focus back', async () => {
  render(<Top />);
  const trigger = await screen.findByRole('button', { name: '대화 이력: 둘째 대화' });
  expect(trigger).toHaveAttribute('title', '둘째 대화');
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  trigger.focus();
  await userEvent.keyboard('{Enter}');
  expect(trigger).toHaveAttribute('aria-expanded', 'true');
  const list = screen.getByRole('region', { name: '대화 이력' });
  expect(trigger).toHaveAttribute('aria-controls', list.id);
  expect(within(list).getByRole('button', { name: /둘째 대화/ })).toHaveFocus();
  // The count is the list's heading, not a number in the control.
  expect(within(list).getByRole('list', { name: '대화 2개' })).toBeInTheDocument();
  await userEvent.keyboard('{Escape}');
  expect(screen.queryByRole('region', { name: '대화 이력' })).toBeNull();
  expect(trigger).toHaveFocus();
  // No menu is claimed that is not one.
  expect(screen.queryByRole('menu')).toBeNull();
});

test('with no conversation open the control says what it opens', async () => {
  render(<Top current={null} />);
  expect(await screen.findByRole('button', { name: '대화 이력' })).not.toHaveAttribute('title');
});

test('a new conversation starts from the control and from the top of the list', async () => {
  const onNew = vi.fn();
  render(<Top onNew={onNew} />);
  await userEvent.click(await screen.findByRole('button', { name: '새 대화' }));
  expect(onNew).toHaveBeenCalledTimes(1);
  const trigger = screen.getByRole('button', { name: /대화 이력/ });
  await userEvent.click(trigger);
  const list = screen.getByRole('region', { name: '대화 이력' });
  await userEvent.click(within(list).getByRole('button', { name: '새 대화' }));
  expect(onNew).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole('region', { name: '대화 이력' })).toBeNull();
  expect(trigger).toHaveFocus();
});

test('the arrow keys walk the list round, and a pick closes it', async () => {
  const onPick = vi.fn();
  render(<Top onPick={onPick} />);
  await userEvent.click(await screen.findByRole('button', { name: /대화 이력/ }));
  const list = screen.getByRole('region', { name: '대화 이력' });
  const fresh = within(list).getByRole('button', { name: '새 대화' });
  const first = within(list).getByRole('button', { name: /첫 대화/ });
  await userEvent.keyboard('{ArrowDown}');
  expect(fresh).toHaveFocus();
  await userEvent.keyboard('{ArrowDown}');
  expect(first).toHaveFocus();
  await userEvent.keyboard('{End}');
  expect(within(list).getByRole('button', { name: /둘째 대화/ })).toHaveFocus();
  await userEvent.keyboard('{Home}{ArrowUp}{ArrowUp}{Enter}');
  expect(onPick).toHaveBeenCalledWith('c1');
  expect(screen.queryByRole('region', { name: '대화 이력' })).toBeNull();
});

test('focus going elsewhere closes the list', async () => {
  render(<Top />);
  await userEvent.click(await screen.findByRole('button', { name: /대화 이력/ }));
  act(() => screen.getByRole('button', { name: 'elsewhere' }).focus());
  expect(screen.queryByRole('region', { name: '대화 이력' })).toBeNull();
});

test('a long list is found by its words, and Enter opens the first found', async () => {
  const many = Array.from({ length: 9 }, (_, i) => ({
    id: `c${i}`,
    title: i === 7 ? '지난달 매출' : `대화 ${i}`,
    created_at: '',
    updated_at: '2026-09-28T10:00:00Z',
  }));
  const onPick = vi.fn();
  render(<Top conversations={many} current={null} onPick={onPick} />);
  await userEvent.click(await screen.findByRole('button', { name: '대화 이력' }));
  const list = screen.getByRole('region', { name: '대화 이력' });
  await userEvent.click(within(list).getByRole('searchbox', { name: '대화 찾기' }));
  await userEvent.keyboard('없는 말');
  expect(within(list).getByText('찾는 대화가 없습니다.')).toBeInTheDocument();
  await userEvent.clear(within(list).getByRole('searchbox'));
  await userEvent.keyboard('매출');
  expect(within(list).getAllByRole('listitem')).toHaveLength(1);
  await userEvent.keyboard('{Enter}');
  expect(onPick).toHaveBeenCalledWith('c7');
});

test('a short list has no box to find in', async () => {
  render(<Top />);
  await userEvent.click(await screen.findByRole('button', { name: /대화 이력/ }));
  expect(screen.queryByRole('searchbox')).toBeNull();
});
