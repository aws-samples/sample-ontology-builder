import {
  agentCurrentStep,
  agentWorking,
  answerExplorer,
  conversationHistory,
  knowledgeDeck,
} from './conversation-navigation';
import { expect, test, type Page } from '@playwright/test';
import { routeRuntime } from './runtime';
import { agentChatOn, showcase } from './showcase';
import type { CurrentCalculation, PublishedAnswerSection } from '../src/lib/agentChat';
import type { ProgressEvent } from '../src/lib/agentProgress';

type Channel = {
  agentEvent: (event: unknown) => void;
  agentDisconnect: () => void;
  agentConnections: number;
};

/** How the turn went, as the answer's 자세히 보기 shows it: opened from the settled line. */
async function openProgress(page: Page) {
  const line = page.locator('button.current-stage-settled').first();
  await expect(line).toBeVisible();
  await line.click();
  const explorer = answerExplorer(page);
  await expect(explorer).toBeVisible();
  await expect(explorer.getByRole('tab', { name: '이 답을 만든 과정' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  const section = explorer.getByRole('region', { name: '진행 흐름' });
  await expect(section.getByRole('button', { name: /진행 흐름/ })).toHaveAttribute(
    'aria-expanded',
    'true',
  );
  return section;
}

async function conversation(page: Page, question = '어제 표준 AU / 사업 AU 알려줘') {
  const created = await page.request.post('/api/projects', {
    data: { name: 'Agent conversation' },
  });
  const { id } = await created.json();
  await showcase(page, id);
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
    route.fulfill({ json: { turns: [currentTurn] } }),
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
    clean,
  };
}

test('one user message owns its progress, streamed words and data results', async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const c = await conversation(page);
  try {
    const thread = page.locator('.question-thread');
    // The answer's progress says the work is under way, before the stream tells a step.
    const names = agentWorking(thread);
    await expect(names).toBeVisible();
    await expect(thread.locator('.question-progress-steps')).toHaveCount(0);
    await expect(thread.getByText('도구 0회')).toHaveCount(0);
    await expect(thread.getByRole('button', { name: '이어서 보기' })).toHaveCount(0);
    await c.progress(
      {
        calls: [
          { id: 'definition', name: 'list_metrics', status: 'completed', elapsed_ms: 200 },
          { id: 'calculation', name: 'ask', status: 'running', elapsed_ms: 0 },
        ],
        question_ids: [c.child.id],
        progress: [
          ...c.turn.progress,
          { sequence: 2, phase: 'knowledge', call_id: 'definition', stage: '', step: '' },
          {
            sequence: 3,
            phase: 'query',
            call_id: 'calculation',
            stage: 'queryspec',
            step: 'query',
          },
        ],
      },
      true,
    );
    await expect(names).toBeVisible();
    await expect(thread.locator('.qa-question')).toHaveText([c.root.question]);
    await expect(thread.locator('.agent-results')).toHaveCount(0);
    await page.screenshot({
      path: info.outputPath('progress-desktop.png'),
      animations: 'disabled',
    });

    await c.progress({ draft: '확인한 **사업 AU는' });
    await expect(thread.locator('.agent-response')).toHaveCount(0);
    await c.progress({ draft: '확인한 **사업 AU는 12명**입니다.' });
    await expect(thread.locator('.agent-response')).toHaveCount(0);
    await expect(thread.locator('.agent-results')).toHaveCount(0);
    await c.finish();
    await expect(thread.locator('.agent-response')).toHaveCount(0);
    await expect(thread.locator('.answer-chat-text strong')).toHaveText('사업 AU는 12명');
    await expect(thread.locator('.agent-results .answer-figure strong')).toHaveText('12');
    const response = await thread.locator('.answer-chat-text').boundingBox();
    const results = await thread.locator('.agent-results').boundingBox();
    expect(response!.y).toBeGreaterThan(results!.y + results!.height);
    await expect(thread.locator('.qa-question')).toHaveText([c.root.question]);
    expect(c.posts()).toBe(1);

    // A multi-line draft grows only the composer. The preceding answer remains above
    // its boundary, and the complete-data desk is still available on its result.
    await c.box.fill('다음 질문의 조건을 적습니다.\n'.repeat(8));
    const [threadBox, composerBox] = await Promise.all([
      thread.boundingBox(),
      page.locator('.question-composer').boundingBox(),
    ]);
    expect(composerBox!.y - (threadBox!.y + threadBox!.height)).toBeGreaterThanOrEqual(12);
    expect(composerBox!.y + composerBox!.height).toBeLessThanOrEqual(1000);
    await page.screenshot({
      path: info.outputPath('conversation-desktop.png'),
      animations: 'disabled',
    });
    await thread.locator('.answer-evidence > button').click();
    await expect(answerExplorer(page)).toBeVisible();
  } finally {
    await c.clean();
  }
});

test('choosing a service continues the original request without another user bubble', async ({
  page,
}) => {
  const c = await conversation(page);
  try {
    const clarification = {
      kind: 'choice',
      term: '서비스',
      question: '어느 서비스의 두 지표를 확인할까요?',
      options: [
        {
          label: '알파 서비스',
          description: '알파의 표준 AU와 사업 AU',
          meaning: '알파의 두 지표',
          refers: [],
        },
        {
          label: '베타 서비스',
          description: '베타의 표준 AU와 사업 AU',
          meaning: '베타의 두 지표',
          refers: [],
        },
      ],
    };
    const choice = {
      ...c.root,
      parts: [],
      status: 'needs_clarification',
      answer: {
        ...c.child.answer,
        status: 'needs_clarification',
        rows: [],
        columns: [],
        sql: '',
        clarification,
      },
    };
    c.setQuestions([choice]);
    await c.progress({
      status: 'completed',
      calls: [{ id: 'choose-service', name: 'clarify', status: 'completed', elapsed_ms: 200 }],
    });
    await c.emit({
      type: 'answer',
      question_id: c.root.id,
      question: choice,
      answer: choice.answer,
    });
    await c.emit({ type: 'done', question_id: c.root.id });

    const next = {
      ...c.root,
      id: 'turn-chosen-service',
      parts: [],
      term_answer: { question_id: c.root.id, option: 0, text: null, remember: false },
    };
    const nextTurn = {
      ...c.turn,
      id: next.id,
      status: 'running',
      calls: [],
      question_ids: [],
      revision: 1,
      draft: '',
      progress: [{ sequence: 1, phase: 'understand', call_id: '', stage: '', step: '' }],
    };
    let replyPosts = 0;
    await page.route(`**/api/projects/${c.id}/chat/turns`, (route) => {
      const body = route.request().postDataJSON();
      expect(body.question).toBe(c.root.question);
      expect(body.reply_to).toBe(c.root.id);
      expect(body.reply.option).toBe(0);
      replyPosts++;
      c.setQuestions([{ ...choice, status: 'clarified' }, next]);
      return route.fulfill({ status: 202, json: { turn: nextTurn, question: next } });
    });
    await page.getByRole('radio', { name: /알파 서비스/ }).press('Enter');
    await expect
      .poll(() => page.evaluate(() => (window as unknown as Channel).agentConnections))
      .toBe(2);
    await c.emit({
      type: 'agent_turn',
      turn: { ...nextTurn, draft: '알파 서비스 기준으로 확인했습니다.' },
    });
    await expect(page.getByText('알파 서비스 기준으로 확인했습니다.', { exact: true })).toHaveCount(
      0,
    );
    await expect(page.locator('.question-thread .qa-question')).toHaveText([c.root.question]);
    expect(replyPosts).toBe(1);
    const final = {
      ...next,
      status: 'chat',
      answer: {
        ...c.child.answer,
        status: 'chat',
        rows: [],
        columns: [],
        sql: '',
        message: '알파 서비스의 두 지표를 확인했습니다.',
      },
    };
    c.setQuestions([{ ...choice, status: 'clarified' }, final]);
    await c.emit({ type: 'agent_turn', turn: { ...nextTurn, status: 'completed', revision: 2 } });
    await c.emit({ type: 'answer', question_id: next.id, question: final, answer: final.answer });
    await c.emit({ type: 'done', question_id: next.id });
    await expect(
      page.getByText('알파 서비스의 두 지표를 확인했습니다.', { exact: true }),
    ).toBeVisible();
    await expect(page.locator('.question-thread .qa-question')).toHaveText([c.root.question]);
  } finally {
    await c.clean();
  }
});

test('reopening a running conversation keeps its draft and resumes the existing turn', async ({
  page,
}) => {
  const c = await conversation(page);
  try {
    await c.progress({ draft: '등록된 기준을 확인했습니다.' });
    await expect(page.locator('.agent-response')).toContainText('등록된 기준');
    await page.reload();
    await expect(page.locator('.agent-response')).toContainText('등록된 기준');
    await expect
      .poll(() => page.evaluate(() => (window as unknown as Channel).agentConnections))
      .toBe(1);
    expect(c.posts()).toBe(1);
    await c.finish();
    await expect(page.locator('.question-thread .qa-question')).toHaveText([c.root.question]);
  } finally {
    await c.clean();
  }
});

test('a broken connection offers recovery without resubmitting, including on a narrow screen', async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const c = await conversation(page);
  try {
    await c.progress({ draft: '지표를 확인했습니다.' });
    await page.evaluate(() => (window as unknown as Channel).agentDisconnect());
    const reconnect = page.getByRole('button', { name: '이어서 보기', exact: true });
    await expect(reconnect).toBeVisible();
    await reconnect.click();
    await expect
      .poll(() => page.evaluate(() => (window as unknown as Channel).agentConnections))
      .toBe(2);
    await c.progress({ draft: '지표와 결과를 확인했습니다.' });
    await expect(reconnect).toHaveCount(0);
    await c.finish();
    expect(c.posts()).toBe(1);
    await c.box.fill('다음 질문을 입력합니다.\n조건도 함께 적습니다.');
    const composer = await page.locator('.question-composer').boundingBox();
    expect(composer!.width).toBeLessThanOrEqual(390);
    expect(composer!.y + composer!.height).toBeLessThanOrEqual(844);
    await expect(page.locator('.question-composer .send-button')).toBeInViewport();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      390,
    );
    await page.screenshot({
      path: info.outputPath('conversation-mobile.png'),
      animations: 'disabled',
    });
    await page.setViewportSize({ width: 900, height: 700 });
    // The deck lives in the conversation sidebar (its drawer on a narrow screen).
    await knowledgeDeck(page);
    await expect(page.locator('.question-composer .send-button')).toBeInViewport();
    const tabletComposer = await page.locator('.question-composer').boundingBox();
    expect(tabletComposer!.y + tabletComposer!.height).toBeLessThanOrEqual(700);
  } finally {
    await c.clean();
  }
});

const usage = {
  kind: 'term',
  term: '평균 사용 기간',
  question: "'평균 사용 기간'은 어떤 값을 말하나요?",
  options: [
    {
      label: '평균 충전 사이클',
      description: '디바이스별 누적 충전 사이클 수의 평균',
      meaning: '평균 사용 기간은 디바이스의 평균 충전 사이클이다.',
      refers: [],
    },
    {
      label: '평균 배터리 건강도',
      description: '디바이스 배터리 건강도(%)의 평균',
      meaning: '평균 사용 기간은 배터리 건강도의 평균이다.',
      refers: [],
    },
    {
      label: '첫 기록일부터 마지막 기록일까지',
      description: '디바이스마다 기록된 기간의 평균 일수',
      meaning: '평균 사용 기간은 첫 기록일과 마지막 기록일 사이 일수의 평균이다.',
      refers: [],
    },
  ],
};

async function shoot(page: Page, path: (name: string) => string, name: string) {
  for (const [width, height] of [
    [1440, 1000],
    [390, 844],
  ]) {
    await page.setViewportSize({ width, height });
    // The card's whole question, its choices and its answer button, in the thread's scroll.
    const actions = page
      .locator(
        '.conversation-choices .clarify-actions, .conversation-choices .clarification-group > .scope-selection-footer',
      )
      .first();
    await actions.scrollIntoViewIfNeeded();
    await expect(actions.getByRole('button').first()).toBeInViewport();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width,
    );
    await page.screenshot({ path: path(`${name}-${width}.png`), animations: 'disabled' });
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
}

test("a calculation's word the engine asks back is answered on its card, under the user's turn", async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const c = await conversation(page);
  try {
    // The agent passed the calculation on; the engine split it and one part asks back.
    const split = { ...c.child, id: 'query-split', status: 'split', parts: ['query-part'] };
    const asked = {
      ...c.child,
      id: 'query-part',
      parent_id: split.id,
      question: '모델별 평균 사용 기간',
      status: 'needs_clarification',
      answer: {
        ...c.child.answer,
        status: 'needs_clarification',
        rows: [],
        columns: [],
        sql: '',
        clarification: usage,
      },
    };
    const root = {
      ...c.root,
      question: '모델별 평균 사용 기간을 알려줘',
      status: 'chat',
      parts: [split.id],
      answer: { ...asked.answer, status: 'chat', clarification: null, message: usage.question },
    };
    c.setQuestions([root, split, asked]);
    await c.progress({
      status: 'completed',
      calls: [
        { id: 'read', name: 'list_metrics', status: 'completed', elapsed_ms: 200 },
        { id: 'calculate', name: 'ask', status: 'completed', elapsed_ms: 900 },
      ],
      question_ids: [split.id],
    });
    await c.emit({ type: 'answer', question_id: root.id, question: root, answer: root.answer });
    await c.emit({ type: 'done', question_id: root.id });
    const thread = page.locator('.question-thread');
    const card = thread.locator('.conversation-choices .clarify');
    await expect(card.getByRole('radio')).toHaveCount(4);
    // Asked once, on the card: the turn does not repeat it in its own words.
    await expect(thread.getByText(usage.question)).toHaveCount(1);
    await expect(thread.locator('.qa-question')).toHaveText([root.question]);
    await shoot(page, (name) => info.outputPath(name), 'engine-choice');

    let replies = 0;
    await page.route(`**/api/projects/${c.id}/chat/turns`, (route) => {
      const body = route.request().postDataJSON();
      // The part's card continues the user's own request, not the part's wording.
      expect(body.question).toBe(root.question);
      expect(body.reply_to).toBe(asked.id);
      expect(body.reply).toMatchObject({ option: 0, remember: true });
      replies++;
      return route.fulfill({
        status: 202,
        json: {
          turn: { ...c.turn, id: 'turn-picked', status: 'running', question_ids: [], revision: 1 },
          question: {
            ...c.root,
            id: 'turn-picked',
            parts: [],
            answer: null,
            term_answer: { question_id: asked.id, option: 0, text: null, remember: true },
          },
        },
      });
    });
    await card.getByRole('radio', { name: /평균 충전 사이클/ }).click();
    await card.getByRole('checkbox', { name: /평균 사용 기간/ }).check();
    // One alone is answered where it stands: no steps, and no look over them.
    await expect(thread.getByRole('tab')).toHaveCount(0);
    await card.getByRole('button', { name: '답하기', exact: true }).click();
    await expect.poll(() => replies).toBe(1);
  } finally {
    await c.clean();
  }
});

test("the agent's own question about a word is choice buttons, and the word kept is said", async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const c = await conversation(page);
  try {
    const own = {
      kind: 'term',
      term: 'AU',
      question: "'AU'와 정확히 일치하는 정의는 없습니다. 어떤 지표를 말씀하시나요?",
      options: [
        {
          label: '일간 활성 사용자 수',
          description: '하루 동안 한 번 이상 접속한 서로 다른 사용자 수',
          meaning: '하루 동안 한 번 이상 접속한 서로 다른 사용자 수',
          refers: [],
        },
        {
          label: '월간 활성 사용자 수',
          description: '한 달 동안 한 번 이상 접속한 서로 다른 사용자 수',
          meaning: '한 달 동안 한 번 이상 접속한 서로 다른 사용자 수',
          refers: [],
        },
        {
          label: '표준 활성 유저 수',
          description: '서비스별 당일 접속한 고유 유저 수',
          meaning: '서비스별 당일 접속한 고유 유저 수',
          refers: [],
        },
      ],
    };
    const choice = {
      ...c.root,
      question: 'AU 정의가 뭐야',
      parts: [],
      status: 'needs_clarification',
      answer: {
        ...c.child.answer,
        status: 'needs_clarification',
        rows: [],
        columns: [],
        sql: '',
        clarification: own,
      },
    };
    c.setQuestions([choice]);
    await c.progress({
      status: 'completed',
      calls: [
        { id: 'read', name: 'list_metrics', status: 'completed', elapsed_ms: 200 },
        { id: 'ask-back', name: 'clarify', status: 'completed', elapsed_ms: 10 },
      ],
    });
    await c.emit({
      type: 'answer',
      question_id: c.root.id,
      question: choice,
      answer: choice.answer,
    });
    await c.emit({ type: 'done', question_id: c.root.id });
    const card = page.locator('.question-thread .clarify');
    await expect(card.getByRole('radio')).toHaveCount(4);
    await expect(card.getByRole('checkbox', { name: /AU/ })).toBeVisible();
    await shoot(page, (name) => info.outputPath(name), 'own-choice');

    const learned = {
      term: 'AU',
      meaning: '일간 활성 사용자 수: 하루 동안 한 번 이상 접속한 서로 다른 사용자 수',
      change_id: 'change-20261012000000000000-abcdef',
    };
    const next = {
      ...choice,
      id: 'turn-kept',
      status: 'chat',
      term_answer: { question_id: c.root.id, option: 0, text: null, remember: true },
      knowledge_added: learned,
      answer: {
        ...choice.answer,
        status: 'chat',
        clarification: null,
        message: '**일간 활성 사용자 수**는 하루 동안 한 번 이상 접속한 서로 다른 사용자 수입니다.',
      },
    };
    const nextTurn = {
      ...c.turn,
      id: next.id,
      status: 'completed',
      revision: 1,
      calls: [{ id: 'definition', name: 'get_metric', status: 'completed', elapsed_ms: 200 }],
    };
    await page.route(`**/api/projects/${c.id}/chat/turns`, (route) => {
      const body = route.request().postDataJSON();
      expect(body.reply_to).toBe(c.root.id);
      expect(body.question).toBe(choice.question);
      expect(body.reply).toMatchObject({ option: 0, remember: true });
      c.setQuestions([{ ...choice, status: 'clarified' }, next]);
      return route.fulfill({ status: 202, json: { turn: nextTurn, question: next } });
    });
    await card.getByRole('radio', { name: /일간 활성 사용자 수/ }).click();
    await card.getByRole('checkbox', { name: /AU/ }).check();
    await card.getByRole('button', { name: '답하기' }).click();
    await expect
      .poll(() => page.evaluate(() => (window as unknown as Channel).agentConnections))
      .toBe(2);
    await c.emit({ type: 'agent_turn', turn: nextTurn });
    await c.emit({ type: 'answer', question_id: next.id, question: next, answer: next.answer });
    await c.emit({ type: 'done', question_id: next.id });
    const kept = page.locator('.question-thread .knowledge-added');
    await expect(kept).toContainText('AU');
    await kept.scrollIntoViewIfNeeded();
    await page.screenshot({
      path: info.outputPath('own-choice-kept-1440.png'),
      animations: 'disabled',
    });
  } finally {
    await c.clean();
  }
});

test('thinking uses the Knoria mark without changing layout and keeps all steps in the final disclosure', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const c = await conversation(page);
  try {
    // The turn's persistent progress: one moving Knoria mark, on the one stage it is on
    // now, shown in place: the next stage replaces it where it stands.
    const work = page.locator('.agent-workspace[data-active]');
    const status = work.locator('.current-stage');
    const marks = status.locator('.thinking-mark');
    await expect(agentWorking(page)).toBeVisible();
    await expect(marks).toHaveCount(1);
    await expect(agentCurrentStep(page).locator('.thinking-mark img')).toHaveAttribute(
      'src',
      '/brand-mark.svg',
    );
    const before = await status.boundingBox();
    const light = marks.locator('.thinking-flow line').first();
    await expect(light).toHaveCSS('animation-name', 'thinking-flow');
    // The light rests from 42% to 100% of each cycle. Two arbitrary wall-clock
    // samples can both land in that rest even while the animation is running.
    // Sample the existing CSS animation's moving interval without changing its rules.
    const offsets = await light.evaluate(async (el) => {
      const animation = el
        .getAnimations()
        .find((item) => item instanceof CSSAnimation && item.animationName === 'thinking-flow');
      if (!animation) throw new Error('The thinking light has no CSS animation');
      await animation.ready;
      if (animation.playState !== 'running') throw new Error('The thinking light is not running');
      animation.pause();
      await animation.ready;
      const { delay, duration } = animation.effect!.getTiming();
      if (typeof duration !== 'number') throw new Error('The thinking light has no duration');
      try {
        return [0.1, 0.3].map((phase) => {
          animation.currentTime = delay + duration * phase;
          return getComputedStyle(el).strokeDashoffset;
        });
      } finally {
        animation.play();
      }
    });
    expect(offsets[1]).not.toBe(offsets[0]);
    expect(await status.boundingBox()).toEqual(before);
    const progress = Array.from({ length: 9 }, (_, i) => ({
      sequence: i + 1,
      phase: i === 0 ? 'understand' : i % 2 ? 'knowledge' : 'documents',
      call_id: `read-${i}`,
      stage: '',
      step: '',
    }));
    for (const count of [3, 6, 9]) {
      await c.progress({ progress: progress.slice(0, count) });
      await expect(agentWorking(page)).toBeVisible();
      // The stage stays where it stands: one stage, never a row of them beside it.
      const now = (await status.boundingBox())!;
      expect(now.y).toBe(before!.y);
      expect(now.x).toBe(before!.x);
      expect(now.width).toBe(before!.width);
      // These stages say one line each: the box neither grows nor leaves an empty band.
      expect(now.height).toBeCloseTo(before!.height, 0);
      await expect(work.locator('.current-stage-item[data-current]')).toHaveCount(1);
      await expect(marks).toHaveCount(1);
    }
    await expect(agentCurrentStep(page)).toContainText('문서 확인');
    await page.screenshot({ path: '/tmp/knoria-chat-live-activity.png' });
    await expect(page.locator('.current-stage')).toHaveCount(1);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await expect(marks.locator('.thinking-light')).toBeHidden();
    await expect(light).toHaveCSS('animation-name', 'none');
    await c.finish();
    await expect(agentWorking(page)).toHaveCount(0);
    await expect(page.locator('.current-stage .thinking-mark')).toHaveCount(0);
    await expect(page.locator('.current-stage-settled')).toContainText('확인 완료 · 9단계');
    // No progress popup beside the reply: the steps are read in an answer's 자세히 보기.
    await expect(page.locator('.conversation-activity-entry[data-kind=process]')).toHaveCount(0);
    // The work settles to its line under what it showed (time order: the cards, then it).
    const cards = (await page.locator('.agent-results').boundingBox())!;
    expect((await page.locator('.current-stage-settled').boundingBox())!.y).toBeGreaterThan(
      cards.y + cards.height,
    );
  } finally {
    await c.clean();
  }
});

test('certified results appear above persistent progress and before the final reply', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const c = await conversation(page);
  try {
    const at = new Date().toISOString();
    const history: Record<string, unknown>[] = [];
    const say = async (sequence: number, step: string) => {
      history.forEach((s) => {
        s.finished_at = at;
      });
      const current = {
        sequence,
        step,
        text: step,
        words: {},
        started_at: at,
        finished_at: null,
        elapsed_ms: 500,
      };
      history.push(current);
      await c.emit({
        type: 'progress',
        turn_id: c.root.id,
        language: 'ko',
        ...current,
        history,
        finished: false,
        turn_elapsed_ms: 2000,
        first_result_ms: null,
        total_ms: null,
      });
    };
    await say(1, 'understanding');
    await say(2, 'reading_data');
    const standard = {
      ...c.child,
      id: 'query-standard',
      answer: { ...c.child.answer, columns: ['표준 AU'], rows: [['30']] },
    };
    await c.progress({ question_ids: [c.child.id, standard.id] }, true);
    const ready = (part: typeof c.child, index: number) =>
      c.emit({
        type: 'result_ready',
        turn_id: c.root.id,
        part_id: part.id,
        call_id: 'calculation',
        index,
        of: 2,
        ready_at: at,
        elapsed_ms: 2000,
        question: part,
      });
    await ready(c.child, 1);
    await ready(standard, 0);
    await ready(c.child, 1);
    await expect(page.locator('.agent-results [data-certified-result]')).toHaveCount(2);
    await expect(page.locator('.agent-results .answer-figure strong')).toHaveText(['12', '30']);
    await page.locator('.agent-results').evaluate((root) => {
      const figures = [...root.querySelectorAll('.answer-figure strong')];
      const audit = { removed: 0 };
      (window as unknown as { resultContinuity: typeof audit }).resultContinuity = audit;
      new MutationObserver((records) => {
        for (const record of records)
          for (const removed of record.removedNodes)
            if (figures.some((figure) => removed === figure || removed.contains(figure)))
              audit.removed++;
      }).observe(root.closest('.question-thread')!, { childList: true, subtree: true });
    });
    const retainedFigures = await page
      .locator('.agent-results .answer-figure strong')
      .elementHandles();
    await say(3, 'reviewing_results');
    await say(4, 'composing');
    await c.progress({ draft: '확인한 **사업 AU는 12명**입니다.' });
    await expect(page.locator('.agent-response')).toHaveCount(0);
    await expect(agentWorking(page)).toBeVisible();
    await expect(page.locator('.agent-results [data-certified-result]')).toHaveCount(2);
    await page.screenshot({ path: '/tmp/knoria-thinking-logo.png', animations: 'disabled' });
    await c.finish([standard, c.child]);
    await expect(agentWorking(page)).toHaveCount(0);
    // Cards already read keep their arrival order and their original DOM.
    await expect(page.locator('.agent-results .answer-figure strong')).toHaveText(['12', '30']);
    for (const figure of retainedFigures)
      expect(await figure.evaluate((node) => node.isConnected)).toBe(true);
    expect(
      await page.evaluate(
        () =>
          (window as unknown as { resultContinuity: { removed: number } }).resultContinuity.removed,
      ),
    ).toBe(0);
    // The finished turn reports the same figures above its reply, and folds the cards under it.
    const report = page.locator('.stored-report');
    await expect(report.locator('.report-counts dd')).toHaveText(['30', '12']);
    await expect(page.locator('.agent-results')).toBeHidden();
    const prose = await page.locator('.agent-answer-tail .agent-prose').boundingBox();
    const results = await report.boundingBox();
    const log = page.locator('button.current-stage-settled').first();
    expect(prose!.y).toBeGreaterThan(results!.y + results!.height);
    // The settled line comes last, under the reply it led to.
    expect((await log.boundingBox())!.y).toBeGreaterThan(prose!.y + prose!.height);
    const process = await openProgress(page);
    await expect(process.locator('.progress-timeline > li')).toHaveCount(4);
    await page.screenshot({ path: '/tmp/knoria-thinking-finished.png', animations: 'disabled' });
  } finally {
    await c.clean();
  }
});

for (const width of [1440, 390]) {
  test(`a visible result stays in place while its explanation arrives at ${width}px`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width, height: 1000 });
    const c = await conversation(page, '지난달 결제 건수');
    try {
      const introduction = {
        sequence: 1,
        source: 'agent' as const,
        kind: 'preface',
        text: '지난달 결제 건수를 데이터에서 계산하겠습니다.',
      };
      await c.progress({ narration: [introduction] });
      await expect(page.locator('.agent-prose')).toHaveText(introduction.text);
      // Synthetic display metadata, not a reconstruction of the reported 714-value answer.
      const requestedPeriod = '2026-10-01~2026-10-31';
      const recordedPeriod = '2023-06-01~2023-06-30';
      const result = {
        ...c.child,
        question: c.root.question,
        answer: {
          ...c.child.answer,
          question: c.root.question,
          columns: ['결제 건수'],
          rows: [['12']],
          sql: 'SELECT COUNT(*) AS payments FROM fixture',
          notes: [
            {
              code: 'period.no_data',
              params: { start: '2026-10-01', end: '2026-10-31', newest: '2023-06-30' },
              text: '요청 기간에는 데이터가 없습니다.',
            },
            {
              code: 'period.counted_to_data',
              params: {
                column: '결제일',
                newest: '2023-06-30',
                asked: { code: 'relative.last_month', params: {}, text: '지난달' },
                start: '2023-06-01',
                end: '2023-06-30',
              },
              text: '기록된 재집계 기간입니다.',
            },
          ],
        },
      };
      c.setQuestions([c.root, result]);
      await c.progress({ question_ids: [result.id] });
      await c.emit({
        type: 'result_ready',
        turn_id: c.root.id,
        part_id: result.id,
        call_id: 'calculation',
        index: 0,
        of: 1,
        ready_at: new Date().toISOString(),
        elapsed_ms: 2000,
        question: result,
      });
      const card = page.locator(`.agent-result[data-result-id="${result.id}"]`);
      const expectRecordedPeriod = async () => {
        const notice = card.locator('.answer-availability');
        await expect(notice).toBeVisible();
        await expect(notice).toContainText(requestedPeriod);
        await expect(notice).toContainText('에는 데이터가 없습니다.');
        await expect(notice).toContainText(recordedPeriod);
        await expect(notice).toContainText('데이터의 최신 결제일');
        await expect(card.locator('.answer-figure strong')).toHaveText('12');
      };
      await expectRecordedPeriod();
      await page.evaluate(() => document.fonts.ready);
      await card.evaluate((node) => node.setAttribute('data-retained-result', 'yes'));
      const position = () =>
        card.evaluate((node) => {
          const thread = node.closest('.question-thread')!;
          // The progress is under the result (time order), so its folding moves nothing
          // above it: the result stays where it is in the thread.
          return (
            node.getBoundingClientRect().top - thread.getBoundingClientRect().top + thread.scrollTop
          );
        });
      const before = await position();
      await card.scrollIntoViewIfNeeded();
      await page.screenshot({ path: info.outputPath('result-ready.png'), animations: 'disabled' });
      const explanation =
        `요청 기간인 **${requestedPeriod}에는 데이터가 없습니다**.\n\n` +
        `기록된 참고 기간 **${recordedPeriod}**의 결제 건수는 **12건**입니다. ` +
        '이는 요청 기간의 결제 건수나 0건을 뜻하지 않습니다.';
      const lateProgress = '계산 결과의 기준을 확인하고 있습니다.';
      await c.progress({
        model_calls: 2,
        narration: [introduction, { ...introduction, sequence: 2, text: lateProgress }],
        draft: explanation,
      });
      const response = page.locator('.agent-answer-tail');
      await expect(response).toContainText(lateProgress);
      await expect(response).not.toContainText(
        `기록된 참고 기간 ${recordedPeriod}의 결제 건수는 12건`,
      );
      await expectRecordedPeriod();
      expect(await position()).toBeCloseTo(before, 0);
      await expect(card).toHaveAttribute('data-retained-result', 'yes');
      const resultBox = (await card.boundingBox())!;
      expect((await response.boundingBox())!.y).toBeGreaterThanOrEqual(
        resultBox.y + resultBox.height,
      );
      await card.scrollIntoViewIfNeeded();
      await page.screenshot({
        path: info.outputPath('explanation-streaming.png'),
        animations: 'disabled',
      });
      await c.finish([result], explanation);
      await expect(agentWorking(page)).toHaveCount(0);
      await expect(response).toContainText(`기록된 참고 기간 ${recordedPeriod}의 결제 건수는 12건`);
      await expect(response).not.toContainText(lateProgress);
      const initialProse = page.locator(
        '.agent-exchange > .answer-slot:not(.agent-answer-tail) .agent-prose',
      );
      await expect(initialProse).toHaveText(introduction.text);
      await expect(initialProse).not.toContainText(lateProgress);
      await expectRecordedPeriod();
      expect(await position()).toBeCloseTo(before, 0);
      await expect(card).toHaveAttribute('data-retained-result', 'yes');
      await card.scrollIntoViewIfNeeded();
      await page.screenshot({ path: info.outputPath('complete.png'), animations: 'disabled' });
      await card.screenshot({ path: info.outputPath('period-card.png'), animations: 'disabled' });
      const history = await openProgress(page);
      await expect(history.locator('.progress-timeline')).toBeVisible();
      await expectRecordedPeriod();
      expect(await position()).toBeCloseTo(before, 0);
      await expect(card).toHaveAttribute('data-retained-result', 'yes');
      await page.screenshot({
        path: info.outputPath('complete-history.png'),
        animations: 'disabled',
      });
      if (width === 1440) {
        // Restored completed turns have no observed boundary before the result.
        await page.reload();
        await expect(response).toBeVisible();
        await expect(response).toContainText(
          `기록된 참고 기간 ${recordedPeriod}의 결제 건수는 12건`,
        );
        await expectRecordedPeriod();
        for (const text of [introduction.text, lateProgress]) {
          await expect(page.locator('.agent-prose').filter({ hasText: text })).toHaveCount(0);
        }
        await openProgress(page);
        await expectRecordedPeriod();
        await page.screenshot({
          path: info.outputPath('complete-reloaded-history.png'),
          animations: 'disabled',
        });

        // Older conversation snapshots can retain the answer without turn metadata.
        await page.route(
          `**/api/projects/${c.id}/chat/conversations/agent-conversation/turns`,
          (route) => route.fulfill({ json: { turns: [] } }),
        );
        await page.reload();
        await expect(page.locator('.agent-answer-tail')).toBeVisible();
        await expect(page.locator('.agent-answer-tail')).toContainText(
          `기록된 참고 기간 ${recordedPeriod}의 결제 건수는 12건`,
        );
        await expectRecordedPeriod();
      }
    } finally {
      await c.clean();
    }
  });
}

test('leaving a running turn for the project list and coming back shows its step and early result again', async ({
  page,
}) => {
  // The stream lives on while the screen is gone; the screen that
  // comes back joins it, is told its current step and settled part, and the ones after.
  const c = await conversation(page);
  try {
    const thread = page.locator('.question-thread');
    const at = new Date().toISOString();
    const step = (sequence: number, text: string, code = 'reading_data') => ({
      type: 'progress',
      turn_id: c.root.id,
      sequence,
      step: code,
      text,
      words: {},
      language: 'ko',
      started_at: at,
      finished_at: null,
      elapsed_ms: 500,
      turn_elapsed_ms: 3000,
      finished: false,
      first_result_ms: 2500,
      total_ms: null,
      history: [
        {
          sequence,
          step: code,
          text,
          words: {},
          started_at: at,
          finished_at: null,
          elapsed_ms: 500,
        },
      ],
    });
    await c.progress(
      {
        calls: [{ id: 'calculation', name: 'ask', status: 'running', elapsed_ms: 0 }],
        question_ids: [c.child.id],
      },
      true,
    );
    await c.emit(step(1, '데이터를 조회하고 있습니다'));
    await c.emit({
      type: 'result_ready',
      turn_id: c.root.id,
      part_id: c.child.id,
      call_id: 'calculation',
      index: 0,
      of: 1,
      ready_at: at,
      elapsed_ms: 2500,
      question: c.child,
    });
    const line = agentWorking(thread);
    const results = thread.locator('.agent-results');
    await expect(line).toBeVisible();
    await expect(results.locator('[data-certified-result]')).toHaveCount(1);

    // Away to the project list and back, inside the app: no reload, no second stream.
    await page.evaluate(() => ((window as unknown as { kept: boolean }).kept = true));
    await page
      .getByRole('link', { name: '프로젝트 목록', exact: true })
      .filter({ visible: true })
      .click();
    await expect(page).toHaveURL(/\/$/);
    await expect(thread).toHaveCount(0);
    await page.goBack();
    await expect(page).toHaveURL(/conversation=agent-conversation/);
    expect(await page.evaluate(() => (window as unknown as { kept?: boolean }).kept)).toBe(true);
    await expect(line).toBeVisible();
    await expect(results.locator('[data-certified-result]')).toHaveCount(1);
    expect(await page.evaluate(() => (window as unknown as Channel).agentConnections)).toBe(1);

    // What the stream says next reaches the screen that came back.
    await c.emit(step(2, '확인한 내용을 살펴보고 있습니다', 'reviewing_results'));
    await expect(line).toBeVisible();
    await c.finish();
    await expect(thread.locator('.answer-chat-text strong')).toHaveText('사업 AU는 12명');
    await expect(results.locator('.answer-slot')).toHaveCount(1);
    expect(c.posts()).toBe(1);
  } finally {
    await c.clean();
  }
});

test('observed work and replaceable criteria precede a certified visible result and final answer', async ({
  page,
}, info) => {
  const c = await conversation(page, '관계별 사업 AU를 확인해 주세요');
  try {
    const at = new Date().toISOString();
    const step = (sequence: number, code: string) =>
      c.emit({
        type: 'progress',
        turn_id: c.root.id,
        sequence,
        step: code,
        text: code,
        words: {},
        language: 'ko',
        started_at: at,
        finished_at: null,
        elapsed_ms: 0,
        turn_elapsed_ms: 0,
        first_result_ms: null,
        total_ms: null,
        finished: false,
        history: [],
      });
    await step(1, 'searching_schema');
    await expect(agentCurrentStep(page)).toContainText('관련 지식 검색');
    const workspace = page.getByRole('region', { name: '답변 진행' });
    const workspaceHandle = await workspace.elementHandle();
    const before = await workspace.boundingBox();
    const plan: CurrentCalculation = {
      question_id: c.child.id,
      attempt: 1,
      revision: 2,
      stage: 'queryspec',
      step: 'query',
      measures: ['사업 AU'],
      groups: ['조직'],
      filters: ['유효한 계정'],
      relationships: ['소유 관계'],
      period: '',
    };
    await c.progress({ current_plans: [plan], question_ids: [c.child.id] }, true);
    await step(2, 'running_query');
    // The current criteria sit under the progress surface (AgentCalculationContext), not in
    // the process history, and the surface itself keeps its place.
    const criteria = page.getByRole('region', { name: '현재 계산 기준' });
    await expect(criteria).toContainText('소유 관계');
    // The next stage took the last one's place: the surface keeps its size. It is under
    // what the turn shows so far (time order), so the criteria shown above it move it down.
    await expect(agentCurrentStep(page)).toContainText('데이터 조회');
    const size = (box: { x: number; width: number; height: number } | null) =>
      box && { x: box.x, width: box.width, height: box.height };
    await expect.poll(async () => size(await workspace.boundingBox())).toEqual(size(before));
    const shown = (await criteria.boundingBox())!;
    expect((await workspace.boundingBox())!.y).toBeGreaterThanOrEqual(shown.y + shown.height);
    // The criteria are not repeated in the surface itself, and it opens no popup.
    await expect(workspace.getByRole('region', { name: '현재 계산 기준' })).toHaveCount(0);
    await expect(workspace.getByRole('button')).toHaveCount(0);
    await expect(page.locator('[data-certified-result]')).toHaveCount(0);
    // Replaced criteria are withdrawn: while none is current it says so, never the old one.
    await c.progress({ current_plans: [] });
    await step(3, 'interpreting_question');
    await expect(criteria).toContainText('계산 기준을 확인하고 있습니다.');
    await expect(criteria).not.toContainText('소유 관계');
    await c.progress({
      current_plans: [{ ...plan, attempt: 2, revision: 4, relationships: ['대표 조직 관계'] }],
    });
    await expect(criteria).toContainText('대표 조직 관계');
    await expect(criteria).not.toContainText('소유 관계');
    await c.progress({ current_plans: [] });
    await c.emit({
      type: 'result_ready',
      turn_id: c.root.id,
      part_id: c.child.id,
      call_id: 'calculation',
      index: 0,
      of: 1,
      ready_at: at,
      elapsed_ms: 1000,
      question: c.child,
    });
    await expect(page.locator('[data-certified-result] .answer-figure strong')).toHaveText('12');
    await expect(page.locator('[data-certified-result] .answer-figure strong')).toHaveCSS(
      'opacity',
      '1',
    );
    // The result shows while the work goes on; one question's progress is its answer's
    // own, so the composer adds no request summary for it.
    await expect(agentWorking(page)).toBeVisible();
    await expect(page.getByRole('complementary', { name: '이 요청의 진행 상황' })).toHaveCount(0);
    const samples = () =>
      page.evaluate(() =>
        performance
          .getEntriesByType('measure')
          .filter((entry) => entry.name.startsWith('knoria.response.display.'))
          .map((entry) => (entry as PerformanceMeasure).detail),
      );
    await expect.poll(async () => (await samples()).at(-1)?.first_result_ms).not.toBeNull();
    expect((await samples()).at(-1)?.total_ms).toBeNull();
    await page.screenshot({ path: info.outputPath('verified-result-before-final.png') });
    await c.progress({ current_plans: [plan] });
    await c.finish();
    await expect(criteria).toHaveCount(0);
    expect(await workspaceHandle!.evaluate((node) => node.isConnected)).toBe(true);
    await expect.poll(async () => (await samples()).at(-1)?.total_ms).not.toBeNull();
    const measured = (await samples()).at(-1);
    expect(measured.first_feedback_ms).toBeLessThanOrEqual(measured.first_result_ms);
    expect(measured.first_result_ms).toBeLessThanOrEqual(measured.total_ms);
    expect(JSON.stringify(measured)).not.toContain(c.root.id);
    expect(JSON.stringify(measured)).not.toContain(c.root.question);
    await info.attach('browser-display-timing', {
      body: JSON.stringify(measured, null, 2),
      contentType: 'application/json',
    });
  } finally {
    await c.clean();
  }
});

test('checked calculations stay in progress history until a certified result arrives', async ({
  page,
}, info) => {
  const c = await conversation(page, '사업 AU와 근거를 확인해 주세요');
  try {
    const at = new Date().toISOString();
    const preview = {
      ...c.child,
      revision: 4,
      status: 'running',
      answer: null,
      step: 'evidence',
      calculation_preview: {
        id: 'run-one-calculation',
        revision: 4,
        created_at: at,
        observed_at: at,
        expires_at: new Date(Date.now() + 60_000).toISOString(),
        answer: {
          ...c.child.answer,
          sql: "SELECT COUNT(*) AS active_users FROM shop.sessions WHERE dt BETWEEN '2026-10-27' AND '2026-11-02' AND is_test = false",
          read: {
            knowledge_version: 12,
            tables: [{ id: 'shop.sessions', label: '활성 내역' }],
            joins: [],
            joins_complete: true,
            filters: [],
            periods: [
              {
                table: 'shop.sessions',
                key: 'dt',
                start: '2026-10-27',
                end: '2026-11-02',
                how: '',
              },
            ],
            rules: [
              {
                how: 'excluded',
                table: 'shop.sessions',
                table_label: '활성 내역',
                column: 'is_test',
                column_label: '테스트 계정',
                value: 'true',
              },
            ],
            ratios: [],
          },
        },
      },
    };
    const ref = {
      part_id: c.child.id,
      call_id: 'calculation',
      preview_id: preview.calculation_preview.id,
      ready_at: at,
    };
    c.setQuestions([c.root, preview]);
    await c.progress({
      question_ids: [c.child.id],
      calculation_previews: [ref],
      calls: [{ id: 'calculation', name: 'ask', status: 'running', elapsed_ms: 0 }],
      progress: [
        {
          sequence: 2,
          phase: 'query',
          call_id: 'calculation',
          stage: 'queryspec',
          step: 'evidence',
        },
      ],
    });
    await c.emit({
      type: 'calculation_ready',
      turn_id: c.root.id,
      part_id: c.child.id,
      call_id: ref.call_id,
      preview_id: ref.preview_id,
      ready_at: at,
      elapsed_ms: 1000,
      question: preview,
    });
    const card = page.locator('[data-calculation-preview]');
    // Folded beneath the stage, never standing in the thread as an answer card.
    const folded = page.locator('details.agent-checked-calculations');
    await expect(folded).not.toHaveAttribute('open');
    await folded.locator('summary').click();
    await expect(card.locator('.answer-figure strong')).toHaveText('12');
    await expect(card).toContainText('문서 근거를 확인하고 있습니다.');
    await expect(card.getByLabel('현재 계산 기준')).toContainText(
      '활성 내역 · 2026-10-27 ~ 2026-11-02',
    );
    await expect(card.getByLabel('현재 계산 기준')).toContainText('테스트 계정 = true');
    await expect(page.locator('[data-certified-result]')).toHaveCount(0);
    await expect(card.locator('.answer-evidence > button')).toHaveCount(0);
    await page.screenshot({ path: info.outputPath('calculation-before-evidence.png') });
    await page
      .getByRole('link', { name: '프로젝트 목록', exact: true })
      .filter({ visible: true })
      .click();
    await expect(page).toHaveURL(/\/$/);
    // Left for the list (its conversation gone), not merely its address changed: on a
    // slow runner the list's screen may still be loading, the conversation kept as it was.
    await expect(folded).toHaveCount(0);
    await page.goBack();
    await expect(folded).not.toHaveAttribute('open');
    await folded.locator('summary').click();
    await expect(card.locator('.answer-figure strong')).toHaveText('12');
    expect(await page.evaluate(() => (window as unknown as Channel).agentConnections)).toBe(1);
    c.setQuestions([c.root, { ...preview, revision: 5, calculation_preview: null }]);
    await c.progress({ calculation_previews: [] });
    await expect(card).toHaveCount(0);
    // A reconnect replay of the old bytes cannot restore the withdrawn run.
    await c.emit({
      type: 'calculation_ready',
      turn_id: c.root.id,
      part_id: c.child.id,
      call_id: ref.call_id,
      preview_id: ref.preview_id,
      ready_at: at,
      elapsed_ms: 1000,
      question: preview,
    });
    await expect(card).toHaveCount(0);
    await page.keyboard.press('Escape');
    await c.progress({ status: 'completed', calculation_previews: [] });
    await page.evaluate(
      () =>
        new Promise<void>((resolve) => {
          let frames = 0;
          const next = () => (++frames === 12 ? resolve() : requestAnimationFrame(next));
          requestAnimationFrame(next);
        }),
    );
    await expect(page.locator('.agent-results .answer-figure strong')).toHaveCount(0);
    await c.finish();
    await expect(page.locator('.agent-results .answer-figure strong')).toHaveText('12');
    await expect(card).toHaveCount(0);
  } finally {
    await c.clean();
  }
});

test("going straight to another project leaves a running turn's stream to its own project", async ({
  page,
}) => {
  // The screen stays mounted when the project changes under it. A's
  // stream, still running, writes only A's state; back on A, the screen shows what it said.
  const c = await conversation(page);
  const other = await page.request.post('/api/projects', { data: { name: 'Other project' } });
  const { id: b } = await other.json();
  await showcase(page, b);
  await agentChatOn(page, b);
  try {
    const thread = page.locator('.question-thread');
    await c.emit({ type: 'agent_turn', turn: { ...c.turn, revision: 2, draft: 'A의 처음 진행' } });
    await expect(thread.locator('.agent-response')).toContainText('A의 처음 진행');
    await page.evaluate(() => ((window as unknown as { kept: boolean }).kept = true));
    // A link within the app straight to B: the same route, the screen kept.
    await page.evaluate((b) => {
      window.history.pushState({}, '', `/projects/${b}`);
      window.dispatchEvent(new PopStateEvent('popstate'));
    }, b);
    await expect(page).toHaveURL(new RegExp(`/projects/${b}$`));
    await expect(page.locator('.sidebar-knowledge .deck-card-title strong:visible')).toContainText(
      'Other project',
    );
    // Said by A's stream while B is shown, never by A's turns list read again.
    await c.emit({
      type: 'agent_turn',
      turn: { ...c.turn, revision: 3, draft: 'A에서 이어지는 진행' },
    });
    await expect(page.getByText('A에서 이어지는 진행')).toHaveCount(0);

    await page.goBack();
    await expect(page).toHaveURL(/conversation=agent-conversation/);
    await expect(page.locator('.sidebar-knowledge .deck-card-title strong:visible')).toContainText(
      'Agent conversation',
    );
    expect(await page.evaluate(() => (window as unknown as { kept?: boolean }).kept)).toBe(true);
    await expect(thread.locator('.agent-response')).toContainText('A에서 이어지는 진행');
    expect(await page.evaluate(() => (window as unknown as Channel).agentConnections)).toBe(1);
    // The test emitted revision 3 directly while away; completion must be newer.
    c.turn.revision = 3;
    await c.finish();
    await expect(thread.locator('.answer-chat-text strong')).toHaveText('사업 AU는 12명');
    expect(c.posts()).toBe(1);
  } finally {
    await page.request.delete(`/api/projects/${b}`, { data: { confirm: 'Other project' } });
    await c.clean();
  }
});

test('the preface stays in place and final prose follows results across completion', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const c = await conversation(page);
  try {
    const prose = page.locator('.agent-prose');
    const thinking = agentWorking(page);
    const explanation = '어제 요청하신 두 활성 사용자 지표의 기준을 확인하고 각각 조회하겠습니다.';
    await expect(agentCurrentStep(page).locator('.thinking-mark img')).toHaveAttribute(
      'src',
      '/brand-mark.svg',
    );
    await c.progress({ draft: explanation.slice(0, 18) });
    await expect(prose).toContainText(explanation.slice(0, 18));
    const first = await prose.locator('.model-word').first().elementHandle();
    await c.progress({ draft: '', question_ids: [c.child.id] });
    await expect(prose).toContainText(explanation.slice(0, 18));
    const line = {
      type: 'narration',
      turn_id: c.root.id,
      sequence: 1,
      source: 'agent' as const,
      kind: 'preface',
      text: explanation,
      words: {},
      language: 'ko',
      at: new Date().toISOString(),
      final: true,
    };
    await c.progress({ narration: [line] });
    await c.emit(line);
    await c.emit(line);
    await expect(prose).toHaveText(explanation);
    await expect(prose.locator('p')).toHaveCount(1);
    await c.progress({ model_calls: 2, draft: '확인한 **사업 AU는' }, true);
    await expect(prose).toHaveText(explanation);
    expect(await first!.evaluate((node) => node.isConnected)).toBe(true);
    await c.progress({ draft: '확인한 **사업 AU는 12명**입니다.' });
    await expect(prose).toHaveText(explanation);
    await expect(page.locator('.agent-results')).toHaveCount(0);
    await c.progress({ status: 'completed', draft: '' });
    const reply = page.locator('.agent-answer-tail .agent-prose');
    const introduction = page.locator(
      '.agent-exchange > .answer-slot:not(.agent-answer-tail) .agent-prose',
    );
    await expect(reply).toHaveCount(0);
    await expect(introduction).toHaveText(explanation);
    await expect(thinking).toHaveCount(1);
    const before = await introduction.boundingBox();
    await c.finish();
    await expect(thinking).toHaveCount(0);
    await expect(page.locator('.agent-results')).toHaveCount(1);
    // The same paragraph, unchanged: the progress settling under it moves nothing above.
    await expect(async () => {
      const now = (await introduction.boundingBox())!;
      expect(now.x).toBe(before!.x);
      expect(now.width).toBe(before!.width);
      expect(now.height).toBe(before!.height);
      expect(now.y).toBeLessThanOrEqual(before!.y);
    }).toPass();
    await expect(reply).toContainText('12명');
    expect(await first!.evaluate((node) => node.isConnected)).toBe(true);
    const resultBox = (await page.locator('.agent-results').boundingBox())!;
    const settledIntroduction = (await introduction.boundingBox())!;
    expect(resultBox.y).toBeGreaterThan(settledIntroduction.y + settledIntroduction.height);
    expect((await reply.boundingBox())!.y).toBeGreaterThan(resultBox.y + resultBox.height);
    // The settled line comes last, under the reply (time order).
    const replyBox = (await reply.boundingBox())!;
    expect((await page.locator('.current-stage-settled').first().boundingBox())!.y).toBeGreaterThan(
      replyBox.y + replyBox.height,
    );
  } finally {
    await c.clean();
  }
});

test('stopping or losing access removes ongoing narration', async ({ page }) => {
  const c = await conversation(page);
  try {
    await c.progress({
      narration: [
        {
          sequence: 1,
          source: 'agent',
          kind: 'preface',
          text: '요청하신 두 지표의 기준을 먼저 확인하겠습니다.',
        },
      ],
    });
    await expect(page.locator('.agent-prose')).toBeVisible();
    await c.progress({ cancel_requested: true });
    await expect(page.locator('.agent-prose')).toHaveCount(0);
    await c.progress({ cancel_requested: false, withheld: 'access.narrowed' });
    await expect(page.locator('.agent-prose')).toHaveCount(0);
    await expect(page.locator('.agent-response')).toHaveCount(0);
  } finally {
    await c.clean();
  }
});

test('document sections stream into stable paragraphs before completion', async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const c = await conversation(page);
  try {
    const thread = page.locator('.question-thread');
    const sections = thread.locator('[data-answer-section]');
    const preface = '허용된 네트워크를 기다리는 이유를 제공된 문서에서 확인하겠습니다.';
    await c.progress({
      narration: [{ sequence: 1, source: 'agent', kind: 'preface', text: preface }],
      progress: [{ sequence: 2, phase: 'compose', call_id: '', stage: '', step: '' }],
    });
    const one: PublishedAnswerSection = {
      id: 'network:0',
      index: 0,
      text: '**다운로드 네트워크**를 확인하세요. 캠페인이 Wi-Fi 또는 이더넷만 허용하면 기기도 해당 네트워크에 연결되어 있어야 합니다.',
      kinds: ['source'],
      references: [{ id: 'campaign-guide', kind: 'source', document_id: 'campaign-guide' }],
    };
    const two: PublishedAnswerSection = {
      ...one,
      id: 'network:1',
      index: 1,
      text: '다운로드 시간대와 기기의 남은 **저장 공간**도 함께 확인하세요. 설치 배터리 조건과 다운로드 조건은 구분해야 합니다.',
    };
    await c.progress({ published_sections: [one] });
    await expect(sections).toHaveCount(1);
    await expect(sections.first().locator('strong')).toHaveText('다운로드 네트워크');
    const revealedWords = sections.first().locator('.model-word-passage');
    await expect(revealedWords.first()).toBeAttached();
    const delays = await revealedWords.evaluateAll((nodes) =>
      nodes.map((node) => parseFloat(getComputedStyle(node).animationDelay)),
    );
    expect(Math.max(...delays)).toBeGreaterThan(Math.min(...delays));
    expect(Math.max(...delays)).toBeLessThanOrEqual(0.9);
    expect(await sections.first().evaluate((node) => getComputedStyle(node).animationName)).toBe(
      'none',
    );
    await revealedWords.first().evaluate((node) => node.setAttribute('data-retained-word', 'yes'));
    await expect(thread.locator('.agent-prose')).toHaveAttribute('aria-busy', 'true');
    await expect(agentCurrentStep(thread)).toContainText('답변 작성');
    await sections.first().evaluate((node) => {
      node.setAttribute('data-retained-section', 'yes');
      node.querySelector('p')?.setAttribute('data-retained-paragraph', 'yes');
    });
    const firstBefore = await sections.first().boundingBox();
    await page.screenshot({
      path: info.outputPath('document-first-section.png'),
      animations: 'disabled',
    });
    await c.progress({ published_sections: [{ ...one }, two] });
    await expect(sections).toHaveCount(2);
    await expect(sections.first()).toHaveAttribute('data-retained-section', 'yes');
    await expect(sections.first().locator('p')).toHaveAttribute('data-retained-paragraph', 'yes');
    await expect(revealedWords.first()).toHaveAttribute('data-retained-word', 'yes');
    expect((await sections.first().boundingBox())?.height).toBe(firstBefore?.height);
    await expect(thread.locator('.agent-answer-basis')).toHaveCount(1);
    // The progress surface stays under what streams in (time order: the work under way
    // follows what it has shown) and never overlaps the sections as they grow.
    const status = (await thread.locator('.agent-workspace[data-active]').boundingBox())!;
    const last = (await sections.last().boundingBox())!;
    expect(status.y).toBeGreaterThanOrEqual(last.y + last.height);
    await c.finish([], `**자료 기준**\n${one.text}\n\n**자료 기준**\n${two.text}`);
    await expect(thread.locator('.agent-prose')).not.toHaveAttribute('aria-busy');
    await expect(sections).toHaveCount(2);
    await expect(sections.first()).toHaveAttribute('data-retained-section', 'yes');
    await expect(sections.first().locator('p')).toHaveAttribute('data-retained-paragraph', 'yes');
    await expect(revealedWords.first()).toHaveAttribute('data-retained-word', 'yes');
    await expect(thread.getByText(preface, { exact: true })).toHaveCount(1);
    await expect(thread.getByText('다운로드 네트워크', { exact: true })).toHaveCount(1);
    await expect(thread.locator('.agent-answer-basis')).toHaveCount(1);
    await page.screenshot({
      path: info.outputPath('document-complete.png'),
      animations: 'disabled',
    });
    await page.emulateMedia({ reducedMotion: 'reduce' });
    expect(
      await revealedWords.first().evaluate((node) => getComputedStyle(node).animationName),
    ).toBe('none');
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(sections.first()).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
    await page.screenshot({ path: info.outputPath('document-mobile.png'), animations: 'disabled' });
  } finally {
    await c.clean();
  }
});

test('split choices hold results while independent work runs and failed replies stay retryable', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const c = await conversation(page, '팀별 비품 구매 현황과 선택한 항목의 건수를 확인해 주세요.');
  try {
    const split = {
      ...c.root,
      id: 'partial-split',
      agent_turn_id: c.root.id,
      status: 'split',
      parts: ['ready-east', 'choose-south', 'choose-north', 'pending-west'],
    };
    const ready = {
      ...c.child,
      id: 'ready-east',
      parent_id: split.id,
      answer: { ...c.child.answer, columns: ['완료된 동부 구매'], rows: [['12']] },
    };
    const makeChoice = (id: string, label: string) => ({
      ...c.child,
      id,
      parent_id: split.id,
      question: `${label} 구매 범위`,
      status: 'needs_clarification',
      answer: {
        ...c.child.answer,
        status: 'needs_clarification',
        sql: '',
        rows: [],
        columns: [],
        clarification: {
          kind: 'choice',
          term: label,
          question: `${label}에서 어떤 품목을 확인할까요?`,
          options: [
            { label: '일반 비품', description: '일반 비품의 구매 건수', meaning: '', refers: [] },
            {
              label: '업무용 장비',
              description: '업무용 장비의 구매 건수',
              meaning: '',
              refers: [],
            },
          ],
        },
      },
    });
    const south = makeChoice('choose-south', '남부 팀');
    const north = makeChoice('choose-north', '북부 팀');
    const pending = {
      ...c.root,
      id: 'pending-west',
      agent_turn_id: c.root.id,
      parent_id: split.id,
      question: '서부 팀의 구매 건수를 조회합니다.',
      stage: 'queryspec',
      step: 'query',
      parts: [],
    };
    type FixtureQuestion = Record<string, unknown> & {
      id: string;
      question: string;
      status: string;
      answer: Record<string, unknown> | null;
    };
    const records = new Map<string, FixtureQuestion>([
      [ready.id, ready],
      [south.id, south],
      [north.id, north],
      [pending.id, pending],
    ]);
    let parent: FixtureQuestion = c.root;
    let replyRoot: FixtureQuestion | undefined;
    let replyTurn: typeof c.turn | undefined;
    let replies = 0;
    let pendingReads = 0;
    let settledPendingReads = 0;
    const sync = () =>
      c.setQuestions([parent, split, ...records.values(), ...(replyRoot ? [replyRoot] : [])]);
    await page.route(
      `**/api/projects/${c.id}/chat/conversations/agent-conversation/turns`,
      (route) => route.fulfill({ json: { turns: [c.turn, ...(replyTurn ? [replyTurn] : [])] } }),
    );
    await page.route(`**/api/projects/${c.id}/chat/questions/*`, (route) => {
      const id = new URL(route.request().url()).pathname.split('/').at(-1)!;
      if (id === pending.id) {
        pendingReads++;
        if (records.get(id)?.status === 'answered') settledPendingReads++;
      }
      const question = records.get(id) ?? (id === c.root.id ? parent : replyRoot);
      return route.fulfill({ json: question });
    });
    sync();
    await c.progress({
      status: 'running',
      question_ids: [split.id, ready.id, south.id, north.id, pending.id],
    });
    const oldExchange = page.locator(`[data-turn="${c.root.id}"]`);
    const currentChoices = page.locator('.conversation-choices');
    const group = currentChoices.getByRole('region', {
      name: '확인할 사항',
      includeHidden: true,
    });
    const requestWork = agentWorking(page);
    const pendingCard = oldExchange.locator(`[data-result-id="${pending.id}"]`);
    await expect(currentChoices).toHaveCount(1);
    await expect(currentChoices).toBeHidden();
    await expect(group).toBeHidden();
    await expect(page.locator('.conversation-progress-choose')).toHaveCount(0);
    await expect(oldExchange.getByText('완료된 동부 구매', { exact: true })).toHaveCount(0);
    await expect(pendingCard).toHaveCount(0);
    await expect(page.locator('.agent-results .question-progress')).toHaveCount(0);
    await expect(requestWork).toHaveCount(1);

    // The private completion arrives before the public parent projection.
    await c.progress({ status: 'completed' });
    await expect(currentChoices).toBeHidden();
    await expect(requestWork).toHaveCount(1);
    await expect(page.locator('.conversation-progress-choose')).toHaveCount(0);
    parent = {
      ...c.root,
      status: 'chat',
      parts: [split.id],
      answer: {
        ...c.child.answer,
        status: 'chat',
        sql: '',
        columns: [],
        rows: [],
        message: '선택이 필요한 항목을 확인해 주세요. 다른 조회는 계속 진행합니다.',
      },
    };
    sync();
    await c.emit({
      type: 'answer',
      question_id: parent.id,
      question: parent,
      answer: parent.answer,
    });
    await c.emit({ type: 'done', question_id: parent.id });
    await expect.poll(() => pendingReads).toBeGreaterThan(1);
    await expect(currentChoices).toBeHidden();
    await expect(requestWork).toHaveCount(1);
    records.set(pending.id, {
      ...pending,
      status: 'answered',
      answer: { ...ready.answer, columns: ['완료된 서부 구매'], rows: [['5']] },
    });
    sync();
    await expect.poll(() => settledPendingReads).toBeGreaterThan(0);
    await expect(group).toBeVisible();
    await expect(group.getByRole('radio', { name: /일반 비품/ })).toBeEnabled();
    await expect(page.locator('.conversation-progress-choose')).toBeEnabled();
    await expect(requestWork).toHaveCount(0);
    await expect(oldExchange.getByText('완료된 서부 구매', { exact: true })).toHaveCount(0);
    await group.scrollIntoViewIfNeeded();
    await page.screenshot({
      path: '/tmp/knoria-partial-split-ready.png',
      animations: 'disabled',
    });
    await group.getByRole('radio', { name: /일반 비품/ }).click();
    await group.getByRole('tab', { name: north.question, exact: true }).click();
    await group.getByRole('radio', { name: /업무용 장비/ }).click();
    await group.getByRole('tab', { name: '검토', exact: true }).click();
    expect(replies).toBe(0);

    await page.route(`**/api/projects/${c.id}/chat/turns`, (route) => {
      const body = route.request().postDataJSON();
      expect(body.reply_to).toBe(south.id);
      expect(body.question).toBe(parent.question);
      expect(body.reply).toEqual({ option: 0, remember: false });
      expect(body.reply_batch).toEqual(
        [south, north].map((item, index) => ({
          question_id: item.id,
          knowledge_version: item.answer.knowledge_version,
          clarification: item.answer.clarification,
          scope_selection: null,
          reply: { option: index, remember: false },
        })),
      );
      replies++;
      records.set(south.id, { ...south, status: 'clarified' });
      replyRoot = {
        ...c.root,
        id: 'south-reply',
        status: 'running',
        parts: ['south-result'],
        term_answer: { question_id: south.id, option: 0, text: null, remember: false },
      };
      replyTurn = {
        ...c.turn,
        id: replyRoot.id,
        status: 'running',
        revision: 1,
        question_ids: ['south-result'],
      };
      records.set('south-result', {
        ...pending,
        id: 'south-result',
        agent_turn_id: replyRoot.id,
        parent_id: '',
        question: '선택한 남부 구매 건수',
      });
      sync();
      return route.fulfill({ status: 202, json: { question: replyRoot, turn: replyTurn } });
    });
    await group.getByRole('button', { name: '답변 제출하고 계속', exact: true }).click();
    await expect.poll(() => replies).toBe(1);
    await expect
      .poll(() => page.evaluate(() => (window as unknown as Channel).agentConnections))
      .toBe(2);
    await expect(
      page.locator('.conversation-activity-entry[data-record-id="group-turn-original"] > button'),
    ).toHaveCount(1);
    await expect(currentChoices).toBeHidden();
    await expect(requestWork).toHaveCount(1);
    await expect(page.locator('.agent-results .question-progress')).toHaveCount(0);
    replyTurn = { ...replyTurn, status: 'waiting', revision: 2 };
    await c.emit({ type: 'agent_turn', turn: replyTurn });
    await expect(
      page.locator('.conversation-activity-entry[data-record-id="group-turn-original"] > button'),
    ).toHaveCount(1);
    await expect(currentChoices).toBeHidden();
    await expect(requestWork).toHaveCount(1);

    records.set('south-result', {
      ...ready,
      id: 'south-result',
      agent_turn_id: replyRoot.id,
      parent_id: '',
      answer: { ...ready.answer, columns: ['선택한 남부 구매'], rows: [['7']] },
    });
    replyRoot = { ...replyRoot, status: 'chat', answer: { ...parent.answer, message: '' } };
    replyTurn = { ...replyTurn, status: 'completed', revision: 3 };
    sync();
    await c.emit({ type: 'agent_turn', turn: replyTurn });
    await c.emit({
      type: 'answer',
      question_id: replyRoot.id,
      question: replyRoot,
      answer: replyRoot.answer,
    });
    await c.emit({ type: 'done', question_id: replyRoot.id });
    await expect(page.getByText('선택한 남부 구매', { exact: true })).toHaveCount(0);
    await expect(group.getByRole('alert')).toBeVisible();
    await group.getByRole('tab', { name: north.question, exact: true }).click();
    await expect(group.getByRole('radio', { name: /업무용 장비/ })).toBeChecked();
    await group.getByRole('tab', { name: '검토', exact: true }).click();
    await expect(
      group.getByRole('button', { name: '답변 제출하고 계속', exact: true }),
    ).toBeEnabled();
    await expect(oldExchange.getByText('완료된 동부 구매', { exact: true })).toHaveCount(0);
    await expect(page.locator('.agent-results .question-progress')).toHaveCount(0);
    await expect(group.getByText('반영됨', { exact: true })).toBeVisible();

    // The finished west and south results still wait for the unresolved north choice.
    await expect(group).toBeVisible();
    await expect(requestWork).toHaveCount(0);
    await expect(page.getByText('완료된 서부 구매', { exact: true })).toHaveCount(0);
    await expect(pendingCard).toHaveCount(0);
    await expect(page.getByRole('button', { name: '결과 보기', exact: true })).toHaveCount(0);
    await expect(pendingCard.locator('.question-progress')).toHaveCount(0);
    expect(replies).toBe(1);
    expect(c.posts()).toBe(1);
    expect(await page.evaluate(() => (window as unknown as Channel).agentConnections)).toBe(2);
  } finally {
    await c.clean();
  }
});

test('server availability protects another conversation and a racing rejection preserves choices and draft', async ({
  page,
}) => {
  const c = await conversation(page, '동부 구매 요청을 집계해 주세요.');
  try {
    let serverBusy = true;
    await page.route(`**/api/projects/${c.id}/chat/availability`, (route) =>
      route.fulfill({ json: { busy: serverBusy } }),
    );
    const parent = {
      ...c.root,
      id: 'other-parent',
      conversation_id: 'c1',
      status: 'chat',
      parts: [],
      question: '서부 구매 요청을 확인해 주세요.',
      answer: { ...c.child.answer, status: 'chat', rows: [], columns: [], sql: '', message: '' },
    };
    const children = [0, 1].map((index) => ({
      ...c.child,
      id: `other-choice-${index}`,
      conversation_id: 'c1',
      agent_turn_id: parent.id,
      status: 'needs_clarification',
      question: `서부 ${index + 1}팀 구매 요청`,
      answer: {
        ...c.child.answer,
        status: 'needs_clarification',
        rows: [],
        columns: [],
        sql: '',
        clarification: {
          kind: 'choice',
          term: '집계 범위',
          question: '포함할 범위를 선택하세요.',
          options: [
            { label: '승인된 요청', description: '', meaning: '', refers: [] },
            { label: '모든 요청', description: '', meaning: '', refers: [] },
          ],
        },
      },
    }));
    await page.route(`**/api/projects/${c.id}/chat/conversations/c1/questions`, (route) =>
      route.fulfill({ json: { questions: [parent, ...children] } }),
    );
    await page.route(`**/api/projects/${c.id}/chat/conversations/c1/turns`, (route) =>
      route.fulfill({
        json: {
          turns: [
            {
              ...c.turn,
              id: parent.id,
              conversation_id: 'c1',
              status: 'completed',
              question_ids: children.map((child) => child.id),
            },
          ],
        },
      }),
    );
    let refused = 0;
    await page.route(`**/api/projects/${c.id}/chat/turns`, (route) => {
      refused++;
      serverBusy = true;
      return route.fulfill({
        status: 429,
        json: { detail: '에이전트가 이전 질문을 처리 중입니다. 완료한 뒤 다시 질문하세요.' },
      });
    });
    await conversationHistory(page);
    await page.locator('.sidebar-history-item').first().click();
    const group = page.getByRole('region', { name: '확인할 사항', includeHidden: true });
    await expect(group).toBeHidden();
    await expect(page.locator('.composer-notice')).toContainText('다른 응답이 진행 중');
    await expect(page.locator('.conversation-progress-choose')).toHaveCount(0);
    await c.box.fill('다음 질문으로 남길 구매 요청 설명');
    await page.screenshot({ path: '/private/tmp/knoria-cross-conversation-busy-protected.png' });
    expect(refused).toBe(0);
    serverBusy = false;
    await c.finish([], '동부 요청 확인을 마쳤습니다.');
    await expect(group.getByRole('radio', { name: '승인된 요청', exact: true })).toBeEnabled();
    await expect(page.locator('.composer-notice')).toHaveCount(0);
    await group.getByRole('radio', { name: '승인된 요청', exact: true }).check();
    await group.getByRole('tab', { name: children[1].question, exact: true }).click();
    await group.getByRole('radio', { name: '모든 요청', exact: true }).check();
    await group.getByRole('tab', { name: '검토', exact: true }).click();
    await c.box.fill('다음 질문으로 남길 구매 요청 설명');
    await expect(
      group.getByRole('button', { name: '답변 제출하고 계속', exact: true }),
    ).toBeEnabled();
    await page.screenshot({ path: '/private/tmp/knoria-cross-conversation-busy-before.png' });
    await group.getByRole('button', { name: '답변 제출하고 계속', exact: true }).click();
    await expect.poll(() => refused).toBe(1);
    await expect(page.locator('.composer-error')).toContainText('이전 질문을 처리 중');
    await expect(page.locator('.composer-notice')).toContainText('다른 응답이 진행 중');
    await expect(c.box).toHaveValue('다음 질문으로 남길 구매 요청 설명');
    await expect(group).toBeHidden();
    serverBusy = false;
    await expect(group).toBeVisible({ timeout: 10_000 });
    await expect(group.getByText('선택 완료 2 / 2', { exact: true })).toBeVisible();
    await group.getByRole('tab', { name: children[0].question, exact: true }).click();
    await expect(group.getByRole('radio', { name: '승인된 요청', exact: true })).toBeChecked();
    expect(await page.evaluate(() => (window as unknown as Channel).agentConnections)).toBe(1);
  } finally {
    await c.clean();
  }
});

test('progress opens the calculation in the answer explorer, on how it was made, with nothing stacked', async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const c = await conversation(page);
  try {
    const calculation = {
      ...c.child,
      answer: { ...c.child.answer, engine: 'direct', sql: 'SELECT 12 AS count' },
    };
    await c.finish([calculation]);
    const trigger = page.locator('button.current-stage-settled').first();
    const history = await openProgress(page);
    // The steps say no SQL; the calculation's own steps beneath them do.
    await expect(history).not.toContainText('SELECT 12 AS count');
    // One surface: the explorer beside the conversation, no window of its own on top.
    const explorer = answerExplorer(page);
    await expect(page.locator('dialog[open]')).toHaveCount(0);
    await expect(explorer.getByRole('heading', { level: 2 })).toBeFocused();
    await expect(explorer.getByRole('tab', { name: '이 답을 만든 과정' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    await expect(explorer.locator('pre')).toContainText('SELECT 12 AS count');
    if (process.env.KNORIA_EXPLORER_SHOT) {
      await page.screenshot({ path: process.env.KNORIA_EXPLORER_SHOT, animations: 'disabled' });
    }
    await page.screenshot({ path: info.outputPath('explorer-from-progress.png') });
    // Folded, it says only how long it took; it opens with its rows.
    await history.getByRole('button', { name: /진행 흐름/ }).click();
    await expect(history.locator('.progress-timeline')).toHaveCount(0);
    await history.getByRole('button', { name: /진행 흐름/ }).click();
    await expect(history.locator('.progress-timeline > li').first()).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(explorer).toHaveCount(0);
    await expect(trigger).toBeFocused();
    // Opened from the answer, the explorer starts on its overview, not the tab left before.
    await page.locator('.answer-evidence > button').first().click();
    await expect(explorer.getByRole('tab', { name: '한눈에 보기' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    await explorer
      .locator('.answer-explorer-tools')
      .getByRole('button', { name: 'SQL 보기', exact: true })
      .click();
    await expect(
      page.getByRole('dialog', { name: 'SQL', exact: true }).locator('pre'),
    ).toContainText('SELECT');
  } finally {
    await c.clean();
  }
});

for (const [width, height] of [
  [320, 640],
  [390, 844],
  [844, 390],
  [1250, 900],
])
  test(`what an answer was missing is written inside the card and over no button at ${width}px`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width, height });
    const c = await conversation(page);
    try {
      const sent: unknown[] = [];
      await page.route('**/questions/*/feedback', (route) => {
        sent.push(route.request().postDataJSON());
        return route.fulfill({ json: { helpful: false } });
      });
      await c.progress({ question_ids: [c.child.id] });
      await c.finish([{ ...c.child, project_id: c.id }]);
      const card = page.locator(`.answer-slot[data-question-id="${c.child.id}"]`);
      const toggle = card.getByRole('button', { name: '도움이 안 됐어요' });
      await toggle.click();
      const field = card.getByLabel('무엇이 아쉬웠나요? (선택)');
      await expect(field).toBeFocused();
      const send = card.getByRole('button', { name: '알리기' });
      await expect(send).toBeInViewport({ ratio: 1 });
      await page.screenshot({ path: info.outputPath('feedback.png'), animations: 'disabled' });
      const inside = (await card.boundingBox())!;
      const form = (await card.locator('form').boundingBox())!;
      expect(form.x).toBeGreaterThanOrEqual(Math.max(0, inside.x));
      expect(form.x + form.width).toBeLessThanOrEqual(Math.min(width, inside.x + inside.width));
      // Each button is still what a finger on it meets.
      const covered = await card.getByRole('button').evaluateAll((buttons) =>
        buttons
          .filter((button) => {
            button.scrollIntoView({ block: 'nearest' });
            const box = button.getBoundingClientRect();
            const met = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
            return !met || !button.contains(met);
          })
          .map((button) => button.textContent || button.getAttribute('aria-label')),
      );
      expect(covered).toEqual([]);
      await field.fill('취소한 주문이 섞였어요');
      await field.press('Enter');
      await expect(card.getByRole('status')).toContainText('고맙습니다');
      expect(sent).toEqual([{ helpful: false, reason: '취소한 주문이 섞였어요' }]);
    } finally {
      await c.clean();
    }
  });

/** Numbers a query wrote and no plan described, with the reply that says them again. */
const written = (rows: [string, string, string, string][]) => ({
  question: '매장별 평점과 주문 수',
  engine: 'direct',
  sql: `SELECT s.name AS "매장", s.store_id AS "매장 번호", s.rating AS "평점", COUNT(*) AS "주문 수"
    FROM shop.stores s JOIN shop.orders o ON o.store_id = s.store_id GROUP BY 1, 2, 3`,
  columns: ['매장', '매장 번호', '평점', '주문 수'],
  column_types: ['varchar', 'bigint', 'double', 'bigint'],
  rows,
});

test('numbers a query worked out stand to the right, their points in line, and an ID stays as it is', async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 1250, height: 900 });
  const c = await conversation(page, '매장별 평점과 주문 수를 보여줘');
  try {
    const rows: [string, string, string, string][] = [
      ['강남', '10042', '4.25', '1250'],
      ['서초', '7', '4.5', '98'],
      ['송파', '10044', '4', '1001'],
    ];
    const answer = { ...c.child.answer, ...written(rows) };
    const table =
      '|매장|평점|매장 번호|주문 수|\n|---|---|---|---|\n' +
      rows.map(([name, id, rating, n]) => `|${name}|${rating}|${id}|${n}|`).join('\n');
    await c.progress({ question_ids: [c.child.id] });
    await c.finish([{ ...c.child, answer }], `강남의 주문이 가장 많습니다.\n\n${table}`);
    const card = page.locator(`.answer-slot[data-question-id="${c.child.id}"]`);
    await expect(card.getByRole('row')).toHaveText([
      /매장\s*매장 번호\s*평점\s*주문 수/,
      /강남\s*10042\s*4\.25\s*1250/,
      /서초\s*7\s*4\.5\s*98/,
      /송파\s*10044\s*4\s*1001/,
    ]);
    const columns = await card.locator('table').evaluate((drawn) => {
      const point = (cell: Element) => {
        const text = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT).nextNode() as Text;
        const range = document.createRange();
        range.setStart(text, 0);
        range.setEnd(text, /^\d+/.exec(text.data)?.[0].length ?? text.length);
        return range.getBoundingClientRect().right;
      };
      const lines = [...drawn.querySelectorAll('tbody tr')];
      return [0, 1, 2, 3].map((i) => {
        const cells = lines.map((line) => line.children[i]);
        const at = cells.map(point);
        const { textAlign, color } = getComputedStyle(cells[0]);
        return { textAlign, color, apart: Math.max(...at) - Math.min(...at) };
      });
    });
    expect(columns.map(({ textAlign }) => textAlign)).toEqual(['left', 'left', 'right', 'right']);
    // As dark as what the row is about; the digits before the point end at one place.
    expect(columns[2].color).toBe(columns[0].color);
    expect(columns[3].color).toBe(columns[0].color);
    expect(columns[2].apart).toBeLessThan(1);
    expect(columns[3].apart).toBeLessThan(1);
    // The reply's table is the one above it, in another order: one line, that opens in its place.
    const reply = page.locator('.agent-answer-tail');
    await expect(reply).toContainText('강남의 주문이 가장 많습니다.');
    const again = reply.locator('details.repeated-table');
    await expect(again).toHaveCount(1);
    await expect(again.getByRole('table')).toBeHidden();
    await page.screenshot({ path: info.outputPath('numbers.png'), animations: 'disabled' });
    await again.getByText('위 결과의 표와 같은 내용').click();
    await expect(again.getByRole('row')).toHaveCount(4);
    await expect(again.getByRole('table')).toContainText('10044');
  } finally {
    await c.clean();
  }
});

/** An answer of `count` rows under its question, and the frame of its table. */
async function longTable(page: Page, count: number) {
  const c = await conversation(page, '매장별 평점과 주문 수를 모두 보여줘');
  const rows = Array.from({ length: count }, (_, i): [string, string, string, string] => [
    `매장 ${i + 1}`,
    String(10_000 + i),
    '4.5',
    String(900 - i),
  ]);
  const listed = { ...c.child, answer: { ...c.child.answer, ...written(rows) } };
  const frame = page.locator('.answer-table-wrap');
  try {
    await c.progress({ question_ids: [listed.id] });
    await c.finish([listed], '매장을 모두 담았습니다.');
    await expect(frame).toBeVisible();
  } catch (error) {
    await c.clean();
    throw error;
  }
  const head = frame.getByRole('columnheader', { name: '매장', exact: true });
  const last = frame.getByText(`매장 ${count}`, { exact: true });
  // The rows under its head and over where the thread fades out.
  const clear = () =>
    frame.evaluate((el) => {
      const thread = el.closest('.question-thread')!;
      const fade = parseFloat(getComputedStyle(thread).getPropertyValue('--thread-fade'));
      const from = el.querySelector('th')!.getBoundingClientRect().bottom - 1;
      const to = thread.getBoundingClientRect().bottom - fade + 1;
      return [...el.querySelectorAll('tbody tr')]
        .map((row) => row.getBoundingClientRect())
        .filter((row) => row.top >= from && row.bottom <= to).length;
    });
  return { clean: c.clean, frame, head, last, clear };
}

for (const count of [8, 120])
  test(`a table of ${count} rows can be read to its end in a window of any height`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width: 844, height: 390 });
    const { clean, frame, head, last, clear } = await longTable(page, count);
    try {
      // A phone on its side, two with a bar over their thread, an upright one and a desk.
      for (const [width, height, tall, rowsClear] of [
        [844, 390, 210, 3],
        [667, 375, 143, 2],
        [568, 320, 88, 1],
        [390, 844, 420, 9],
        [1250, 900, 420, 9],
      ]) {
        await page.setViewportSize({ width, height });
        const inside = () => frame.evaluate((el) => [el.clientHeight + 2, el.scrollHeight + 2]);
        if (count === 8) {
          // Few enough rows: the frame holds them all, and only the page moves.
          await expect.poll(async () => (await inside())[0]).toBeGreaterThan(300);
          expect(new Set(await inside()).size).toBe(1);
          await last.scrollIntoViewIfNeeded();
        } else {
          await expect.poll(async () => (await inside())[0]).toBe(tall);
          await frame.evaluate((el) => {
            el.scrollTo(0, 0);
            el.scrollIntoView({ block: 'start' });
          });
          expect(await clear()).toBeGreaterThanOrEqual(rowsClear);
          await page.screenshot({
            path: info.outputPath(`${width}-start.png`),
            animations: 'disabled',
          });
          await frame.evaluate((el) => el.scrollTo(0, el.scrollHeight));
          await expect(head).toBeInViewport({ ratio: 1 });
        }
        await expect(last).toBeInViewport({ ratio: 1 });
        await page.screenshot({ path: info.outputPath(`${width}.png`), animations: 'disabled' });
      }
    } finally {
      await clean();
    }
  });

test('in the lowest window a wheel over a long table reaches its last row, then moves the page', async ({
  page,
}) => {
  await page.setViewportSize({ width: 568, height: 320 });
  const { clean, frame, head, last } = await longTable(page, 120);
  try {
    const thread = page.locator('.question-thread');
    const paged = () => thread.evaluate((el) => el.scrollTop);
    await frame.evaluate(async (el) => {
      el.scrollIntoView({ block: 'start' });
      el.scrollTo(0, el.scrollHeight - el.clientHeight - 30);
      // Drawn there first: Firefox's wheel goes past what is not drawn yet.
      for (let drawn = 0; drawn < 2; drawn++) await new Promise(requestAnimationFrame);
    });
    const at = await paged();
    const box = (await frame.boundingBox())!;
    await page.mouse.move(box.x + 24, box.y + 60);
    for (let step = 0; step < 2; step++) await page.mouse.wheel(0, 20);
    await expect(last).toBeInViewport({ ratio: 1 });
    await expect(head).toBeInViewport({ ratio: 1 });
    expect(await paged()).toBe(at);
    // Nobody is held inside.
    await expect
      .poll(async () => {
        await page.mouse.wheel(0, 20);
        return paged();
      })
      .toBeGreaterThan(at);
  } finally {
    await clean();
  }
});

test('a small grouped answer reads plainly: one footer row, no repeated reason, a flat explorer', async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const c = await conversation(page, '2023년 6월 결제 건수를 매장 ID별로 보여줘');
  try {
    const reason = '2023년 6월에 접수된 결제를 매장 ID별로 셌습니다.';
    const grouped = {
      ...c.child,
      question: '2023년 6월 매장 ID별 결제 건수',
      answer: {
        ...c.child.answer,
        question: '2023년 6월 매장 ID별 결제 건수',
        columns: ['매장 ID', '결제 건수'],
        column_types: ['int', 'bigint'],
        rows: [
          ['1', '2311'],
          ['2', '2320'],
        ],
        engine: 'queryspec',
        sql: "SELECT store_id, COUNT(*) FROM payment WHERE payment_date >= DATE '2023-06-01' GROUP BY store_id",
        knowledge_version: 9,
        reason_shown: reason,
        notes: [
          { code: 'text.reading', params: {}, text: '결제일 기준으로 셌습니다.' },
          { code: 'text.reading', params: {}, text: '환불도 결제 건수에 포함했습니다.' },
        ],
        spec: {
          measures: [{ metric: null, label: '결제 건수', aggregation: 'count', divide_by: null }],
          dimensions: [
            { table: 'shop.orders', column: 'channel', label: '매장 ID', time_grain: null },
          ],
          period: { start: '2023-06-01', end: '2023-06-30' },
          reason: '',
          assumed_terms: [{ term: '결제 건수', meaning: '결제 기록의 수', refers: [] }],
        },
        read: {
          knowledge_version: 9,
          tables: [{ id: 'shop.orders', label: '결제' }],
          joins: [],
          joins_complete: true,
          rules: [],
          filters: [],
          periods: [
            {
              table: 'shop.orders',
              key: 'payment_date',
              start: '2023-06-01',
              end: '2023-06-30',
              how: '',
            },
          ],
        },
      },
    };
    await c.progress({ question_ids: [grouped.id] }, false);
    c.setQuestions([c.root, grouped]);
    await c.finish([grouped], `${reason} 매장 1은 **2,311건**, 매장 2는 **2,320건**입니다.`);
    const card = page.locator(`.answer-slot[data-question-id="${grouped.id}"]`);
    await expect(card.getByRole('table')).toBeVisible();
    // The prose under the card already says the reason: the card does not say it again.
    await expect(page.locator('.agent-answer-tail')).toContainText(reason);
    await expect(card.locator('.answer-reason')).toHaveCount(0);
    // One footer row: the explorer first, the notes and terms beside it, Knoria AI at the end.
    const information = card.getByRole('group', { name: '답변 정보' });
    const row = (await card.locator('.answer-footer').boundingBox())!;
    expect(row.height).toBeLessThan(48);
    await expect(information.getByRole('button').first()).toHaveText('자세히 보기');
    await expect(information.getByRole('button', { name: '해석 노트 2' })).toBeVisible();
    const terms = information.getByRole('button', { name: '용어 해석 확인 · 1개' });
    await terms.click();
    await expect(card.getByText('결제 기록의 수', { exact: false })).toBeVisible();
    await terms.click();
    await expect(
      card.getByRole('group', { name: '답변 도구' }).getByRole('button', { name: 'Knoria AI' }),
    ).toBeVisible();
    // The version is the explorer's to show; the card says it to a screen reader only.
    await expect(information.getByText('지식 v9')).toHaveClass('visually-hidden');
    expect(await page.evaluate(() => document.documentElement.scrollHeight)).toBeLessThanOrEqual(
      900,
    );
    await page.screenshot({ path: info.outputPath('declutter-card.png') });
    await information.getByRole('button', { name: '자세히 보기' }).click();
    const explorer = answerExplorer(page);
    await expect(explorer.getByText('지식 v9')).toBeVisible();
    // Two comparable values over one table: a flat infographic of the grouping and its
    // results, not the 3D board; the model stays a tool away.
    await expect(explorer.locator('.answer-infographic')).toBeVisible();
    await expect(explorer.locator('.answer-board-viewport')).toHaveCount(0);
    await expect(explorer.getByRole('button', { name: '1 · 2,311 선택' })).toBeVisible();
    await expect(explorer.getByRole('button', { name: '모형으로 보기' })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollHeight)).toBeLessThanOrEqual(
      900,
    );
  } finally {
    await c.clean();
  }
});

for (const width of [1440, 390]) {
  test(`plain questions keep the composer quiet until multiple items exist at ${width}px`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const c = await conversation(page, '최근 7일 일별 총 매출');
    try {
      const summary = page.locator('.question-composer > .conversation-progress');
      await expect(summary).toHaveCount(0);
      await c.progress({
        model_calls: 1,
        narration: [
          { sequence: 1, source: 'agent', kind: 'preface', text: '최근 7일 매출을 확인합니다.' },
        ],
      });
      await expect(summary).toHaveCount(0);
      const sidebar = await conversationHistory(page);
      await expect(sidebar.locator('.deck-source-card')).toBeVisible();
      await expect(sidebar.getByRole('button', { name: '새 대화', exact: true })).toBeVisible();
      await page.screenshot({
        path: info.outputPath('sidebar-actions.png'),
        animations: 'disabled',
      });
      if (width < 600) await page.keyboard.press('Escape');
      const second = { ...c.child, id: 'query-second', status: 'running', answer: null };
      c.setQuestions([c.root, c.child, second]);
      await c.progress({ question_ids: [c.child.id, second.id] });
      await expect(summary).toBeVisible();
      await expect(summary).toContainText('요청한 항목을 확인하고 있습니다');
      await expect(summary).not.toContainText('선택한 항목');
      await c.finish([c.child, { ...second, status: 'answered', answer: c.child.answer }]);
      // The reply now shows both results: the line over the composer has nothing to add.
      await expect(page.locator('.stored-report .stored-report-result')).toHaveCount(2);
      await expect(summary).toHaveCount(0);
    } finally {
      await c.clean();
    }
  });
}

for (const width of [1440, 390, 320]) {
  test(`only the current stage shows, replaced in place, then settles to one line at ${width}px`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const c = await conversation(page, '청구지 국가별로 나눠서 보여줘');
    try {
      await c.progress({
        narration: [
          { sequence: 1, source: 'agent', kind: 'preface', text: '청구지 국가별로 계산합니다.' },
        ],
      });
      const workspace = page.getByRole('region', { name: '답변 진행' });
      const stage = workspace.locator('.current-stage');
      const currentName = stage.locator('.current-stage-name:not([data-leaving])');
      await page.evaluate(() => document.fonts.ready);
      const codes = [
        'understanding',
        'reading_data',
        'reviewing_results',
        'reading_data',
        'preparing_knowledge',
        'interpreting_question',
        'reading_data',
        'reviewing_results',
        'checking_answer',
      ];
      const names: Record<string, string> = {
        understanding: '질문 이해',
        reading_data: '데이터 조회',
        reviewing_results: '결과 검토',
        preparing_knowledge: '프로젝트 지식 준비',
        interpreting_question: '계산 기준 정리',
        checking_answer: '답변 점검',
      };
      const progress = (count: number, elapsed = 2500) => {
        const history = Array.from({ length: count }, (_, index) => ({
          sequence: index + 1,
          step: codes[index % codes.length],
          text: codes[index % codes.length],
          words: {},
          started_at: new Date(Date.parse(c.root.asked_at) + index * 500).toISOString(),
          finished_at: index === count - 1 ? null : c.root.asked_at,
          elapsed_ms: elapsed,
        }));
        return {
          ...history.at(-1)!,
          type: 'progress',
          turn_id: c.turn.id,
          language: 'ko',
          turn_elapsed_ms: count * elapsed,
          finished: false,
          first_result_ms: null,
          total_ms: null,
          history,
        };
      };
      let start = 0;
      for (const count of [1, 3, 9, 18]) {
        await c.emit(progress(count));
        const name = names[codes[(count - 1) % codes.length]];
        await expect(agentWorking(page)).toContainText(name);
        // The stage it is on, alone: earlier stages are not stacked beside or above it
        // (the name that gave way rolls out, marked leaving, until it is gone).
        await expect(stage.locator('.current-stage-item')).toHaveCount(1);
        await expect(currentName).toHaveText(name);
        await expect(stage.locator('.thinking-mark')).toHaveCount(1);
        await expect(stage.locator('.thinking-mark img')).toHaveAttribute('src', '/brand-mark.svg');
        if (count === 1) {
          await expect(agentCurrentStep(page)).toContainText('질문의 지표와 기간을 확인합니다.');
        }
        const overflow = await stage.evaluate((node) => node.scrollWidth - node.clientWidth);
        expect(overflow).toBeLessThanOrEqual(1);
        // The stage sits right beneath the introduction it follows (time order), at the
        // reply's paragraph rhythm: no empty band between them.
        await expect(async () => {
          const [box, prose] = await Promise.all([
            stage.boundingBox(),
            page.locator('.agent-prose').first().boundingBox(),
          ]);
          const gap = box!.y - (prose!.y + prose!.height);
          expect(gap).toBeGreaterThanOrEqual(0);
          expect(gap).toBeLessThanOrEqual(40);
        }).toPass();
        start = (await stage.boundingBox())!.height;
      }
      await page.screenshot({ path: info.outputPath('current-stage.png') });
      // The swap moves as a ticker: in the one box, the name that ends rolls up and out
      // (marked leaving, fading) as the next rolls up into its place. Every frame of it the
      // two stand at the same left edge: the next never shows beside the one that ends.
      await stage.evaluate((node) => {
        const gaps: number[] = [];
        (window as unknown as { nameGaps: number[] }).nameGaps = gaps;
        const started = performance.now();
        const sample = () => {
          const names = [...node.querySelectorAll('.current-stage-name')];
          if (names.length === 2) {
            const [a, b] = names.map((n) => n.getBoundingClientRect().left);
            gaps.push(Math.abs(a - b));
          }
          if (performance.now() - started < 2500) requestAnimationFrame(sample);
        };
        requestAnimationFrame(sample);
      });
      await c.emit(progress(19));
      const nameRows = stage.locator('.current-stage-name');
      await expect.poll(() => nameRows.count(), { intervals: [20] }).toBe(2);
      await expect(stage.locator('.current-stage-item')).toHaveCount(1);
      await expect(stage.locator('.current-stage-name[data-leaving]')).toHaveCount(1);
      // The leaving name fades as it goes (sampled while both are there).
      await expect
        .poll(
          async () =>
            Math.min(
              ...(await nameRows.evaluateAll((nodes) =>
                nodes.map((node) => Number(getComputedStyle(node).opacity)),
              )),
            ),
          { intervals: [20] },
        )
        .toBeLessThan(1);
      await expect(nameRows).toHaveCount(1);
      await expect(currentName).toHaveText('질문 이해');
      const gaps = await page.evaluate(
        () => (window as unknown as { nameGaps: number[] }).nameGaps,
      );
      expect(gaps.length).toBeGreaterThan(0);
      expect(Math.max(...gaps)).toBeLessThanOrEqual(0.5);
      await c.emit(progress(20));
      await expect(stage.locator('.current-stage-name[data-leaving]')).toHaveCount(1);
      await page.screenshot({ path: info.outputPath('finishing.png') });
      await expect(currentName).toHaveText('데이터 조회');
      await expect(nameRows).toHaveCount(1);
      await expect(stage.locator('.current-stage-item')).toHaveCount(1);
      // Settling, the box glides down to its one line (the prose with it), not in a snap.
      // Sampled from before the finish until the settle's 1.5 s after it settled, however
      // many frames the machine draws (a slow runner draws fewer than 60) and however long
      // the finish takes to arrive: the window is counted from the settling, not the start.
      await stage.evaluate((node) => {
        const heights: number[] = [];
        const held = window as unknown as {
          heights: number[];
          sampled: boolean;
          until: number | null;
        };
        held.heights = heights;
        held.sampled = false;
        held.until = null;
        const sample = () => {
          heights.push(node.getBoundingClientRect().height);
          if (held.until === null || performance.now() < held.until) requestAnimationFrame(sample);
          else held.sampled = true;
        };
        requestAnimationFrame(sample);
      });
      await c.finish([c.child], '청구지 국가별 계산을 확인했습니다.');
      await expect(stage.locator('.current-stage-settled')).toContainText('확인 완료 · 20단계');
      await page.evaluate(() => {
        (window as unknown as { until: number }).until = performance.now() + 1500;
      });
      await page.waitForFunction(() => (window as unknown as { sampled: boolean }).sampled);
      const heights = await page.evaluate(
        () => (window as unknown as { heights: number[] }).heights,
      );
      const end = heights.at(-1)!;
      expect(end).toBeLessThan(start - 1);
      // A glide passes through heights between (a snap through none): however few frames
      // the machine draws in it, at least one of them is on the way down.
      const between = heights.filter((h) => h < start - 0.5 && h > end + 0.5);
      expect(between.length).toBeGreaterThanOrEqual(1);
      expect(heights.every((h, i) => i === 0 || h <= heights[i - 1] + 0.5)).toBe(true);
      await expect(stage.locator('.current-stage-item')).toHaveCount(1);
      await expect(stage.locator('.thinking-mark')).toHaveCount(0);
      await page.screenshot({ path: info.outputPath('settled.png') });
      await page.reload();
      await expect(page.locator('.current-stage-settled')).toContainText('확인 완료 · 20단계');
      const savedHistory = await openProgress(page);
      const rows = savedHistory.locator('.progress-timeline > li');
      await expect(rows).toHaveCount(20);
      await expect(rows.first()).toContainText('질문을 이해했습니다');
      await expect(rows.nth(1).locator('.progress-timeline-at')).toHaveText(/^\+[\d,]+ ms$/);
      await expect(rows.locator('.progress-timeline-dot')).toHaveCount(0);
      await page.screenshot({ path: info.outputPath('timeline.png') });
      expect(c.posts()).toBe(1);
    } finally {
      await c.clean();
    }
  });
}

for (const width of [1440, 390]) {
  test(`a completed answer retrieves delayed result records without another event at ${width}px`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const c = await conversation(page, '최근 7일 일별 총 매출');
    try {
      const introduction = '최근 7일의 일별 총 매출을 데이터에서 계산해 보겠습니다.';
      await c.progress({
        narration: [{ sequence: 1, source: 'agent', kind: 'preface', text: introduction }],
        question_ids: [c.child.id],
        calls: [{ id: 'ask', name: 'ask', status: 'running', elapsed_ms: 0 }],
      });
      const empty = {
        ...c.child,
        status: 'not_answerable',
        answer: {
          ...c.child.answer,
          status: 'not_answerable',
          rows: [],
          columns: [],
          message: '요청 기간에는 데이터가 없습니다. 최신 데이터는 2013-12-22까지입니다.',
          notes: [
            {
              code: 'period.no_data',
              params: { start: '2026-11-06', end: '2026-11-12', newest: '2013-12-22' },
              text: '',
            },
          ],
        },
      };
      const reply =
        '최근 7일에는 데이터가 없습니다. 최신 데이터는 2013-12-22까지입니다.\n\n데이터가 없다는 것이 매출이 0이라는 뜻은 아닙니다.';
      const final = await c.finish([empty], reply, []);
      const workspace = page.getByRole('region', { name: '답변 진행' });
      await expect(workspace.getByRole('status')).toContainText('결과 불러오는 중');
      await expect(workspace).not.toContainText('확인 완료');
      await page.screenshot({ path: info.outputPath('waiting-for-results.png') });
      // The final list becomes available without any further SSE/WebSocket event.
      c.setQuestions([final, empty]);
      await expect(page.locator('.agent-answer-tail .agent-prose p')).toHaveText(
        reply.split('\n\n'),
      );
      await expect(page.locator('.agent-results')).toContainText('2013-12-22');
      await expect(workspace.getByRole('status')).toContainText('확인 완료');
      await page.screenshot({ path: info.outputPath('results-loaded.png') });
      expect(c.posts()).toBe(1);
    } finally {
      await c.clean();
    }
  });
}

for (const width of [1440, 390]) {
  test(`an empty AI response retries in the same conversation at ${width}px`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const c = await conversation(page, '최근 7일 일별 총 매출');
    try {
      const step = {
        sequence: 2,
        step: 'retrying_model',
        text: 'AI 연결을 다시 시도하고 있습니다',
        words: {},
        started_at: new Date().toISOString(),
        finished_at: null,
        elapsed_ms: 0,
      };
      await c.progress({ model_calls: 2 });
      await c.emit({
        ...step,
        type: 'progress',
        turn_id: c.turn.id,
        language: 'ko',
        turn_elapsed_ms: 21000,
        finished: false,
        first_result_ms: null,
        total_ms: null,
        history: [step],
      });
      const workspace = page.getByRole('region', { name: '답변 진행' });
      await expect(workspace.getByRole('status')).toContainText('연결 복구를 시도합니다.');
      await expect(page.getByText('완료하지 못한 확인이 있습니다')).toHaveCount(0);
      await expect(page.locator('.qa-question')).toHaveText([c.root.question]);
      await page.screenshot({ path: info.outputPath('retrying.png'), animations: 'disabled' });
      await c.finish([], '요청한 기간에는 데이터가 없습니다. 최신 데이터는 2013-12-22까지입니다.');
      await expect(page.locator('.agent-prose')).toHaveText(
        '요청한 기간에는 데이터가 없습니다. 최신 데이터는 2013-12-22까지입니다.',
      );
      await expect(workspace.getByRole('status')).toContainText('확인 완료');
      expect(c.posts()).toBe(1);
    } finally {
      await c.clean();
    }
  });
}

for (const width of [1440, 390, 320]) {
  test(`the introduction stays anchored through calculation changes and completion at ${width}px`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const c = await conversation(page, '최근 7일 일별 총 매출');
    try {
      const introduction = {
        sequence: 1,
        source: 'agent' as const,
        kind: 'preface',
        text: '최근 7일 일별 총 매출을 데이터에서 계산하겠습니다.',
      };
      await c.progress({ narration: [introduction] });
      await expect(page.locator('.agent-prose')).toHaveText(introduction.text);
      const workspace = page.getByRole('region', { name: '답변 진행' });
      await expect(workspace).toBeVisible();
      // Capture the parsed paragraph, not the lazy markdown loader's plain-text fallback.
      await expect(page.locator('.agent-prose .model-word').first()).toBeVisible();
      await page.evaluate(() => document.fonts.ready);
      const stageBounds = (await workspace.locator('.current-stage').boundingBox())!;
      const nameBounds = (await workspace.locator('.current-stage-head').boundingBox())!;
      const proseBounds = (await page.locator('.agent-prose').boundingBox())!;
      // The stage alone (no history control beside it) sits under the prose it follows.
      await expect(workspace.getByRole('button')).toHaveCount(0);
      expect(nameBounds.y).toBeGreaterThanOrEqual(stageBounds.y);
      expect(proseBounds.y + proseBounds.height).toBeLessThanOrEqual(stageBounds.y);
      const surface = await workspace.elementHandle();
      const introductionNode = await page.locator('.agent-prose p').elementHandle();
      const geometry = () =>
        workspace.evaluate((node) => {
          const thread = node.closest('.question-thread')!;
          const prose = node.closest('.agent-exchange')!.querySelector('.agent-prose')!;
          return {
            top:
              node.getBoundingClientRect().top -
              thread.getBoundingClientRect().top +
              thread.scrollTop,
            height: node.getBoundingClientRect().height,
            proseTop:
              prose.getBoundingClientRect().top -
              thread.getBoundingClientRect().top +
              thread.scrollTop,
            // The surface follows the prose (time order): never over it.
            gap: node.getBoundingClientRect().top - prose.getBoundingClientRect().bottom,
            overflow: node.scrollWidth - node.clientWidth,
          };
        });
      const before = await geometry();
      const plan: CurrentCalculation = {
        question_id: c.child.id,
        revision: 2,
        attempt: 1,
        stage: 'queryspec',
        step: 'query',
        measures: ['총 매출'],
        groups: ['일자'],
        filters: [],
        relationships: [],
        period: '2026-11-06 ~ 2026-11-12',
      };
      // The criteria come in above the stage: their block grows to its content's height and
      // the stage glides down with it, never jumps a frame (it fell 116px at once before,
      // 2026-11-21). The block's height in every frame, until it stands at its content's.
      await workspace.evaluate((node) => {
        const glide = { heights: [] as number[], done: false };
        (window as unknown as { criteriaGlide: typeof glide }).criteriaGlide = glide;
        const sample = () => {
          const block = node.closest('.agent-exchange')!.querySelector('.agent-workspace-context');
          if (block) {
            const height = block.getBoundingClientRect().height;
            glide.heights.push(height);
            glide.done = height > 0 && Math.abs(height - block.scrollHeight) <= 1;
          }
          if (!glide.done) requestAnimationFrame(sample);
        };
        requestAnimationFrame(sample);
      });
      await c.progress({
        progress: [
          { sequence: 2, phase: 'query', call_id: '', stage: 'queryspec', step: 'interpret' },
        ],
      });
      await expect(workspace.getByRole('status')).toContainText('계산 기준을 정리하고 있습니다.');
      await page.screenshot({ path: info.outputPath('criteria.png'), animations: 'disabled' });
      for (const plans of [[plan], [], [{ ...plan, revision: 4, attempt: 2 }]]) {
        await c.progress({
          current_plans: plans,
          progress: [
            ...c.turn.progress,
            {
              sequence: c.turn.progress.length + 1,
              phase: 'query',
              call_id: '',
              stage: 'queryspec',
              step: 'query',
            },
          ],
        });
        await expect(workspace.getByRole('status')).toContainText('정리한 기준으로 데이터를 조회');
        const basis = page.getByRole('region', { name: '현재 계산 기준' });
        if (plans.length) {
          await expect(basis).toContainText('총 매출');
          await expect(basis).toContainText('일자');
          await expect(basis).toContainText('2026-11-06 ~ 2026-11-12');
          const measure = (await basis
            .locator('[data-calculation-field="measures"]')
            .boundingBox())!;
          const group = (await basis.locator('[data-calculation-field="groups"]').boundingBox())!;
          if (width > 600) {
            expect(group.y).toBe(measure.y);
            expect(group.x - (measure.x + measure.width)).toBeLessThanOrEqual(34);
          } else {
            expect(group.y).toBeGreaterThan(measure.y);
          }
        } else {
          await expect(basis).toContainText('계산 기준을 확인하고 있습니다.');
          await expect(basis).not.toContainText('총 매출');
        }
        // While it works the introduction keeps its place; the surface stays under it
        // (the current criteria, shown between them, move only the surface).
        await expect(async () => {
          const current = await geometry();
          expect(current.proseTop).toBeCloseTo(before.proseTop, 0);
          expect(current.gap).toBeGreaterThanOrEqual(0);
          expect(current.overflow).toBeLessThanOrEqual(1);
        }).toPass();
      }
      await page.screenshot({ path: info.outputPath('query.png'), animations: 'disabled' });
      // The updates above can all come within one glide (0.45 s): read it once it stands.
      const sampled = () =>
        page.evaluate(
          () =>
            (window as unknown as { criteriaGlide: { heights: number[]; done: boolean } })
              .criteriaGlide,
        );
      await expect.poll(async () => (await sampled()).done).toBe(true);
      const glide = await sampled();
      const full = glide.heights.at(-1)!;
      expect(full).toBeGreaterThan(20); // the criteria came
      // Some frame shows the block between none and its full height, however far apart the
      // frames come: on CI's shared runner one late frame takes it most of the way at the
      // glide's start (a move of 60 to 100px between two frames, so a bound on that failed
      // there from 2026-12-02). Taking its whole height at once shows none.
      expect(glide.heights.some((height) => height > 1 && height < full - 1)).toBe(true);
      const empty = {
        ...c.child,
        question: c.root.question,
        answer: {
          ...c.child.answer,
          question: c.root.question,
          columns: ['일자', '총 매출'],
          rows: [],
          engine: 'queryspec',
          spec: {
            measures: [{ metric: 'revenue', label: '총 매출' }],
            dimensions: [
              { table: 'invoices', column: 'invoice_date', label: '일자', time_grain: 'day' },
            ],
            period: { start: '2026-11-06', end: '2026-11-12' },
            reason: '',
          },
          notes: [
            {
              code: 'period.no_data',
              params: { start: '2026-11-06', end: '2026-11-12', newest: '2013-12-22' },
              text: '',
            },
          ],
        },
      };
      await c.finish([empty], '요청한 기간에는 데이터가 없습니다. 매출이 0이라는 뜻은 아닙니다.');
      await expect(workspace.locator('.thinking-indicator')).toHaveCount(0);
      await expect(workspace.getByRole('status')).toContainText('확인 완료');
      await expect(page.locator('.agent-answer-tail')).toContainText(
        '매출이 0이라는 뜻은 아닙니다.',
      );
      const completedBasis = page.locator('.current-calculation-completed');
      await expect(completedBasis).toBeVisible();
      await expect(completedBasis).toHaveAttribute('open');
      // Settled to one quiet line under the reply: the introduction has not moved, and the
      // surface is shorter and last.
      await expect(workspace.locator('.current-stage-settled')).toContainText('확인 완료');
      await expect(async () => {
        const after = await geometry();
        expect(after.proseTop).toBeCloseTo(before.proseTop, 0);
        expect(after.height).toBeLessThan(before.height - 1);
        expect(after.overflow).toBeLessThanOrEqual(1);
        const tail = (await page.locator('.agent-answer-tail').boundingBox())!;
        const surfaceBox = (await workspace.boundingBox())!;
        expect(surfaceBox.y).toBeGreaterThanOrEqual(tail.y + tail.height - 1);
      }).toPass();
      expect(await surface!.evaluate((node) => node.isConnected)).toBe(true);
      expect(await introductionNode!.evaluate((node) => node.isConnected)).toBe(true);
      await page.screenshot({ path: info.outputPath('complete.png'), animations: 'disabled' });
      await expect(completedBasis.locator('dl')).toContainText('총 매출');
      await expect(completedBasis.locator('dl')).toContainText('2026-11-06 ~ 2026-11-12');
      await page.screenshot({
        path: info.outputPath('completed-basis.png'),
        animations: 'disabled',
      });
      await openProgress(page);
      await page.reload();
      const restoredBasis = page.locator('.current-calculation-completed');
      await expect(restoredBasis).toHaveCount(1);
      await expect(restoredBasis).not.toHaveAttribute('open');
      // Folded, it is its own words from the left edge of the result under it, and no taller;
      // opened, what was pressed stays where it was.
      const name = restoredBasis.locator('summary');
      const result = (await page.locator('.agent-result').first().boundingBox())!;
      const folded = (await name.boundingBox())!;
      expect(folded.x).toBeCloseTo(result.x, 0);
      expect((await restoredBasis.boundingBox())!.height).toBeCloseTo(folded.height, 0);
      await name.click();
      await expect(restoredBasis.locator('dl')).toContainText('2026-11-06 ~ 2026-11-12');
      const opened = (await name.boundingBox())!;
      expect(opened.x).toBeCloseTo(folded.x, 0);
      expect(opened.y).toBeCloseTo(folded.y, 0);
    } finally {
      await c.clean();
    }
  });
}

for (const width of [1440, 390]) {
  test(`a reviewed data draft stays out of the body and the final prose appears once at ${width}px`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const c = await conversation(page, '최근 7일 일별 총 매출');
    try {
      const introduction = '최근 7일 동안의 일별 총 매출을 데이터에서 계산합니다.';
      const draft =
        '요청하신 최근 7일의 일별 총 매출은 없습니다. 이 기간에는 청구 데이터가 없습니다.\n\n데이터가 없다는 것은 매출이 0원이라는 뜻이 아닙니다.\n\n데이터가 있는 마지막 7일을 조회해 드리겠습니다.';
      const final =
        '요청하신 최근 7일의 일별 총 매출은 없습니다. 이 기간에는 청구 데이터가 없습니다.\n\n최신 데이터는 2013-12-22까지입니다. 데이터가 없다는 것은 매출이 0원이라는 뜻이 아닙니다.\n\n총 매출에는 모든 청구서가 포함됩니다.';
      const empty = {
        ...c.child,
        question: c.root.question,
        status: 'not_answerable',
        answer: {
          ...c.child.answer,
          status: 'not_answerable',
          columns: [],
          rows: [],
          notes: [
            {
              code: 'period.no_data',
              params: { start: '2026-11-06', end: '2026-11-12', newest: '2013-12-22' },
              text: '',
            },
          ],
          message: '요청 기간에는 데이터가 없습니다.',
        },
      };
      c.setQuestions([c.root, empty]);
      await c.progress({
        model_calls: 1,
        narration: [{ sequence: 1, source: 'agent', kind: 'preface', text: introduction }],
        question_ids: [empty.id],
        calls: [{ id: 'calculation', name: 'ask', status: 'running', elapsed_ms: 0 }],
      });
      const workspace = page.getByRole('region', { name: '답변 진행' });
      await expect(page.locator('.agent-prose')).toHaveText(introduction);
      const before = await workspace.boundingBox();
      for (const text of [draft.slice(0, 38), draft]) {
        await c.progress({
          model_calls: 2,
          draft: text,
          calls: [{ id: 'calculation', name: 'ask', status: 'completed', elapsed_ms: 1000 }],
          progress: [{ sequence: 3, phase: 'review', call_id: '', stage: '', step: 'review' }],
        });
        await expect(page.locator('.agent-prose')).toHaveText(introduction);
        await expect(
          page.getByText('데이터가 있는 마지막 7일을 조회해 드리겠습니다.', { exact: true }),
        ).toHaveCount(0);
        expect(await workspace.boundingBox()).toEqual(before);
      }
      await page.screenshot({ path: info.outputPath('reviewing.png'), animations: 'disabled' });
      await c.progress({ status: 'completed', draft: '' });
      await page.evaluate(
        () =>
          new Promise<void>((resolve) => {
            let frames = 0;
            const next = () => (++frames === 12 ? resolve() : requestAnimationFrame(next));
            requestAnimationFrame(next);
          }),
      );
      await expect(page.locator('.agent-prose')).toHaveText(introduction);
      await c.finish([empty], final);
      const reply = page.locator('.agent-answer-tail .agent-prose');
      await expect(reply.locator('p')).toHaveText(final.split('\n\n'));
      await expect(
        page
          .locator('.agent-prose')
          .filter({ hasText: '요청하신 최근 7일의 일별 총 매출은 없습니다.' }),
      ).toHaveCount(1);
      await expect(reply.locator('.model-word')).toHaveCount(0);
      await expect(
        page.getByText('데이터가 있는 마지막 7일을 조회해 드리겠습니다.', { exact: true }),
      ).toHaveCount(0);
      const prior = page.locator(
        '.agent-exchange > .answer-slot:not(.agent-answer-tail) .agent-prose',
      );
      await expect(prior).toHaveText(introduction);
      // The reply, then the work's one line under it (time order).
      expect((await workspace.boundingBox())!.y).toBeGreaterThan((await reply.boundingBox())!.y);
      await page.screenshot({ path: info.outputPath('final.png'), animations: 'disabled' });
      await page.reload();
      await expect(page.locator('.agent-answer-tail .agent-prose p')).toHaveText(
        final.split('\n\n'),
      );
    } finally {
      await c.clean();
    }
  });
}

for (const width of [390, 1440]) {
  test(`a finished comparison has one reply and expandable sources at ${width}px`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width, height: 940 });
    const c = await conversation(page, '각 매장의 주문 건수와 평점을 비교해 주세요.');
    try {
      const grades = {
        ...c.child,
        question: '매장별 고객 평점',
        answer: {
          ...c.child.answer,
          question: '매장별 고객 평점',
          engine: 'direct',
          columns: ['매장', '평점'],
          column_types: ['varchar', 'double'],
          rows: [
            ['북부', '3.789'],
            ['남부', '3.126'],
          ],
          evidence: [
            {
              document_id: 'doc-score',
              document: '매장 평점 기준',
              segment: 0,
              kind: 'metric',
              quote: '평점은 구매자가 남긴 점수의 평균입니다.',
              text: '구매자의 평균 점수',
              about: '평점',
            },
          ],
        },
      };
      const counts = {
        ...c.child,
        question: '매장별 주문 수',
        id: 'query-orders',
        answer: {
          ...c.child.answer,
          question: '매장별 주문 수',
          columns: ['매장', '주문 수'],
          column_types: ['varchar', 'bigint'],
          rows: [
            ['북부', '23'],
            ['남부', '27'],
          ],
        },
      };
      await c.progress({
        question_ids: [grades.id, counts.id],
        narration: [
          { sequence: 1, source: 'agent', kind: 'preface', text: '두 매장 자료를 확인하겠습니다.' },
        ],
      });
      await c.finish(
        [grades, counts],
        '북부 매장은 평점이 높고 남부 매장은 주문이 많습니다.\n\n| 매장 | 평점 | 주문 수 |\n|---|---:|---:|\n| 북부 | 3.789 | 23 |\n| 남부 | 3.126 | 27 |',
      );
      const toggle = page.getByRole('button', { name: /계산 결과 2개와 근거/ });
      await expect(toggle).toHaveAttribute('aria-expanded', 'false');
      const thread = page.locator('.question-thread');
      // Both calculated tables, then the reply with the one table it wrote of the two.
      await expect(thread.locator('.stored-report').getByRole('table')).toHaveCount(2);
      await expect(thread.getByRole('table')).toHaveCount(3);
      await expect(thread.locator('.agent-answer-tail')).toContainText('3.789');
      await expect(thread.getByText('두 매장 자료를 확인하겠습니다.')).not.toBeVisible();
      await expect(page.locator('.question-composer .conversation-progress')).toHaveCount(0);
      await expect(thread.locator('.current-stage-settled')).toHaveCount(1);
      await expect(thread.getByRole('button', { name: '답변 복사' })).toHaveCount(1);
      expect(await thread.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
      await page.screenshot({ path: info.outputPath('compact.png'), animations: 'disabled' });
      await toggle.press('Enter');
      await expect(thread.getByRole('table')).toHaveCount(5);
      const docs = thread.getByRole('button', { name: /문서 근거/ });
      await docs.click();
      const dialog = page.getByRole('dialog');
      await expect(dialog).toContainText('평점은 구매자가 남긴 점수의 평균입니다.');
      await page.keyboard.press('Escape');
      await expect(docs).toBeFocused();
      await toggle.click();
      await expect(thread.getByRole('table')).toHaveCount(3);
    } finally {
      await c.clean();
    }
  });
}

for (const width of [390, 1440]) {
  test(
    'a report preserves both ranks and full displayed scores at ' + width + 'px',
    async ({ page }, info) => {
      await page.setViewportSize({ width, height: 940 });
      const c = await conversation(
        page,
        '센터별 출고 수와 평일 및 주말 서비스 점수 순위를 비교해 주세요.',
      );
      try {
        const rows = [
          ['북부', '9.405', '1', '3.12', '12'],
          ['남부', '7.33', '8', '6.024', '3'],
        ];
        const ranks = {
          ...c.child,
          question: '센터별 순위',
          answer: {
            ...c.child.answer,
            question: '센터별 순위',
            engine: 'direct',
            columns: ['센터', '평일', '평일 순위', '주말', '주말 순위'],
            rows,
            column_types: ['varchar', 'double', 'bigint', 'double', 'bigint'],
          },
        };
        const counts = {
          ...c.child,
          id: 'shipments',
          question: '센터별 출고 건수',
          answer: {
            ...c.child.answer,
            question: '센터별 출고 건수',
            columns: ['센터', '출고 건수'],
            rows: [
              ['북부', '17'],
              ['남부', '21'],
            ],
            column_types: ['varchar', 'bigint'],
          },
        };
        const shifts = {
          ...c.child,
          id: 'shifts',
          question: '센터별 시간대 출고',
          answer: {
            ...c.child.answer,
            question: '센터별 시간대 출고',
            columns: ['센터', '오전', '오후', '야간', '평균 시간'],
            rows: [
              ['북부', '4', '8', '5', '3.25'],
              ['남부', '6', '9', '6', '2.75'],
            ],
            column_types: ['varchar', 'bigint', 'bigint', 'bigint', 'double'],
          },
        };
        await c.progress({ question_ids: [ranks.id, counts.id, shifts.id] });
        // Each result is written once: the report can draw from the reply's own blocks.
        await c.finish(
          [ranks, counts, shifts],
          [
            '북부와 남부의 순위가 바뀌었습니다.',
            '## 센터별 출고 건수',
            '- 북부: 17건\n- 남부: 21건',
            '## 시간대별 출고',
            '|센터|오전|오후|야간|평균 시간|\n|---|---|---|---|---|\n|북부|4|8|5|3.25|\n|남부|6|9|6|2.75|',
            '## 순위 비교',
            '|센터|평일 (순위)|주말 (순위)|\n|---|---|---|\n|북부|9.405 (1위)|3.120 (12위)|\n|남부|7.330 (8위)|6.024 (3위)|',
          ].join('\n\n'),
        );
        const report = page.locator('.answer-report');
        await expect(report.locator('.report-bars')).toContainText('17건');
        if (width === 390) {
          const first = report.locator('.report-table-compact details').first();
          await first.locator('summary').press('Space');
          await expect(first.locator('dl')).toBeVisible();
          await expect(first.locator('dl')).toContainText('8');
          await expect(first).toContainText('3.25');
        } else {
          await expect(report.locator('.report-table-original')).toBeVisible();
          await expect(report.locator('.report-table-original')).toContainText('3.25');
        }
        const pair = report.getByRole('button', { name: /북부.*9\.405.*1위.*3\.120.*12위/ });
        await pair.first().press('Enter');
        await expect(pair.last()).toHaveAttribute('aria-pressed', 'true');
        await expect(report.locator('.rank-lines [data-active=true]')).toHaveCount(1);
        expect(await report.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(
          1,
        );
        await page.screenshot({ path: info.outputPath('report.png'), animations: 'disabled' });
        await report.getByRole('button', { name: '표', exact: true }).click();
        await expect(report.locator('.rank-comparison table')).toContainText('3.120 (12위)');
        await report.getByRole('button', { name: '원문' }).click();
        await expect(report.getByRole('table')).toHaveCount(2);
        await expect(page.locator('.calculation-results-toggle')).toHaveAttribute(
          'aria-expanded',
          'false',
        );
      } finally {
        await c.clean();
      }
    },
  );

  test(`a result the reply writes in two tables is shown as calculated, with the whole reply, at ${width}px`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width, height: 940 });
    const c = await conversation(page, '센터별 출고 수와 서비스 점수 순위를 비교해 주세요.');
    try {
      const ranks = {
        ...c.child,
        question: '센터별 순위',
        answer: {
          ...c.child.answer,
          question: '센터별 순위',
          columns: ['센터', '평일', '평일 순위', '주말', '주말 순위'],
          rows: [
            ['북부', '9.405', '1', '3.12', '12'],
            ['남부', '7.33', '8', '6.024', '3'],
          ],
          column_types: ['varchar', 'double', 'bigint', 'double', 'bigint'],
        },
      };
      const counts = {
        ...c.child,
        id: 'shipments',
        question: '센터별 출고 수',
        answer: {
          ...c.child.answer,
          question: '센터별 출고 수',
          columns: ['센터', '출고 수'],
          rows: [
            ['북부', '17'],
            ['남부', '21'],
          ],
          column_types: ['varchar', 'bigint'],
        },
      };
      await c.progress({ question_ids: [ranks.id, counts.id] });
      await c.finish(
        [ranks, counts],
        [
          '북부와 남부의 순위가 바뀌었습니다.',
          '## 센터별 출고 수',
          '- 북부: 17건\n- 남부: 21건',
          '## 점수',
          '|센터|평일 순위|주말 순위|평일|주말|\n|---|---|---|---|---|\n|북부|1|12|9.405|3.120|\n|남부|8|3|7.330|6.024|',
          '## 순위 비교',
          '|센터|평일 (순위)|주말 (순위)|\n|---|---|---|\n|북부|9.405 (1위)|3.120 (12위)|\n|남부|7.330 (8위)|6.024 (3위)|',
        ].join('\n\n'),
      );
      // Which table stands for the result is open: no picture is drawn from either.
      const report = page.locator('.stored-report');
      await expect(report.getByRole('row')).toHaveText([
        /센터.*평일.*평일 순위.*주말.*주말 순위/,
        /북부.*9\.405.*1.*3\.12.*12/,
        /남부.*7\.33.*8.*6\.024.*3/,
        /센터.*출고 수/,
        /북부.*17/,
        /남부.*21/,
      ]);
      await expect(page.locator('.report-bars, .rank-comparison')).toHaveCount(0);
      const reply = page.locator('.agent-answer-tail');
      for (const said of ['북부: 17건', '9.405 (1위)', '3.120 (12위)'])
        await expect(reply).toContainText(said);
      const thread = page.locator('.question-thread');
      expect(await thread.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
      await page.screenshot({ path: info.outputPath('both.png'), animations: 'disabled' });
    } finally {
      await c.clean();
    }
  });
}
