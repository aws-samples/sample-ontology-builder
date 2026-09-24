import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import { StewardChat } from './StewardChat';

const proposal = {
  summary: '이탈 유저 수 지표',
  changes: [{ kind: 'term.update', term: '이탈 유저', meaning: 'CHURN이면서 표준 유저' }],
  change_id: null as string | null,
};
const chat = (accepted: boolean) => ({
  id: 'chat-1',
  title: '이탈 유저 수',
  status: 'idle',
  error: '',
  about: { question_id: 'q1', question: '이탈 유저 수', reading: '' },
  knowledge_version: 14,
  updated_at: '2026-09-24T10:00:00Z',
  messages: [
    { role: 'user', text: 'CHURN + 표준 유저로 세요', at: '', checks: [], proposal: null },
    {
      role: 'assistant',
      text: '그 조건이면 0명입니다. 표준 유저는 CHURN과 겹치지 않는 것 같습니다.',
      at: '',
      checks: [
        { label: '이탈 유저', sql: 'SELECT 1', columns: ['이탈 유저'], rows: [['0']], error: '' },
      ],
      proposal: { ...proposal, change_id: accepted ? 'change-9' : null },
    },
  ],
});

afterEach(() => vi.unstubAllGlobals());

test('the steward answers with what it measured and a proposal, accepted into review', async () => {
  const sent: { url: string; body: unknown }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === 'POST')
        sent.push({ url, body: init.body && JSON.parse(String(init.body)) });
      if (url.endsWith('/knowledge/chats')) return Response.json(chat(false), { status: 202 });
      if (url.endsWith('/messages/1/accept')) return Response.json(chat(true));
      if (url.endsWith('/knowledge')) {
        return Response.json({
          version: { version: 14 },
          snapshot: { version: 14, tables: [], metrics: [] },
        });
      }
      return Response.json(chat(false));
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <StewardChat
        projectId="p1"
        start={{ questionId: 'q1', question: '이탈 유저 수', seed: "'이탈'은 " }}
        canEdit
        onClose={() => {}}
      />
    </QueryClientProvider>,
  );
  const box = screen.getByLabelText('지식 담당에게');
  expect(box).toHaveValue("'이탈'은 ");
  await userEvent.type(box, 'CHURN + 표준 유저로 세요{Enter}');

  expect(await screen.findByText(/그 조건이면 0명입니다/)).toBeInTheDocument();
  expect(sent[0]).toEqual({
    url: '/api/projects/p1/knowledge/chats',
    body: { message: "'이탈'은 CHURN + 표준 유저로 세요", question_id: 'q1' },
  });
  expect(screen.getByText(/데이터로 확인 · 이탈 유저/)).toBeInTheDocument();
  expect(screen.getByText('용어 이탈 유저 수정')).toBeInTheDocument();

  await userEvent.click(screen.getByRole('button', { name: '대기 변경으로 담기' }));
  expect(await screen.findByText(/검토 대기 중/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '지금 반영하기 (v15)' })).toBeInTheDocument();
});
