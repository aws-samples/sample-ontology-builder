import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import { StewardDock, useSteward } from './StewardDock';
import { StewardChat } from './StewardChat';
import { sideKnowledge, knowledgePage } from '../../test-knowledge';
import { waitUntil } from '../../test-wait';
import i18n from '../../i18n';

const proposal = {
  summary: '같은 용어 둘을 하나로',
  changes: [{ kind: 'term.update', term: '이탈 유저', meaning: 'CHURN이면서 표준 유저' }],
  applies: ['change-doc'],
  replaces: ['change-dup'],
  decided: null as string | null,
  change_id: null as string | null,
  applied_version: null as number | null,
};
const said = {
  role: 'user',
  text: '이 문서 제안 정리해 줘',
  at: '',
  checks: [],
  proposal: null,
  questions: [],
};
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
  questions: [],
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

test('a metric proposal shows the saved translation and the exact names being edited', async () => {
  const metric = {
    id: 'db.payments:amount',
    name: 'amount',
    label: '총 결제 금액',
    synonyms: ['매출액', '총매출'],
    i18n: { en: { label: 'Total payment amount', synonyms: ['Gross sales', 'Revenue'] } },
  };
  const stored = chat('idle', [
    {
      ...reply(proposal),
      checks: [],
      proposal: {
        ...proposal,
        decided: 'review',
        applies: [],
        replaces: [],
        changes: [
          { kind: 'metric.update', metric: metric.id, synonyms: ['총매출', '매출액', 'Turnover'] },
          { kind: 'metric.update', metric: metric.id, synonyms: ['인가된 새 명칭'] },
          {
            kind: 'form.set',
            target: 'metric',
            id: metric.id,
            lang: 'en',
            synonyms: ['Rental revenue'],
          },
        ],
      },
    },
  ]);
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      const side = sideKnowledge(url);
      if (side) return side;
      if (url.endsWith('/knowledge/pages'))
        return knowledgePage({
          version: { version: 14 },
          snapshot: { version: 14, tables: [], metrics: [metric] },
        });
      if (url.endsWith('/knowledge/chats/chat-1')) return Response.json(stored);
      return Response.json({ chats: [], changes: [] });
    }),
  );
  await i18n.changeLanguage('en');
  try {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <StewardChat
          projectId="p1"
          start={{}}
          canEdit
          chatId="chat-1"
          onChatId={vi.fn()}
          onDragStart={vi.fn()}
          onFold={vi.fn()}
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    );
    expect(
      await screen.findByText(
        'Metric Total payment amount: other names → Gross sales, Revenue, Turnover',
      ),
    ).toBeVisible();
    expect(
      screen.getByText('Metric Total payment amount: other names → 인가된 새 명칭'),
    ).toBeVisible();
    expect(
      screen.getByText(/Total payment amount: English wording edited.*Rental revenue/),
    ).toBeVisible();
    await act(() => i18n.changeLanguage('ko'));
    expect(screen.getByText(/지표 총 결제 금액.*총매출, 매출액/)).toBeVisible();
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});

/** Opens the steward about a document, as the document's detail does. */
function Opener() {
  const open = useSteward();
  return (
    <button
      type="button"
      onClick={() =>
        open({ about: { kind: 'document', id: 'd1', title: 'memo.md' }, seed: '이 문서 ' })
      }
    >
      open
    </button>
  );
}

test('stored and streamed host failures follow the reader language while conversation text stays intact', async () => {
  const stored = {
    ...chat('failed', [
      said,
      {
        ...reply(proposal),
        text: '문서 원문은 그대로 둡니다.',
        proposal: null,
        checks: [{ ...check, error: '[source.out_of_scope] Table source.private does not exist' }],
      },
    ]),
    error: '에이전트 실행을 완료하지 못했습니다.',
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      const side = sideKnowledge(url);
      if (side) return side;
      if (url === '/steward/invocations')
        return streamed([
          { type: 'chat', chat: stored },
          {
            type: 'error',
            status: 409,
            message: '지식 버전이 바뀌었습니다. 새 질문에서 다시 확인해 주세요.',
          },
        ]);
      if (url.endsWith('/knowledge/chats/chat-1')) return Response.json(stored);
      if (url.endsWith('/knowledge/changes?status=pending')) return Response.json({ changes: [] });
      return Response.json({ chats: [] });
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <StewardDock projectId="p1" canEdit>
        <Opener />
      </StewardDock>
    </QueryClientProvider>,
  );
  await userEvent.click(screen.getByRole('button', { name: 'open' }));
  await userEvent.type(screen.getByLabelText('Knoria AI에게'), '확인{Enter}');
  await screen.findByText('지식 버전이 바뀌었습니다. 새 질문에서 다시 확인해 주세요.');
  try {
    for (const [language, failed, changed, outside] of [
      [
        'en',
        'The agent could not complete its run.',
        'The knowledge version changed. Please ask a new question to check again.',
        'That table is outside what you can read.',
      ],
      [
        'ja',
        'エージェントの実行を完了できませんでした。',
        'ナレッジのバージョンが変わりました。新しい質問で再度確認してください。',
        '読める範囲の外のテーブルです。',
      ],
    ]) {
      await act(() => i18n.changeLanguage(language));
      expect(document.querySelector('.steward-check-error')).toHaveTextContent(outside);
      expect(
        screen
          .getAllByRole('alert')
          .map((node) => node.textContent)
          .join('\n'),
      ).toContain(failed);
      expect(screen.getByText(changed)).toBeInTheDocument();
      expect(screen.getByText('문서 원문은 그대로 둡니다.')).toBeInTheDocument();
      expect(screen.getByText(said.text)).toBeInTheDocument();
    }
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});

test('a conversation about a document streams, and an editor applies what it proposes', async () => {
  const sent: { url: string; body: unknown; session?: string }[] = [];
  let stored = chat('idle', [said, reply(proposal)]);
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const side = sideKnowledge(url);
      if (side) return side;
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
      if (url.endsWith('/knowledge/changes?status=pending')) {
        return Response.json({
          changes: [
            waiting('change-doc', "문서 'memo.md'에서 제안"),
            waiting('change-dup', '중복'),
          ],
        });
      }
      if (url.endsWith('/knowledge/pages')) {
        return knowledgePage({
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
      <StewardDock projectId="p1" canEdit>
        <Opener />
      </StewardDock>
    </QueryClientProvider>,
  );
  await userEvent.click(screen.getByRole('button', { name: 'open' }));

  expect(screen.getByText('memo.md')).toBeInTheDocument();
  const box = screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Knoria AI에게' });
  expect(box).toHaveFocus();
  expect(box.selectionStart).toBe('이 문서 '.length);
  expect(box.selectionEnd).toBe('이 문서 '.length);
  await userEvent.keyboard('제안 정리해 줘{Enter}');

  expect(await screen.findByText('겹치는 대기 변경을 묶었습니다. 반영할까요?')).toBeInTheDocument();
  // Said once, whole, when the turn ends; not as it streamed.
  expect(
    await screen.findByText('Knoria AI의 답: 겹치는 대기 변경을 묶었습니다. 반영할까요?'),
  ).toHaveAttribute('role', 'status');
  expect(
    screen.queryByText('겹치는 대기 변경을', { exact: false, selector: '[aria-live]' }),
  ).toBeNull();
  const [turn] = sent;
  expect(turn.body).toEqual({
    response_language: 'ko',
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

  await userEvent.click(screen.getByRole('button', { name: '적용하기 (v15)' }));
  expect(await screen.findByText('지식 v15로 적용했습니다')).toBeInTheDocument();
  expect(sent[1].url).toBe('/api/projects/p1/knowledge/chats/chat-1/messages/1/apply');
});

test("the steward asks with choices; a pick, or the person's own words, is the answer", async () => {
  const bodies: { message: string; chat_id: string | null }[] = [];
  const asked = {
    ...chat('idle', [
      said,
      {
        role: 'assistant',
        text: '**두 문서**가 같은 관계를 다른 이름으로 제안했습니다.',
        at: '',
        checks: [],
        proposal: null,
        questions: [
          {
            question: '관계 이름을 무엇으로 통일할까요?',
            header: '관계 이름',
            multiple: false,
            options: [
              { label: 'released_in', description: '출시된다' },
              { label: 'belongs_to_game', description: '게임에 속한다' },
            ],
          },
        ],
      },
    ]),
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const side = sideKnowledge(url);
      if (side) return side;
      if (url === '/steward/invocations') {
        bodies.push(JSON.parse(String(init!.body)));
        return streamed([
          { type: 'chat', chat: chat('thinking', [said]) },
          { type: 'done', chat: asked },
        ]);
      }
      if (url.endsWith('/knowledge/chats/chat-1')) return Response.json(asked);
      if (url.endsWith('/knowledge/changes?status=pending')) return Response.json({ changes: [] });
      return Response.json({ chats: [] });
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <StewardDock projectId="p1" canEdit>
        <Opener />
      </StewardDock>
    </QueryClientProvider>,
  );
  await userEvent.click(screen.getByRole('button', { name: 'open' }));
  await userEvent.type(screen.getByLabelText('Knoria AI에게'), '캐릭터{Enter}');

  // Markdown is drawn, not shown as asterisks.
  expect(await screen.findByText('두 문서', { selector: 'strong' })).toBeInTheDocument();
  const answer = screen.getByRole('button', { name: '답하기' });
  expect(answer).toBeDisabled();
  await userEvent.click(screen.getByRole('button', { name: /released_in/ }));
  await userEvent.click(answer);
  expect(bodies[1]).toEqual(
    expect.objectContaining({ message: '관계 이름: released_in', chat_id: 'chat-1' }),
  );
});

test('the steward folds to its mark and opens again with the conversation kept', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ chats: [], changes: [] })),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <StewardDock projectId="p1" canEdit>
        <Opener />
      </StewardDock>
    </QueryClientProvider>,
  );
  await userEvent.click(screen.getByRole('button', { name: 'open' }));
  const box = screen.getByLabelText('Knoria AI에게');
  await userEvent.type(box, '쓰던 말');
  await userEvent.click(screen.getByRole('button', { name: '접기' }));
  expect(screen.queryByLabelText('Knoria AI에게')).not.toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Knoria AI 펼치기' }));
  expect(screen.getByLabelText('Knoria AI에게')).toHaveValue('이 문서 쓰던 말');
});

test('what the person says shows at once and the box empties, before the steward answers', async () => {
  let answer: (response: Response) => void = () => {};
  const heard = chat('thinking', [{ ...said, text: '이 문서 왜 이러는 건데' }]);
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      const side = sideKnowledge(url);
      if (side) return side;
      if (url === '/steward/invocations') return new Promise<Response>((r) => (answer = r));
      if (url.endsWith('/knowledge/chats/chat-1')) return Response.json(heard);
      return Response.json({ chats: [], changes: [] });
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <StewardDock projectId="p1" canEdit>
        <Opener />
      </StewardDock>
    </QueryClientProvider>,
  );
  await userEvent.click(screen.getByRole('button', { name: 'open' }));
  const box = screen.getByLabelText('Knoria AI에게');
  await userEvent.type(box, '왜 이러는 건데{Enter}');
  expect(box).toHaveValue('');
  expect(screen.getByText('이 문서 왜 이러는 건데')).toBeInTheDocument();
  expect(screen.getByText('Knoria AI에게 전하는 중')).toHaveAttribute('role', 'status');
  answer(streamed([{ type: 'chat', chat: heard }]));
  // Heard: the recorded conversation shows it, once, and no longer the words sent.
  await waitUntil(() => expect(screen.queryByText('Knoria AI에게 전하는 중')).toBeNull());
  expect(screen.getAllByText('이 문서 왜 이러는 건데')).toHaveLength(1);
});
