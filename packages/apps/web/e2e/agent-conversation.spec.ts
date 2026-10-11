import { expect, test, type Page } from '@playwright/test';
import { showcase } from './showcase';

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
  await page.route('**/config.json', (route) =>
    route.fulfill({
      json: { auth: 'dev', agentChat: true, answererRuntimeArn: 'test-runtime' },
    }),
  );
  const root = {
    id: 'turn-original',
    conversation_id: 'agent-conversation',
    question: '어제 표준 AU / 사업 AU 알려줘',
    status: 'running',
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
  const finish = async () => {
    const final = {
      ...root,
      status: 'chat',
      answer: {
        ...answer,
        status: 'chat',
        message: '확인한 **사업 AU는 12명**입니다.',
        rows: [],
        columns: [],
        sql: '',
      },
    };
    questions = [final, child];
    await progress({ status: 'completed', draft: '' });
    await emit({ type: 'answer', question_id: root.id, question: final, answer: final.answer });
    await emit({ type: 'done', question_id: root.id });
  };
  await page.goto(`/projects/${id}`);
  const box = page.getByLabel('질문', { exact: true });
  await expect(box).toBeEnabled();
  await box.fill(root.question);
  await box.press('Enter');
  await expect
    .poll(() => page.evaluate(() => (window as unknown as Channel).agentConnections))
    .toBe(1);
  await emit({ type: 'agent_turn', turn });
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
    clean: () =>
      page.request.delete(`/api/projects/${id}`, { data: { confirm: 'Agent conversation' } }),
  };
}

test('one user message owns its progress, streamed words and data results', async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const c = await conversation(page);
  try {
    const thread = page.locator('.question-thread');
    await expect(thread.getByText('질문 읽기', { exact: true })).toBeVisible();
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
    await expect(thread.getByText('관련 지표 찾기', { exact: true })).toBeVisible();
    await expect(thread.getByText('데이터 조회', { exact: true })).toBeVisible();
    await expect(thread.locator('.qa-question')).toHaveText([c.root.question]);
    await expect(thread.locator('.agent-results .answer-figure strong')).toHaveText('12');
    await page.screenshot({
      path: info.outputPath('progress-desktop.png'),
      animations: 'disabled',
    });

    await c.progress({ draft: '확인한 **사업 AU는' });
    await expect(thread.locator('.agent-response')).toContainText('사업 AU는');
    await expect(thread.locator('.agent-response')).toHaveAttribute('aria-busy', 'true');
    await c.progress({ draft: '확인한 **사업 AU는 12명**입니다.' });
    await expect(thread.locator('.agent-response strong')).toHaveText('사업 AU는 12명');
    await c.finish();
    await expect(thread.locator('.agent-response')).toHaveCount(0);
    await expect(thread.locator('.answer-chat-text strong')).toHaveText('사업 AU는 12명');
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
