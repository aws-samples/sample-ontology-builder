import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import { StewardChat } from './StewardChat';

const proposal = {
  summary: '같은 용어 둘을 하나로',
  changes: [{ kind: 'term.update', term: '이탈 유저', meaning: 'CHURN이면서 표준 유저' }],
  applies: ['change-doc'],
  replaces: ['change-dup'],
  decided: null as string | null,
  change_id: null as string | null,
  applied_version: null as number | null,
};
const said = { role: 'user', text: '이 문서 제안 정리해 줘', at: '', checks: [], proposal: null };
const check = {
  label: '이탈 유저',
  sql: 'SELECT 1',
  columns: ['이탈 유저'],
  rows: [['0']],
  error: '',
};
const chat = (status: string, messages: unknown[]) => ({
  id: 'chat-1',
  title: 'memo.md',
  status,
  error: '',
  about: { kind: 'document', id: 'd1', title: 'memo.md' },
  knowledge_version: 14,
  updated_at: '2026-09-24T10:00:00Z',
  messages,
});
const reply = (decided: typeof proposal) => ({
  role: 'assistant',
  text: '겹치는 대기 변경을 묶었습니다. 반영할까요?',
  at: '',
  checks: [check],
  proposal: decided,
});
const waiting = (id: string, title: string) => ({
  id,
  title,
  changes: [],
  status: 'pending',
  author: 'bob',
  created_at: '',
  base_version: 14,
  applied_version: null,
  decided_by: null,
  origin: 'document:d1',
});

/** The steward's turn as AgentCore streams it. */
function streamed(events: unknown[]) {
  const text = events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join('');
  return new Response(
    new ReadableStream({
      start(controller) {
        const bytes = new TextEncoder().encode(text);
        // Split mid-line: a line may arrive across chunks.
        controller.enqueue(bytes.slice(0, 40));
        controller.enqueue(bytes.slice(40));
        controller.close();
      },
    }),
    { headers: { 'content-type': 'text/event-stream' } },
  );
}

afterEach(() => vi.unstubAllGlobals());

test('a conversation about a document streams, and an editor applies what it proposes', async () => {
  const sent: { url: string; body: unknown; session?: string }[] = [];
  let stored = chat('idle', [said, reply(proposal)]);
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === 'POST') {
        const headers = init.headers as Record<string, string>;
        sent.push({
          url,
          body: init.body && JSON.parse(String(init.body)),
          session: headers['X-Amzn-Bedrock-AgentCore-Runtime-Session-Id'],
        });
      }
      if (url === '/steward/invocations') {
        return streamed([
          { type: 'chat', chat: chat('thinking', [said]) },
          { type: 'tool', name: 'pending_changes' },
          { type: 'check', check },
          { type: 'text', text: '겹치는 대기 변경을 ' },
          { type: 'text', text: '묶었습니다. 반영할까요?' },
          { type: 'done', chat: chat('idle', [said, reply(proposal)]) },
        ]);
      }
      if (url.endsWith('/messages/1/apply')) {
        const applied = { ...proposal, decided: 'applied', applied_version: 15 };
        stored = chat('idle', [said, reply(applied)]);
        return Response.json(stored);
      }
      if (url.endsWith('/knowledge/changes')) {
        return Response.json({
          changes: [
            waiting('change-doc', "문서 'memo.md'에서 제안"),
            waiting('change-dup', '중복'),
          ],
        });
      }
      if (url.endsWith('/knowledge')) {
        return Response.json({
          version: { version: 14 },
          snapshot: { version: 14, tables: [], metrics: [] },
        });
      }
      if (url.endsWith('/knowledge/chats/chat-1')) return Response.json(stored);
      return Response.json({ chats: [] });
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <StewardChat
        projectId="p1"
        start={{ about: { kind: 'document', id: 'd1', title: 'memo.md' }, seed: '이 문서 ' }}
        canEdit
        embedded
        onClose={() => {}}
      />
    </QueryClientProvider>,
  );
  expect(screen.getByText('memo.md')).toBeInTheDocument();
  const box = screen.getByLabelText('지식 담당에게');
  await userEvent.type(box, '제안 정리해 줘{Enter}');

  expect(await screen.findByText('겹치는 대기 변경을 묶었습니다. 반영할까요?')).toBeInTheDocument();
  const [turn] = sent;
  expect(turn.body).toEqual({
    project_id: 'p1',
    message: '이 문서 제안 정리해 줘',
    chat_id: null,
    about: { kind: 'document', id: 'd1' },
  });
  expect(turn.session!.length).toBeGreaterThanOrEqual(33);
  expect(screen.getByText(/데이터로 확인 · 이탈 유저/)).toBeInTheDocument();
  expect(screen.getByText('용어 이탈 유저 수정')).toBeInTheDocument();
  expect(await screen.findByText("문서 'memo.md'에서 제안")).toBeInTheDocument();
  expect(screen.getByText('중복')).toBeInTheDocument();

  await userEvent.click(screen.getByRole('button', { name: '반영하기 (v15)' }));
  expect(await screen.findByText('지식 v15로 반영했습니다')).toBeInTheDocument();
  expect(sent[1].url).toBe('/api/projects/p1/knowledge/chats/chat-1/messages/1/apply');
});
