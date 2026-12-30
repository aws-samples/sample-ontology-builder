import { expect, type Page } from '@playwright/test';
import type { CurrentCalculation, PublishedAnswerSection } from '../src/lib/agentChat';
import type { ProgressEvent } from '../src/lib/agentProgress';
import { routeRuntime } from './runtime';
import { agentChatOn, showcase, showcaseSnapshot } from './showcase';

/** What a page's stream of an agent turn is told through, from a test. */
export type Channel = {
  agentEvent: (event: unknown) => void;
  agentDisconnect: () => void;
  agentConnections: number;
};

/** A project whose one conversation has just asked `question`: its turn runs, and goes on as
 * the test says (the stream's events, what a read of the conversation returns). `tables`: what
 * its knowledge has besides the showcase's own. */
export async function conversation(
  page: Page,
  question = '어제 표준 AU / 사업 AU 알려줘',
  { tables = [] as typeof showcaseSnapshot.tables } = {},
) {
  const created = await page.request.post('/api/projects', {
    data: { name: 'Agent conversation' },
  });
  const { id } = await created.json();
  await showcase(page, id, { tables });
  await agentChatOn(page, id);
  const root = {
    id: 'turn-original',
    conversation_id: 'agent-conversation',
    question,
    status: 'running',
    response_language: 'ko',
    asked_at: new Date().toISOString(),
    finished_at: null,
    answer: null,
    error: '',
    term_answer: null,
    knowledge_added: null,
    parts: [] as string[],
  };
  const turn = {
    id: root.id,
    conversation_id: root.conversation_id,
    status: 'running',
    cancel_requested: false,
    created_at: root.asked_at,
    finished_at: null,
    model_id: 'claude',
    calls: [] as { id: string; name: string; status: string; elapsed_ms: number }[],
    question_ids: [] as string[],
    model_calls: 0,
    input_tokens: 0,
    output_tokens: 0,
    model_usd: 0,
    withheld: '',
    revision: 0,
    draft: '',
    progress_detail: null as ProgressEvent | null,
    published_sections: [] as PublishedAnswerSection[],
    current_plans: [] as CurrentCalculation[],
    calculation_previews: [] as {
      part_id: string;
      call_id: string;
      preview_id: string;
      ready_at: string;
    }[],
    narration: [] as { sequence: number; source: 'agent' | 'host'; kind: string; text: string }[],
    progress: [{ sequence: 1, phase: 'understand', call_id: '', stage: '', step: '' }],
  };
  const answer = {
    question: '어제 사업활성유저수(AU)는 얼마야?',
    status: 'answered',
    columns: ['사업 AU'],
    column_types: ['bigint'],
    rows: [['12']],
    sql: 'SELECT COUNT(*) AS active_users FROM shop.sessions',
    spec: null,
    notes: [],
    message: '',
    clarification: null,
    knowledge_version: 12,
    elapsed_ms: {},
    scanned_bytes: 0,
  };
  const child = {
    ...root,
    id: 'query-business',
    question: answer.question,
    agent_turn_id: root.id,
    status: 'answered',
    answer,
    parts: [],
  };
  let questions: unknown[] = [root];
  let currentTurn: unknown = turn;
  // Turns of the same conversation from before this one.
  let earlier: unknown[] = [];
  let posts = 0;
  await page.route(`**/api/projects/${id}/chat/turns`, (route) => {
    posts++;
    return route.fulfill({ status: 202, json: { turn, question: root } });
  });
  await page.route(
    `**/api/projects/${id}/chat/conversations/agent-conversation/questions`,
    (route) => route.fulfill({ json: { questions } }),
  );
  await page.route(`**/api/projects/${id}/chat/conversations/agent-conversation/turns`, (route) =>
    route.fulfill({ json: { turns: [...earlier, currentTurn] } }),
  );
  await page.route(`**/api/projects/${id}/chat/questions/*`, (route) =>
    route.fulfill({
      json:
        questions.find((item) =>
          route
            .request()
            .url()
            .endsWith((item as { id: string }).id),
        ) ?? (route.request().url().endsWith(child.id) ? child : questions[0]),
    }),
  );
  const runtime = await routeRuntime(page, (route) => route.abort());
  // A real browser ReadableStream: keep the connection open between events so the test
  // can observe text/progress before completion, and interrupt/reconnect the same turn.
  await page.addInitScript(() => {
    const original = window.fetch.bind(window);
    const channel = window as unknown as Channel;
    channel.agentConnections = 0;
    window.fetch = (input, init) => {
      const url = input instanceof Request ? input.url : String(input);
      // Waking the runtime is no connection: routeRuntime answers and counts it.
      if (!url.includes('/answerer/') || JSON.parse(String(init?.body)).action === 'wake')
        return original(input, init);
      channel.agentConnections++;
      const stream = new ReadableStream({
        start(controller) {
          channel.agentEvent = (event) => {
            controller.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(event)}\n\n`));
            if ((event as { type?: string }).type === 'done') controller.close();
          };
          channel.agentDisconnect = () => controller.error(new TypeError('connection interrupted'));
        },
      });
      return Promise.resolve(
        new Response(stream, { headers: { 'content-type': 'text/event-stream' } }),
      );
    };
  });
  let lastProgress: ProgressEvent | undefined;
  const emit = async (event: unknown) => {
    if ((event as { type?: string }).type === 'progress') lastProgress = event as ProgressEvent;
    await page.evaluate((event) => (window as unknown as Channel).agentEvent(event), event);
  };
  const progress = async (patch: Partial<typeof turn>, withResult = false) => {
    Object.assign(turn, patch, { revision: turn.revision + 1 });
    currentTurn = { ...turn };
    if (withResult) questions = [root, child];
    await emit({ type: 'agent_turn', turn });
  };
  const finish = async (
    results: unknown[] = [child],
    message = '확인한 **사업 AU는 12명**입니다.',
    listedResults: unknown[] = results,
  ) => {
    const final = {
      ...root,
      status: 'chat',
      parts: results.map((result) => (result as { id: string }).id),
      answer: {
        ...answer,
        status: 'chat',
        message,
        rows: [],
        columns: [],
        sql: '',
      },
    };
    questions = [final, ...listedResults];
    const finished = new Date().toISOString();
    await progress({
      status: 'completed',
      draft: '',
      current_plans: [],
      progress_detail: lastProgress
        ? {
            ...lastProgress,
            finished: true,
            finished_at: finished,
            history: lastProgress.history.map((step) => ({
              ...step,
              finished_at: step.finished_at ?? finished,
            })),
          }
        : null,
    });
    await emit({ type: 'answer', question_id: root.id, question: final, answer: final.answer });
    await emit({ type: 'done', question_id: root.id });
    return final;
  };
  const clean = () =>
    page.request.delete(`/api/projects/${id}`, { data: { confirm: 'Agent conversation' } });
  const box = page.getByLabel('질문', { exact: true });
  // A test's own finally runs only once this returns: a failed opening removes the project
  // here, or it stays behind for the specs that expect no projects at all.
  try {
    await page.goto(`/projects/${id}`);
    await expect(box).toBeEnabled();
    await box.fill(root.question);
    await box.press('Enter');
    await expect
      .poll(() => page.evaluate(() => (window as unknown as Channel).agentConnections))
      .toBe(1);
    await emit({ type: 'agent_turn', turn });
  } catch (error) {
    await clean();
    throw error;
  }
  return {
    id,
    root,
    turn,
    child,
    box,
    emit,
    progress,
    finish,
    posts: () => posts,
    wakes: runtime.wakes,
    setQuestions: (next: unknown[]) => {
      questions = next;
    },
    setEarlier: (next: unknown[]) => {
      earlier = next;
    },
    clean,
  };
}

/** A minute later its reader comes back to the page, which reads again what may have changed. */
export const again = (page: Page) =>
  page.evaluate(() => {
    const now = Date.now.bind(Date);
    Date.now = () => now() + 60_000;
    document.dispatchEvent(new Event('visibilitychange', { bubbles: true }));
  });
