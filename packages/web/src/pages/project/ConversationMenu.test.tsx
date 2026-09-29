import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { expect, test } from 'vitest';
import { HeaderSlotContext } from '../../app/HeaderSlot';
import { ConversationMenu } from './ConversationMenu';

const conversations = [
  { id: 'c1', title: '첫 대화', created_at: '', updated_at: '2026-09-28T10:00:00Z' },
  { id: 'c2', title: '둘째 대화', created_at: '', updated_at: '2026-09-29T10:00:00Z' },
];

function Top() {
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  return (
    <HeaderSlotContext.Provider value={slot}>
      <div ref={setSlot} />
      <ConversationMenu
        conversations={conversations}
        current="c2"
        onPick={() => {}}
        onNew={() => {}}
      />
    </HeaderSlotContext.Provider>
  );
}

test('the history opens onto the conversation open now, and Escape gives the focus back', async () => {
  render(<Top />);
  const trigger = await screen.findByRole('button', { name: /둘째 대화/ });
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  trigger.focus();
  await userEvent.keyboard('{Enter}');
  expect(trigger).toHaveAttribute('aria-expanded', 'true');
  const list = screen.getByRole('region', { name: '대화 이력' });
  expect(trigger).toHaveAttribute('aria-controls', list.id);
  expect(screen.getAllByRole('button', { name: /둘째 대화/ }).at(-1)).toHaveFocus();
  await userEvent.keyboard('{Escape}');
  expect(screen.queryByRole('region', { name: '대화 이력' })).toBeNull();
  expect(trigger).toHaveFocus();
  // No menu is claimed that is not one.
  expect(screen.queryByRole('menu')).toBeNull();
});
