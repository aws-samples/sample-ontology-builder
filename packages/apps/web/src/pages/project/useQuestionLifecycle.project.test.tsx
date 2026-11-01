import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { resumeAgent, type AgentTurn } from '../../lib/agentChat';
import type { LiveTurn } from '../../lib/agentProgress';
import { questionsApi, type Question } from '../../lib/questions';
import { keys } from '../../lib/query-keys';
import { conversationEpoch } from '../../lib/conversation-read';
import { useQuestionLifecycle } from './useQuestionLifecycle';

// The screen kept while the project changes under it (REVIEW 4b350ef47 #2): a stream of
// project A writes only A's cache, and the screen showing B is told nothing of it.
const noop = () => {};
const parent: Question = {
  id: 'scope-turn',
  conversation_id: 'conversation-a',
  question: 'A 프로젝트의 매장 수',
  asked_at: new Date().toISOString(),
  finished_at: null,
  status: 'running',
  response_language: 'ko',
  error: '',
  term_answer: null,
  knowledge_added: null,
  remembered: [],
  answer: null,
};
const turn: AgentTurn = {
  id: parent.id,
  conversation_id: parent.conversation_id,
  status: 'running',
  cancel_requested: false,
  created_at: parent.asked_at,
  finished_at: null,
  model_id: 'synthetic',
  calls: [],
  question_ids: [],
  model_calls: 0,
  input_tokens: 0,
  output_tokens: 0,
  model_usd: 0,
  revision: 1,
  withheld: '',
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

test("a project's stream never writes another project's cache when the screen changes project", async () => {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const fetch = vi.fn(
    async () =>
      new Response(new ReadableStream<Uint8Array>({ start: (c) => void (controller = c) }), {
        headers: { 'content-type': 'text/event-stream' },
      }),
  );
  vi.stubGlobal('fetch', fetch);
  vi.spyOn(questionsApi, 'question').mockResolvedValue(parent);
  vi.spyOn(questionsApi, 'conversations').mockResolvedValue({ conversations: [] });
  vi.spyOn(questionsApi, 'inConversation').mockResolvedValue({ questions: [parent] });
  const client = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity, retry: false, refetchOnWindowFocus: false } },
  });
  client.setQueryData(keys.conversations('project-a'), { conversations: [] });
  client.setQueryData(keys.conversations('project-b'), { conversations: [] });
  client.setQueryData(keys.conversation('project-a', parent.conversation_id), {
    questions: [parent],
  });
  client.setQueryData(keys.agentTurns('project-a', parent.conversation_id), { turns: [turn] });
  client.setQueryData(keys.agentTurns('project-b', null), { turns: [] });
  const shown: { project: string; live: Record<string, LiveTurn> }[] = [];
  function Page({ project }: { project: string }) {
    const lifecycle = useQuestionLifecycle({
      projectId: project,
      enabled: true,
      current: project === 'project-a' ? parent.conversation_id : null,
      setCurrent: noop,
      model: 'synthetic',
      setText: noop,
      useAgent: true,
    });
    shown.push({ project, live: lifecycle.live });
    return null;
  }
  const page = (project: string) => (
    <QueryClientProvider client={client}>
      <Page project={project} />
    </QueryClientProvider>
  );
  const view = render(page('project-a'));
  await waitFor(() => expect(fetch).toHaveBeenCalledOnce());
  // Another observer of A's stream: what goes on reading it once the screen left A.
  const other = {
    accessEpoch: conversationEpoch(client, 'project-a', parent.conversation_id),
    live: vi.fn(),
    agent: vi.fn(),
    changed: noop,
    ended: vi.fn(),
  };
  const done = resumeAgent('project-a', parent, other);
  const send = async (event: object) =>
    act(async () => {
      controller.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(event)}\n\n`));
    });
  const read = (project: string) =>
    client.getQueryData<{ turns: AgentTurn[] }>(keys.agentTurns(project, parent.conversation_id));
  const progress = (sequence: number) => ({
    type: 'progress',
    turn_id: parent.id,
    sequence,
    step: 'reading_data',
    text: `A 단계 ${sequence}`,
    words: {},
    language: 'ko',
    started_at: parent.asked_at,
    finished_at: null,
    elapsed_ms: 1,
    turn_elapsed_ms: 1,
    finished: false,
    first_result_ms: null,
    total_ms: null,
    history: [],
  });

  await send({ type: 'agent_turn', turn: { ...turn, revision: 2, draft: 'A의 처음 진행' } });
  await send(progress(1));
  await waitFor(() => expect(read('project-a')?.turns[0].revision).toBe(2));
  expect(shown.at(-1)!.live[parent.id]?.progress?.sequence).toBe(1);

  view.rerender(page('project-b'));
  await send({ type: 'agent_turn', turn: { ...turn, revision: 3, draft: 'A에서 이어지는 진행' } });
  await send(progress(2));
  await act(async () => {});
  // Nothing of A's in B, on the cache or on the screen; A's stream goes on for the others.
  expect(read('project-b')).toBeUndefined();
  expect(client.getQueryData(keys.agentTurns('project-b', null))).toEqual({ turns: [] });
  expect(shown.at(-1)!.project).toBe('project-b');
  expect(shown.at(-1)!.live).toEqual({});
  expect(other.agent).toHaveBeenLastCalledWith(expect.objectContaining({ revision: 3 }));
  expect(fetch).toHaveBeenCalledOnce();

  // Back to A: the screen joins A's stream again and is told what it said meanwhile.
  view.rerender(page('project-a'));
  await waitFor(() => expect(read('project-a')?.turns[0].revision).toBe(3));
  await waitFor(() => expect(shown.at(-1)!.live[parent.id]?.progress?.sequence).toBe(2));
  expect(fetch).toHaveBeenCalledOnce();

  await send({ type: 'done', question_id: parent.id });
  await act(async () => {
    controller.close();
    await done;
  });
  expect(other.ended).toHaveBeenCalledOnce();
  view.unmount();
  client.clear();
});
