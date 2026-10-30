import { expect, test, type Page } from '@playwright/test';
import { agentChatOn, showcase } from './showcase';
import type { PublishedAnswerSection } from '../src/lib/agentChat';

type Channel = {
  agentEvent: (event: unknown) => void;
  agentDisconnect: () => void;
  agentConnections: number;
};

async function conversation(page: Page) {
  const created = await page.request.post('/api/projects', {
    data: { name: 'Agent conversation' },
  });
  const { id } = await created.json();
  await showcase(page, id);
  await agentChatOn(page, id);
  const root = {
    id: 'turn-original',
    conversation_id: 'agent-conversation',
    question: '어제 표준 AU / 사업 AU 알려줘',
    status: 'running',
    response_language: 'ko',
    asked_at: new Date().toISOString(),
    finished_at: null,
    answer: null,
    error: '',
    term_answer: null,
    knowledge_added: null,
    parts: ['query-business'],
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
    published_sections: [] as PublishedAnswerSection[],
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
    route.fulfill({ json: route.request().url().endsWith(child.id) ? child : questions[0] }),
  );
  // A real browser ReadableStream: keep the connection open between events so the test
  // can observe text/progress before completion, and interrupt/reconnect the same turn.
  await page.addInitScript(() => {
    const original = window.fetch.bind(window);
    const channel = window as unknown as Channel;
    channel.agentConnections = 0;
    window.fetch = (input, init) => {
      const url = input instanceof Request ? input.url : String(input);
      if (!url.includes('/answerer/')) return original(input, init);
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
  const emit = async (event: unknown) =>
    page.evaluate((event) => (window as unknown as Channel).agentEvent(event), event);
  const progress = async (patch: Partial<typeof turn>, withResult = false) => {
    Object.assign(turn, patch, { revision: turn.revision + 1 });
    currentTurn = { ...turn };
    if (withResult) questions = [root, child];
    await emit({ type: 'agent_turn', turn });
  };
  const finish = async (
    results: unknown[] = [child],
    message = '확인한 **사업 AU는 12명**입니다.',
  ) => {
    const final = {
      ...root,
      status: 'chat',
      answer: {
        ...answer,
        status: 'chat',
        message,
        rows: [],
        columns: [],
        sql: '',
      },
    };
    questions = [final, ...results];
    await progress({ status: 'completed', draft: '' });
    await emit({ type: 'answer', question_id: root.id, question: final, answer: final.answer });
    await emit({ type: 'done', question_id: root.id });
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
    const names = thread.locator('.thinking-indicator');
    // Before the stream tells a step: the one row of chips, from the work observed.
    await expect(names).toHaveAttribute('aria-label', '생각 중');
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
    await expect(names).toHaveAttribute('aria-label', '생각 중');
    await expect(thread.locator('.qa-question')).toHaveText([c.root.question]);
    await expect(thread.locator('.agent-results')).toHaveCount(0);
    await page.screenshot({
      path: info.outputPath('progress-desktop.png'),
      animations: 'disabled',
    });

    await c.progress({ draft: '확인한 **사업 AU는' });
    await expect(thread.locator('.agent-response')).toContainText('사업 AU는');
    await expect(thread.locator('.agent-response')).toHaveAttribute('aria-busy', 'true');
    await c.progress({ draft: '확인한 **사업 AU는 12명**입니다.' });
    await expect(thread.locator('.agent-response strong')).toHaveText('사업 AU는 12명');
    await expect(thread.locator('.agent-results')).toHaveCount(0);
    await c.finish();
    await expect(thread.locator('.agent-response')).toHaveCount(0);
    await expect(thread.locator('.answer-chat-text strong')).toHaveText('사업 AU는 12명');
    await expect(thread.locator('.agent-results .answer-figure strong')).toHaveText('12');
    const response = await thread.locator('.answer-chat-text').boundingBox();
    const results = await thread.locator('.agent-results').boundingBox();
    expect(results!.y).toBeGreaterThan(response!.y + response!.height);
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
    await thread.locator('.answer-open-desk').click();
    await expect(page.locator('.answer-desk')).toBeVisible();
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
    await expect(page.locator('.agent-response')).toHaveText('알파 서비스 기준으로 확인했습니다.');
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
    await page.locator('.deck-fold').click();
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
    await page.locator('.clarify .clarify-actions').first().scrollIntoViewIfNeeded();
    await expect(page.locator('.clarify .clarify-actions button').first()).toBeInViewport();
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
    const card = thread.locator('.agent-results .clarify');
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
        json: { turn: { ...c.turn, id: 'turn-picked', revision: 1 }, question: root },
      });
    });
    await card.getByRole('radio', { name: /평균 충전 사이클/ }).click();
    await card.getByRole('checkbox', { name: /평균 사용 기간/ }).check();
    await card.getByRole('button', { name: '답하기' }).click();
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
    const indicator = page.locator('.thinking-indicator');
    // The turn's own indicator: until the question has its turn, the question's stands in
    // for it (QuestionProgress), and the steps below are the turn's. On CI's slower
    // runner the turn came after the mark was taken, and the hand-over read as the mark
    // changing (2026-10-28).
    await expect(page.locator('.agent-turn[data-active] .thinking-indicator')).toBeVisible();
    await expect(indicator).toHaveAttribute('aria-label', '생각 중');
    const mark = await indicator.locator('img').elementHandle();
    const before = await indicator.boundingBox();
    const light = indicator.locator('.thinking-flow line').first();
    await expect(light).toHaveCSS('animation-name', 'thinking-flow');
    const phase = await light.evaluate((el) => getComputedStyle(el).strokeDashoffset);
    await page.waitForTimeout(180);
    expect(await light.evaluate((el) => getComputedStyle(el).strokeDashoffset)).not.toBe(phase);
    expect(await indicator.boundingBox()).toEqual(before);
    const progress = Array.from({ length: 9 }, (_, i) => ({
      sequence: i + 1,
      phase: i === 0 ? 'understand' : i % 2 ? 'knowledge' : 'documents',
      call_id: `read-${i}`,
      stage: '',
      step: '',
    }));
    for (const count of [3, 6, 9]) {
      await c.progress({ progress: progress.slice(0, count) });
      await expect(indicator).toHaveAttribute('aria-label', '생각 중');
      expect(await indicator.boundingBox()).toEqual(before);
      expect(await mark!.evaluate((node) => node.isConnected)).toBe(true);
    }
    await expect(indicator).toContainText('문서 확인');
    await page.screenshot({ path: '/tmp/knoria-chat-live-activity.png' });
    await expect(page.locator('.progress-chips')).toHaveCount(0);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await expect(indicator.locator('.thinking-light')).toBeHidden();
    await expect(light).toHaveCSS('animation-name', 'none');
    await c.finish();
    await expect(indicator).toHaveCount(0);
    const history = page.locator('.agent-turn-history');
    await expect(history).not.toHaveAttribute('open');
    await history.locator('summary').click();
    await expect(history.locator('.progress-step-list li')).toHaveCount(9);
    const cards = await page.locator('.agent-results').boundingBox();
    expect((await history.boundingBox())!.y).toBeGreaterThan(cards!.y + cards!.height);
  } finally {
    await c.clean();
  }
});

test('settled results are cached while thinking and appear below the final reply, before its process history', async ({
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
    await expect(page.locator('.agent-results')).toHaveCount(0);
    await say(3, 'reviewing_results');
    await say(4, 'composing');
    await c.progress({ draft: '확인한 **사업 AU는 12명**입니다.' });
    await expect(page.locator('.agent-response')).toContainText('사업 AU는 12명');
    await expect(page.locator('.thinking-indicator')).toHaveAttribute('aria-label', '생각 중');
    await expect(page.locator('.agent-results')).toHaveCount(0);
    await page.screenshot({ path: '/tmp/knoria-thinking-logo.png', animations: 'disabled' });
    await c.finish([standard, c.child]);
    await expect(page.locator('.thinking-indicator')).toHaveCount(0);
    await expect(page.locator('.agent-results .answer-figure strong')).toHaveText(['12', '30']);
    const prose = await page.locator('.agent-prose').boundingBox();
    const results = await page.locator('.agent-results').boundingBox();
    const log = page.locator('.agent-turn-history');
    expect(results!.y).toBeGreaterThan(prose!.y + prose!.height);
    expect((await log.boundingBox())!.y).toBeGreaterThan(results!.y + results!.height);
    await log.locator('summary').click();
    await expect(log.locator('li')).toHaveCount(4);
    await page.screenshot({ path: '/tmp/knoria-thinking-finished.png', animations: 'disabled' });
  } finally {
    await c.clean();
  }
});

test('leaving a running turn for the project list and coming back shows its step and early result again', async ({
  page,
}) => {
  // REVIEW d035bb96e #8: the stream lives on while the screen is gone; the screen that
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
    const line = thread.locator('.thinking-indicator');
    const results = thread.locator('.agent-results');
    await expect(line).toHaveAttribute('aria-label', '생각 중');
    await expect(results).toHaveCount(0);

    // Away to the project list and back, inside the app: no reload, no second stream.
    await page.evaluate(() => ((window as unknown as { kept: boolean }).kept = true));
    await page.locator('.header-project').click();
    await expect(page).toHaveURL(/\/$/);
    await expect(thread).toHaveCount(0);
    await page.goBack();
    await expect(page).toHaveURL(/conversation=agent-conversation/);
    expect(await page.evaluate(() => (window as unknown as { kept?: boolean }).kept)).toBe(true);
    await expect(line).toHaveAttribute('aria-label', '생각 중');
    await expect(results).toHaveCount(0);
    expect(await page.evaluate(() => (window as unknown as Channel).agentConnections)).toBe(1);

    // What the stream says next reaches the screen that came back.
    await c.emit(step(2, '확인한 내용을 살펴보고 있습니다', 'reviewing_results'));
    await expect(line).toHaveAttribute('aria-label', '생각 중');
    await c.finish();
    await expect(thread.locator('.answer-chat-text strong')).toHaveText('사업 AU는 12명');
    await expect(results.locator('.answer-slot')).toHaveCount(1);
    expect(c.posts()).toBe(1);
  } finally {
    await c.clean();
  }
});

test("going straight to another project leaves a running turn's stream to its own project", async ({
  page,
}) => {
  // REVIEW 4b350ef47 #2: the screen stays mounted when the project changes under it. A's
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
    await expect(page.locator('.header-project')).toContainText('Other project');
    // Said by A's stream while B is shown, never by A's turns list read again.
    await c.emit({
      type: 'agent_turn',
      turn: { ...c.turn, revision: 3, draft: 'A에서 이어지는 진행' },
    });
    await expect(page.getByText('A에서 이어지는 진행')).toHaveCount(0);

    await page.goBack();
    await expect(page).toHaveURL(/conversation=agent-conversation/);
    await expect(page.locator('.header-project')).toContainText('Agent conversation');
    expect(await page.evaluate(() => (window as unknown as { kept?: boolean }).kept)).toBe(true);
    await expect(thread.locator('.agent-response')).toContainText('A에서 이어지는 진행');
    expect(await page.evaluate(() => (window as unknown as Channel).agentConnections)).toBe(1);
    await c.finish();
    await expect(thread.locator('.answer-chat-text strong')).toHaveText('사업 AU는 12명');
    expect(c.posts()).toBe(1);
  } finally {
    await page.request.delete(`/api/projects/${b}`, { data: { confirm: 'Other project' } });
    await c.clean();
  }
});

test('LLM prose remains stable as it streams, with the Knoria indicator below and results only at the end', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const c = await conversation(page);
  try {
    const prose = page.locator('.agent-prose');
    const thinking = page.locator('.thinking-indicator');
    const explanation = '어제 요청하신 두 활성 사용자 지표의 기준을 확인하고 각각 조회하겠습니다.';
    await expect(thinking.locator('img')).toHaveAttribute('src', '/brand-mark.svg');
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
    await expect(prose).toContainText('사업 AU는');
    await expect(prose).toContainText(explanation);
    expect(await first!.evaluate((node) => node.isConnected)).toBe(true);
    await c.progress({ draft: '확인한 **사업 AU는 12명**입니다.' });
    await expect(prose.locator('strong')).toHaveText('사업 AU는 12명');
    await expect(page.locator('.agent-results')).toHaveCount(0);
    await c.progress({ status: 'completed', draft: '' });
    await expect(prose).toContainText('12명');
    await expect(thinking).toHaveCount(1);
    const before = await prose.boundingBox();
    await c.finish();
    await expect(thinking).toHaveCount(0);
    await expect(page.locator('.agent-results')).toHaveCount(1);
    expect(await prose.boundingBox()).toEqual(before);
    expect(await first!.evaluate((node) => node.isConnected)).toBe(true);
    const resultBox = (await page.locator('.agent-results').boundingBox())!;
    expect(resultBox.y).toBeGreaterThan(before!.y + before!.height);
    expect((await page.locator('.agent-turn-history').boundingBox())!.y).toBeGreaterThan(
      resultBox.y + resultBox.height,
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
    await expect(thread.locator('.thinking-indicator')).toContainText('답변 작성');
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
    const status = await thread.locator('.thinking-indicator').boundingBox();
    const second = await sections.nth(1).boundingBox();
    expect(status!.y).toBeGreaterThanOrEqual(second!.y + second!.height);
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
