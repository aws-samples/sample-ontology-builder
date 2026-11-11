import { MemoryRouter } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState, type ReactNode } from 'react';
import { afterEach, expect, test, vi } from 'vitest';
import { HeaderSlotContext } from '../../app/HeaderSlot';
import { waitUntil } from '../../test-wait';
import type { Conversation, ConversationDeleted } from '../../lib/questions';
import { ConversationMenu } from './ConversationMenu';

const two = [
  { id: 'c1', title: '첫 대화', created_at: '', updated_at: '2026-09-28T10:00:00Z' },
  { id: 'c2', title: '둘째 대화', created_at: '', updated_at: '2026-09-29T10:00:00Z' },
];

afterEach(() => vi.unstubAllGlobals());

function Top({
  knowledgePanel,
  conversations = two,
  current = 'c2',
  onPick = () => {},
  onNew = () => {},
  onDeleted = () => {},
}: {
  knowledgePanel?: ReactNode;
  conversations?: Conversation[];
  current?: string | null;
  onPick?: (id: string) => void;
  onNew?: () => void;
  onDeleted?: (deleted: ConversationDeleted) => void;
}) {
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  const [client] = useState(() => new QueryClient());
  return (
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <HeaderSlotContext.Provider value={slot}>
          <div ref={setSlot} />
          <button type="button">elsewhere</button>
          <ConversationMenu
            knowledgePanel={knowledgePanel}
            projectId="p1"
            conversations={conversations}
            current={current}
            onPick={onPick}
            onNew={onNew}
            onDeleted={onDeleted}
          />
        </HeaderSlotContext.Provider>
      </QueryClientProvider>
    </MemoryRouter>
  );
}

const deleted: ConversationDeleted = {
  id: 'c2',
  questions_deleted: 3,
  turns_deleted: 1,
  kept: { questions: [], verified: [], references: [], knowledge_changes: [] },
};

test('knowledge moves into the drawer once and returns to the sidebar on close', async () => {
  render(<Top knowledgePanel={<button type="button">Project knowledge</button>} />);
  expect(screen.getByRole('button', { name: 'Project knowledge' }).closest('aside')).not.toBeNull();
  await userEvent.click(screen.getByRole('button', { name: '사이드바 열기' }));
  const drawer = screen.getByRole('dialog', { name: '대화' });
  expect(within(drawer).getByRole('button', { name: 'Project knowledge' })).toBeVisible();
  expect(screen.getAllByText('Project knowledge')).toHaveLength(1);
  await userEvent.keyboard('{Escape}');
  expect(screen.getByRole('button', { name: 'Project knowledge' }).closest('aside')).not.toBeNull();
});

async function askToDelete(title: string) {
  await userEvent.click(await screen.findByRole('button', { name: '사이드바 열기' }));
  const list = screen.getByRole('dialog', { name: '대화' });
  await userEvent.click(within(list).getByRole('button', { name: `${title} 더보기` }));
  await userEvent.click(within(list).getByRole('menuitem', { name: `${title} 삭제` }));
  return screen.findByRole('dialog', { name: '대화 삭제' });
}

test('the history opens onto the conversation open now, and Escape gives the focus back', async () => {
  render(<Top />);
  const trigger = await screen.findByRole('button', { name: '사이드바 열기' });
  expect(trigger).toHaveAttribute('title', '사이드바 열기');
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  trigger.focus();
  await userEvent.keyboard('{Enter}');
  expect(trigger).toHaveAttribute('aria-expanded', 'true');
  const list = screen.getByRole('dialog', { name: '대화' });
  expect(trigger).toHaveAttribute('aria-controls', list.id);
  expect(within(list).getByRole('button', { name: /^둘째 대화(?! 삭제| 더보기)/ })).toHaveFocus();
  // The count is the list's heading, not a number in the control.
  expect(within(list).getByRole('list', { name: '대화 2개' })).toBeInTheDocument();
  await userEvent.keyboard('{Escape}');
  expect(screen.queryByRole('dialog', { name: '대화' })).toBeNull();
  expect(trigger).toHaveFocus();
  // No menu is claimed that is not one.
  expect(screen.queryByRole('menu')).toBeNull();
});

test('with no conversation open the control says what it opens', async () => {
  render(<Top current={null} />);
  const icon = await screen.findByRole('button', { name: '사이드바 열기' });
  expect(icon).toHaveAttribute('title', '사이드바 열기');
  expect(icon).toHaveTextContent('');
  expect(icon).toHaveAttribute('aria-haspopup', 'dialog');
});

test('a new conversation starts from the control and from the top of the list', async () => {
  const onNew = vi.fn();
  render(<Top onNew={onNew} />);
  await userEvent.click(await screen.findByRole('button', { name: '새 대화' }));
  expect(onNew).toHaveBeenCalledTimes(1);
  const trigger = screen.getByRole('button', { name: '사이드바 열기' });
  await userEvent.click(trigger);
  const list = screen.getByRole('dialog', { name: '대화' });
  await userEvent.click(within(list).getByRole('button', { name: '새 대화' }));
  expect(onNew).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole('dialog', { name: '대화' })).toBeNull();
  expect(trigger).toHaveFocus();
});

test('the arrow keys walk the list round, and a pick closes it', async () => {
  const onPick = vi.fn();
  render(<Top onPick={onPick} />);
  await userEvent.click(await screen.findByRole('button', { name: '사이드바 열기' }));
  const list = screen.getByRole('dialog', { name: '대화' });
  const fresh = within(list).getByRole('button', { name: '새 대화' });
  const first = within(list).getByRole('button', { name: /^첫 대화(?! 삭제| 더보기)/ });
  await userEvent.keyboard('{ArrowDown}');
  expect(within(list).getByRole('link', { name: '프로젝트 목록' })).toHaveFocus();
  await userEvent.keyboard('{ArrowDown}');
  expect(fresh).toHaveFocus();
  await userEvent.keyboard('{ArrowDown}');
  expect(within(list).getByRole('searchbox')).toHaveFocus();
  await userEvent.keyboard('{ArrowDown}');
  expect(first).toHaveFocus();
  await userEvent.keyboard('{End}');
  expect(within(list).getByRole('button', { name: /^둘째 대화(?! 삭제| 더보기)/ })).toHaveFocus();
  await userEvent.keyboard('{Home}{ArrowUp}{ArrowUp}{Enter}');
  expect(onPick).toHaveBeenCalledWith('c1');
  expect(screen.queryByRole('dialog', { name: '대화' })).toBeNull();
});

test('the modal stays open until explicitly dismissed', async () => {
  render(<Top />);
  await userEvent.click(await screen.findByRole('button', { name: '사이드바 열기' }));
  act(() => screen.getByRole('button', { name: 'elsewhere' }).focus());
  expect(screen.getByRole('dialog', { name: '대화' })).toBeInTheDocument();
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
  await userEvent.click(await screen.findByRole('button', { name: '사이드바 열기' }));
  const list = screen.getByRole('dialog', { name: '대화' });
  await userEvent.click(within(list).getByRole('searchbox', { name: '대화 찾기' }));
  await userEvent.keyboard('없는 말');
  expect(within(list).getByText('찾는 대화가 없습니다.')).toBeInTheDocument();
  await userEvent.clear(within(list).getByRole('searchbox'));
  await userEvent.keyboard('매출');
  expect(within(list).getAllByRole('listitem')).toHaveLength(1);
  await userEvent.keyboard('{Enter}');
  expect(onPick).toHaveBeenCalledWith('c7');
});

test('even a short list offers search in the popup', async () => {
  render(<Top />);
  await userEvent.click(await screen.findByRole('button', { name: '사이드바 열기' }));
  expect(
    within(screen.getByRole('dialog', { name: '대화' })).getByRole('searchbox', {
      name: '대화 찾기',
    }),
  ).toBeVisible();
});

test.each([
  { isComposing: true, keyCode: 13 },
  { isComposing: false, keyCode: 229 },
])('confirming IME text keeps the history open (%j)', async (composition) => {
  const onPick = vi.fn();
  render(<Top onPick={onPick} />);
  await userEvent.click(await screen.findByRole('button', { name: '사이드바 열기' }));
  const input = within(screen.getByRole('dialog', { name: '대화' })).getByRole('searchbox', {
    name: '대화 찾기',
  });
  fireEvent.change(input, { target: { value: '첫' } });
  fireEvent.keyDown(input, { key: 'Enter', ...composition });
  expect(onPick).not.toHaveBeenCalled();
  expect(screen.getByRole('dialog', { name: '대화' })).toBeVisible();
  expect(input).toHaveValue('첫');
  fireEvent.keyDown(input, { key: 'Enter', isComposing: false, keyCode: 13 });
  expect(onPick).toHaveBeenCalledWith('c1');
});

test('each conversation has a delete that asks first, saying what goes and what stays', async () => {
  const fetch = vi.fn();
  vi.stubGlobal('fetch', fetch);
  const onDeleted = vi.fn();
  render(<Top onDeleted={onDeleted} />);
  const dialog = await askToDelete('첫 대화');
  expect(screen.getByRole('dialog', { name: '대화', hidden: true })).toBeInTheDocument();
  expect(within(dialog).getByText('“첫 대화” 대화를 삭제할까요?')).toBeInTheDocument();
  expect(within(dialog).getByText(/질문·답변이 지워집니다/)).toBeInTheDocument();
  expect(within(dialog).getByText(/프로젝트 지식이라 그대로 남습니다/)).toBeInTheDocument();
  await userEvent.click(within(dialog).getByRole('button', { name: '취소' }));
  expect(screen.queryByRole('dialog', { name: '대화 삭제' })).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
  expect(onDeleted).not.toHaveBeenCalled();
});

test('the arrow keys walk the conversations, not their deletes', async () => {
  render(<Top />);
  await userEvent.click(await screen.findByRole('button', { name: '사이드바 열기' }));
  const list = screen.getByRole('dialog', { name: '대화' });
  await userEvent.keyboard('{End}');
  expect(within(list).getByRole('button', { name: /^둘째 대화(?! 삭제| 더보기)/ })).toHaveFocus();
  await userEvent.tab();
  expect(within(list).getByRole('button', { name: '둘째 대화 더보기' })).toHaveFocus();
});

test('a deletion confirmed is sent, and the menu is told what it removed', async () => {
  const fetch = vi.fn(async () => Response.json(deleted));
  vi.stubGlobal('fetch', fetch);
  const onDeleted = vi.fn();
  render(<Top onDeleted={onDeleted} />);
  const dialog = await askToDelete('둘째 대화');
  await userEvent.click(within(dialog).getByRole('button', { name: '삭제' }));
  await waitUntil(() => expect(onDeleted).toHaveBeenCalledWith(deleted));
  const [url, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
  expect(url).toBe('/api/projects/p1/conversations/c2');
  expect(init.method).toBe('DELETE');
  expect(screen.queryByRole('dialog', { name: '대화 삭제' })).toBeNull();
});

test('a conversation still answering is not deleted, and the dialog says why', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      Response.json({ detail: '답을 만드는 중인 대화는 삭제할 수 없습니다.' }, { status: 409 }),
    ),
  );
  const onDeleted = vi.fn();
  render(<Top onDeleted={onDeleted} />);
  const dialog = await askToDelete('둘째 대화');
  await userEvent.click(within(dialog).getByRole('button', { name: '삭제' }));
  expect(await within(dialog).findByRole('alert')).toHaveTextContent(
    '답을 만드는 중이라 지금은 삭제할 수 없습니다.',
  );
  expect(onDeleted).not.toHaveBeenCalled();
  expect(screen.getByRole('dialog', { name: '대화 삭제' })).toBeInTheDocument();
});

test('desktop navigation shows existing history and new chat without a popup or folders', async () => {
  const onPick = vi.fn();
  const onNew = vi.fn();
  render(<Top onPick={onPick} onNew={onNew} />);
  const sidebar = screen.getByRole('complementary', { name: '대화' });
  expect(within(sidebar).getByRole('link', { name: '프로젝트 목록' })).toHaveAttribute('href', '/');
  expect(within(sidebar).getAllByRole('listitem')).toHaveLength(2);
  expect(screen.queryByRole('dialog')).toBeNull();
  await userEvent.click(within(sidebar).getByRole('button', { name: /^첫 대화(?! 삭제| 더보기)/ }));
  expect(onPick).toHaveBeenCalledWith('c1');
  await userEvent.click(within(sidebar).getByRole('button', { name: '새 대화' }));
  expect(onNew).toHaveBeenCalledOnce();
});
