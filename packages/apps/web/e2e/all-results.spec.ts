import { agentWorking } from './conversation-navigation';
import { expect, test } from '@playwright/test';
import type { AgentTurn } from '../src/lib/agentChat';
import type { Answer, Question } from '../src/lib/questions';
import { routeRuntime } from './runtime';
import { showcase } from './showcase';

type TransitionFrame = {
  pending: boolean;
  resultRows: number;
  selectionCount: number;
  selectedQuestions: number;
  afterSelection: boolean;
};

type ResultChannel = {
  resultTrace: {
    active: boolean;
    released: boolean;
    seenSelection: boolean;
    frames: TransitionFrame[];
  };
  resultConnections: number;
  resultEvent: (event: unknown) => void;
};

test('one request reveals all results together after its choices, children and final turn finish', async ({
  page,
}, info) => {
  const project = 'all-results-preview';
  const date = (offset: number) => new Date(Date.now() + offset).toISOString();
  const blank: Answer = {
    question: '',
    status: 'chat',
    engine: 'queryspec',
    spec: null,
    sql: '',
    columns: [],
    column_types: [],
    rows: [],
    notes: [],
    message: '',
    clarification: null,
    knowledge_version: 12,
    elapsed_ms: {},
    scanned_bytes: 0,
  };
  const question = (id: string, fields: Partial<Question>): Question => ({
    id,
    conversation_id: 'c1',
    question: id,
    asked_at: date(-10_000),
    finished_at: date(-5_000),
    status: 'answered',
    answer: null,
    error: '',
    term_answer: null,
    knowledge_added: null,
    response_language: 'ko',
    parts: [],
    ...fields,
  });
  const row = (value: string): Answer => ({
    ...blank,
    status: 'answered',
    sql: 'SELECT id, state FROM shop.orders',
    columns: ['기록', '상태'],
    column_types: ['varchar', 'varchar'],
    rows: [[value, 'FOUND']],
  });
  const previous = question('previous-result', {
    asked_at: date(-60_000),
    question: '이전 주문 기록',
    answer: row('PREVIOUS-ORDER'),
  });
  const root = question('original-request', {
    question: '원장과 각 서비스의 기록을 함께 확인해 주세요.',
    status: 'chat',
    parts: ['ledger-result', 'service-scope'],
    answer: { ...blank, message: '조회할 서비스 범위를 먼저 확인합니다.' },
  });
  const ledger = question('ledger-result', {
    question: '공통 원장의 기록',
    agent_turn_id: root.id,
    answer: row('CURRENT-LEDGER'),
  });
  const scope = question('service-scope', {
    question: '조회할 서비스 리전을 선택해 주세요.',
    agent_turn_id: root.id,
    status: 'needs_clarification',
    answer: {
      ...blank,
      status: 'needs_clarification',
      clarification: {
        kind: 'choice',
        term: '서비스 리전',
        question: '조회할 서비스 리전을 선택해 주세요.',
        options: [],
      },
      scope_selection: {
        id: 'b'.repeat(64),
        max_selected: 2,
        parts: [
          { index: 0, question: '유럽 서비스의 기록을 조회해 주세요.' },
          { index: 1, question: '미국 서비스의 기록을 조회해 주세요.' },
        ],
      },
    },
  });
  const originalTurn: AgentTurn = {
    id: root.id,
    conversation_id: 'c1',
    status: 'completed',
    cancel_requested: false,
    created_at: root.asked_at,
    finished_at: root.finished_at,
    model_id: 'synthetic',
    calls: [],
    question_ids: [ledger.id, scope.id],
    model_calls: 1,
    input_tokens: 0,
    output_tokens: 0,
    model_usd: 0,
    withheld: '',
    revision: 1,
  };
  let continuation = question('selected-services', {
    question: root.question,
    asked_at: date(0),
    finished_at: null,
    status: 'running',
    term_answer: {
      question_id: scope.id,
      option: null,
      text: null,
      scope_selection_id: scope.answer!.scope_selection!.id,
      selected_parts: [0, 1],
    },
    parts: ['europe-result', 'america-result'],
  });
  const europe = question('europe-result', {
    question: '유럽 서비스의 기록',
    asked_at: continuation.asked_at,
    agent_turn_id: continuation.id,
    answer: row('CURRENT-EUROPE'),
  });
  let america = question('america-result', {
    question: '미국 서비스의 기록',
    asked_at: continuation.asked_at,
    finished_at: null,
    agent_turn_id: continuation.id,
    status: 'running',
    stage: 'queryspec',
    step: 'query',
  });
  let continuationTurn: AgentTurn = {
    ...originalTurn,
    id: continuation.id,
    created_at: continuation.asked_at,
    finished_at: null,
    status: 'running',
    calls: [{ id: 'service-query', name: 'ask', status: 'running', elapsed_ms: 0 }],
    question_ids: [],
    revision: 1,
  };
  let submitted = false;
  let settledChildReads = 0;
  let holdFreshLists = false;
  let releaseFreshList!: () => void;
  const freshListGate = new Promise<void>((resolve) => {
    releaseFreshList = resolve;
  });
  let markFreshListStarted!: () => void;
  const freshListStarted = new Promise<void>((resolve) => {
    markFreshListStarted = resolve;
  });
  const posted: Record<string, unknown>[] = [];
  const unexpected: string[] = [];
  const errors: string[] = [];
  const questions = () =>
    submitted
      ? [previous, root, ledger, { ...scope, status: 'clarified' }, continuation, europe, america]
      : [previous, root, ledger, scope];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route('**/config.json', (route) =>
    route.fulfill({
      json: {
        auth: 'dev',
        realtime: false,
        agentChat: true,
        answererRuntimeArn: 'test-runtime',
      },
    }),
  );
  await page.route('**/api/**', (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === `/api/projects/${project}`)
      return route.fulfill({
        json: {
          id: project,
          name: '전체 결과 확인',
          description: '',
          role: 'viewer',
          created_at: root.asked_at,
          updated_at: root.asked_at,
          knowledge_languages: ['ko'],
        },
      });
    if (path.endsWith('/documents')) return route.fulfill({ json: { documents: [] } });
    if (path.endsWith('/document-collections')) return route.fulfill({ json: { collections: [] } });
    if (path.endsWith('/web-sources')) return route.fulfill({ json: { sources: [] } });
    if (path.endsWith('/analyses')) return route.fulfill({ json: { analyses: [] } });
    if (path.endsWith('/knowledge/review/settings'))
      return route.fulfill({ json: { enabled: false } });
    if (path.endsWith('/chat/availability'))
      return route.fulfill({ json: { busy: submitted && continuationTurn.status === 'running' } });
    if (!['GET', 'HEAD', 'OPTIONS'].includes(route.request().method()))
      unexpected.push(`${route.request().method()} ${path}`);
    return route.fulfill({ status: 404, json: { detail: 'Not needed by this fixture' } });
  });
  await showcase(page, project);
  await page.route(`**/api/projects/${project}/chat/question-options`, (route) =>
    route.fulfill({
      json: {
        agent_chat: true,
        models: [{ id: 'synthetic', label: 'Test model' }],
        default_model: 'synthetic',
        stop: true,
      },
    }),
  );
  await page.route(`**/api/projects/${project}/chat/conversations/c1/questions`, async (route) => {
    if (!submitted || !holdFreshLists)
      return route.fulfill({
        json: { questions: [previous, root, ledger, scope] },
        headers: submitted ? { 'x-knoria-test-snapshot': 'before-continuation' } : {},
      });
    markFreshListStarted();
    await freshListGate;
    return route.fulfill({ json: { questions: questions() } });
  });
  await page.route(`**/api/projects/${project}/chat/conversations/c1/turns`, (route) =>
    route.fulfill({
      json: { turns: [originalTurn, ...(submitted ? [continuationTurn] : [])] },
    }),
  );
  await page.route(`**/api/projects/${project}/chat/turns`, (route) => {
    posted.push(route.request().postDataJSON());
    submitted = true;
    return route.fulfill({
      status: 202,
      json: { turn: continuationTurn, question: continuation },
    });
  });
  await page.route(`**/api/projects/${project}/chat/questions/*`, (route) => {
    const id = new URL(route.request().url()).pathname.split('/').at(-1);
    if (id === america.id && america.status === 'answered') settledChildReads++;
    return route.fulfill({ json: questions().find((item) => item.id === id) });
  });
  // The browser consumes real SSE chunks; no runtime or model request leaves this test.
  const runtime = await routeRuntime(page, (route) => {
    unexpected.push('Network runtime invocation');
    return route.abort();
  });
  await page.addInitScript(() => {
    const original = window.fetch.bind(window);
    const channel = window as unknown as ResultChannel;
    channel.resultConnections = 0;
    window.fetch = (input, init) => {
      const url = input instanceof Request ? input.url : String(input);
      // Waking the runtime is no connection: routeRuntime answers and counts it.
      if (!url.includes('/answerer/') || JSON.parse(String(init?.body)).action === 'wake')
        return original(input, init);
      channel.resultConnections++;
      const stream = new ReadableStream({
        start(controller) {
          channel.resultEvent = (event) => {
            controller.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(event)}\n\n`));
            if ((event as { type?: string }).type === 'done') controller.close();
          };
        },
      });
      return Promise.resolve(
        new Response(stream, { headers: { 'content-type': 'text/event-stream' } }),
      );
    };
  });
  const emit = (event: unknown) =>
    page.evaluate((value) => (window as unknown as ResultChannel).resultEvent(value), event);
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto(`/projects/${project}?conversation=c1`);
  const progress = page.getByRole('complementary', { name: '이 요청의 진행 상황' });
  const choices = page
    .locator('.conversation-choices')
    .getByRole('region', { name: '조회할 대상을 확인해 주세요' });
  const currentRows = page.getByRole('cell', { name: /^CURRENT-/ });
  const requestWork = agentWorking(page);
  const selection = page.locator('.request-selection-summary');
  const assertSelection = async () => {
    await expect(selection).toHaveCount(1);
    await expect(selection).toBeVisible();
    for (const part of scope.answer!.scope_selection!.parts)
      await expect(selection.getByText(part.question, { exact: true })).toBeVisible();
  };
  const assertHeld = async () => {
    await expect(currentRows).toHaveCount(0);
    await expect(page.locator(`[data-result-id="${ledger.id}"]`)).toHaveCount(0);
    await expect(progress.getByRole('button', { name: '결과 보기', exact: true })).toHaveCount(0);
    await expect(page.getByRole('cell', { name: /^PREVIOUS-ORDER(?: 결과 선택)?$/ })).toBeVisible();
  };

  await expect(choices).toBeVisible();
  await assertHeld();
  await expect(progress.getByRole('button', { name: '선택하기', exact: true })).toBeVisible();
  expect(posted).toHaveLength(0);
  await choices.getByRole('tab', { name: '검토', exact: true }).click();
  // Observe every painted frame, including the accepted-turn/list-refresh boundary.
  // A final-state assertion alone misses a result flashing and disappearing again.
  await page.evaluate(
    (selectedQuestions) => {
      const channel = window as unknown as ResultChannel;
      const trace: ResultChannel['resultTrace'] = (channel.resultTrace = {
        active: true,
        released: false,
        seenSelection: false,
        frames: [],
      });
      const record = () => {
        const summaries = [...document.querySelectorAll('.request-selection-summary')];
        const summaryText = summaries.map((summary) => summary.textContent ?? '').join(' ');
        if (summaries.length) trace.seenSelection = true;
        trace.frames.push({
          pending: !trace.released,
          resultRows: [...document.querySelectorAll('td')].filter((cell) =>
            /^CURRENT-/.test(cell.textContent?.trim() ?? ''),
          ).length,
          selectionCount: summaries.length,
          selectedQuestions: selectedQuestions.filter((question) => summaryText.includes(question))
            .length,
          afterSelection: trace.seenSelection,
        });
        if (trace.active) requestAnimationFrame(record);
      };
      record();
    },
    scope.answer!.scope_selection!.parts.map((part) => part.question),
  );
  const staleListRead = page.waitForResponse(
    (response) => response.headers()['x-knoria-test-snapshot'] === 'before-continuation',
  );
  await choices.getByRole('button', { name: '선택한 대상 조회', exact: true }).click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0]).toMatchObject({
    reply_to: scope.id,
    reply: { scope_selection_id: scope.answer!.scope_selection!.id, selected_parts: [0, 1] },
  });
  await expect
    .poll(() => page.evaluate(() => (window as unknown as ResultChannel).resultConnections))
    .toBe(1);
  // The POST accepted the continuation, but a completed list GET still has the
  // pre-submit snapshot. Its omission must not detach the active request family.
  await (await staleListRead).finished();
  await page.evaluate(
    () =>
      new Promise<void>((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
      ),
  );
  await assertSelection();
  await assertHeld();

  // The next stream update requests a fresh list. Keep that GET in flight until
  // the stale-list state has been checked, then expose the new children together.
  holdFreshLists = true;
  continuationTurn = {
    ...continuationTurn,
    question_ids: [europe.id, america.id],
    revision: 2,
  };
  await emit({ type: 'agent_turn', turn: continuationTurn });
  await freshListStarted;
  await assertSelection();
  await assertHeld();
  releaseFreshList();
  await expect(progress).toContainText('처리 중 1개');
  await expect(progress.getByRole('button', { name: '선택하기', exact: true })).toHaveCount(0);
  await expect(page.locator('.conversation-choices:visible')).toHaveCount(0);
  await expect(page.locator('.agent-results .question-progress')).toHaveCount(0);
  await expect(requestWork).toHaveCount(1);
  await assertSelection();
  await assertHeld();
  await page.screenshot({ path: info.outputPath('all-results-running.png') });

  // Child polling can finish before orchestration. Keep all three results held.
  america = {
    ...america,
    status: 'answered',
    finished_at: date(0),
    answer: row('CURRENT-AMERICA'),
  };
  await expect.poll(() => settledChildReads).toBeGreaterThan(0);
  await expect(progress).toContainText('처리 종료 3개');
  await expect(progress).not.toContainText('처리 중');
  await expect(requestWork).toHaveCount(1);
  await assertSelection();
  await assertHeld();
  await expect(progress.getByRole('button', { name: '선택하기', exact: true })).toHaveCount(0);

  continuation = {
    ...continuation,
    status: 'chat',
    finished_at: date(0),
    answer: { ...blank, message: '원장과 두 서비스의 조회를 마쳤습니다.' },
  };
  continuationTurn = {
    ...continuationTurn,
    status: 'completed',
    finished_at: continuation.finished_at,
    calls: [{ id: 'service-query', name: 'ask', status: 'completed', elapsed_ms: 1000 }],
    revision: 3,
  };
  await page.evaluate(() => {
    (window as unknown as ResultChannel).resultTrace.released = true;
  });
  await emit({ type: 'agent_turn', turn: continuationTurn });
  await emit({
    type: 'answer',
    question_id: continuation.id,
    question: continuation,
    answer: continuation.answer,
  });
  await emit({ type: 'done', question_id: continuation.id });
  await expect(currentRows).toHaveCount(3);
  await expect(requestWork).toHaveCount(0);
  await assertSelection();
  for (const value of ['CURRENT-LEDGER', 'CURRENT-EUROPE', 'CURRENT-AMERICA'])
    await expect(
      page.getByRole('cell', { name: new RegExp(`^${value}(?: 결과 선택)?$`) }),
    ).toBeVisible();
  await expect(progress.getByRole('button', { name: '결과 보기', exact: true })).toBeVisible();
  await expect(progress.getByRole('button', { name: '선택하기', exact: true })).toHaveCount(0);
  await expect(page.getByRole('cell', { name: /^PREVIOUS-ORDER(?: 결과 선택)?$/ })).toBeVisible();
  await page.screenshot({ path: info.outputPath('all-results-completed.png') });
  const frames = await page.evaluate(() => {
    const trace = (window as unknown as ResultChannel).resultTrace;
    trace.active = false;
    return trace.frames;
  });
  await info.attach('all-results-transition-frames', {
    body: JSON.stringify(frames, null, 2),
    contentType: 'application/json',
  });
  expect(frames.some((frame) => frame.afterSelection)).toBe(true);
  expect(frames.filter((frame) => frame.pending && frame.resultRows > 0)).toEqual([]);
  expect(
    frames.filter(
      (frame) =>
        frame.afterSelection && (frame.selectionCount !== 1 || frame.selectedQuestions !== 2),
    ),
  ).toEqual([]);
  expect(posted).toHaveLength(1);
  expect(unexpected).toEqual([]);
  expect(runtime.wakes()).toBe(1);
  expect(errors).toEqual([]);
});
