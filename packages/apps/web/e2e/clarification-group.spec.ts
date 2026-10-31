import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

test('four independent clarifications use one reviewed batch on desktop and mobile', async ({
  page,
}, info) => {
  const project = 'clarification-group-preview';
  const date = '2026-10-31T09:00:00Z';
  const subjects = [
    '부서별 구매 요청의 신규 건수와 완료 건수를 각각 확인해 주세요.',
    '담당 팀별 일반 비품 구매 금액을 비교해 주세요.',
    '지난달 승인 요청에서 집계할 담당자의 범위를 정해 주세요.',
    '부서별로 구입한 업무용 장비의 구매 금액을 비교하고, 취소된 요청과 승인 대기 요청의 포함 여부를 함께 확인해 주세요.',
  ];
  const blank = {
    status: 'chat',
    question: '',
    message: '',
    spec: null,
    sql: '',
    columns: [] as string[],
    rows: [] as string[][],
    notes: [],
    knowledge_version: 12,
    elapsed_ms: {},
    scanned_bytes: 0,
    clarification: null,
    scope_selection: null,
  };
  const base = {
    conversation_id: 'c1',
    asked_at: date,
    finished_at: date,
    response_language: 'ko',
    error: '',
    term_answer: null,
    knowledge_added: null,
    parts: [] as string[],
    remembered: [],
  };
  const original = {
    ...base,
    id: 'original',
    question: '구매 요청 현황을 여러 기준으로 확인해 주세요.',
    status: 'clarified',
    answer: {
      ...blank,
      status: 'needs_clarification',
      clarification: {
        kind: 'choice',
        term: 'scope',
        question: 'Long legacy scope text',
        options: [],
      },
      scope_selection: {
        id: 'a'.repeat(64),
        parts: subjects.map((question, index) => ({ index, question })),
        max_selected: 4,
      },
    },
  };
  const parent = {
    ...base,
    id: 'chosen',
    question: original.question,
    status: 'chat',
    answer: blank,
    term_answer: { question_id: original.id, option: null, text: null },
  };
  const children = subjects.map((question, index) => ({
    ...base,
    id: `choice-${index}`,
    agent_turn_id: parent.id,
    question,
    status: 'needs_clarification',
    answer: {
      ...blank,
      status: 'needs_clarification',
      clarification: {
        kind: 'choice',
        term: '집계 대상',
        question: index === 0 ? 'Choose saved questions' : '어떤 집계 대상을 포함할까요?',
        options: [
          {
            label: '일반 비품',
            description: '일반 비품의 구매 요청만 포함합니다.',
            meaning: '',
            refers: [],
          },
          {
            label: '업무용 장비',
            description: '업무용 장비의 구매 요청만 포함합니다.',
            meaning: '',
            refers: [],
          },
        ],
      },
      scope_selection:
        index === 0
          ? {
              id: 'b'.repeat(64),
              max_selected: 2,
              parts: [
                { index: 2, question: '신규 구매 요청 건수' },
                { index: 8, question: '완료된 구매 요청 건수' },
              ],
            }
          : null,
    },
  }));
  const makeTurn = (id: string, ids: string[]) => ({
    id,
    conversation_id: 'c1',
    status: 'completed',
    cancel_requested: false,
    created_at: date,
    finished_at: date,
    model_id: 'synthetic',
    calls: [],
    question_ids: ids,
    model_calls: 1,
    input_tokens: 0,
    output_tokens: 0,
    model_usd: 0,
    withheld: '',
    revision: 1,
  });
  let questions: unknown[] = [original, parent, ...children];
  let turns = [
    makeTurn(original.id, []),
    makeTurn(
      parent.id,
      children.map((child) => child.id),
    ),
  ];
  const posted: Record<string, unknown>[] = [];
  const runtime: Record<string, unknown>[] = [];
  const response = {
    ...base,
    id: 'batch-result',
    question: original.question,
    status: 'chat',
    answer: blank,
  };
  const responseTurn = makeTurn(response.id, []);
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
          name: '구매 요청 확인',
          description: '',
          role: 'viewer',
          created_at: date,
          updated_at: date,
          knowledge_languages: ['ko'],
        },
      });
    if (path.endsWith('/documents')) return route.fulfill({ json: { documents: [] } });
    if (path.endsWith('/document-collections')) return route.fulfill({ json: { collections: [] } });
    if (path.endsWith('/web-sources')) return route.fulfill({ json: { sources: [] } });
    if (path.endsWith('/analyses')) return route.fulfill({ json: { analyses: [] } });
    if (path.endsWith('/knowledge/review/settings'))
      return route.fulfill({ json: { enabled: false } });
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
  await page.route(`**/api/projects/${project}/chat/conversations/c1/questions`, (route) =>
    route.fulfill({ json: { questions } }),
  );
  await page.route(`**/api/projects/${project}/chat/conversations/c1/turns`, (route) =>
    route.fulfill({ json: { turns } }),
  );
  await page.route(`**/api/projects/${project}/chat/turns`, (route) => {
    posted.push(route.request().postDataJSON());
    questions = [
      original,
      parent,
      ...children.map((child) => ({ ...child, status: 'clarified' })),
      response,
    ];
    turns = [...turns, responseTurn];
    return route.fulfill({ status: 202, json: { question: response, turn: responseTurn } });
  });
  await page.route('**/answerer/**', (route) => {
    runtime.push(route.request().postDataJSON());
    return route.fulfill({
      contentType: 'text/event-stream',
      body: `data: ${JSON.stringify({ type: 'done', question_id: response.id })}\n\n`,
    });
  });
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto(`/projects/${project}?conversation=c1`);
  const group = page.getByRole('region', { name: '확인할 사항' });
  await expect(group).toBeVisible();
  await expect(group.getByRole('tab')).toHaveCount(5);
  await expect(page.locator('.agent-results .clarify')).toHaveCount(0);
  await expect(page.getByText('조회 요청 중…', { exact: true })).toHaveCount(0);
  await expect(group.getByText('1 / 4개 준비됨', { exact: true })).toBeVisible();
  await expect(group.getByRole('checkbox')).toHaveCount(2);
  await group.getByRole('checkbox', { name: '완료된 구매 요청 건수' }).uncheck();
  const height = (await group.boundingBox())!.height;
  await group.getByRole('tab', { name: subjects[1], exact: true }).click();
  await group.getByRole('radio', { name: /^일반 비품/ }).check();
  await expect(group.getByRole('radio', { name: /^일반 비품/ })).toBeChecked();
  await group.scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath('clarification-group-desktop.png') });
  await group.getByRole('tab', { name: subjects[1], exact: true }).focus();
  await page.keyboard.press('ArrowRight');
  await expect(group.getByRole('tab', { name: subjects[2], exact: true })).toBeFocused();
  await group.getByRole('radio', { name: '직접 입력', exact: true }).check();
  await group.getByRole('textbox').fill('승인 담당자만 포함합니다.');
  await page.keyboard.press('Enter');
  expect(posted).toHaveLength(0);
  expect(runtime).toHaveLength(0);
  await group.getByRole('tab', { name: subjects[3], exact: true }).click();
  await group.getByRole('radio', { name: /^업무용 장비/ }).check();
  await group.getByRole('tab', { name: '검토', exact: true }).click();
  await expect(
    group.getByRole('button', { name: '답변 제출하고 계속', exact: true }),
  ).toBeEnabled();
  expect(Math.abs((await group.boundingBox())!.height - height)).toBeLessThanOrEqual(1);
  await page.setViewportSize({ width: 390, height: 844 });
  await group.locator('.scope-selection-footer').scrollIntoViewIfNeeded();
  await expect(group.getByRole('tab', { name: '검토', exact: true })).toBeInViewport();
  await expect(
    group.getByRole('button', { name: '답변 제출하고 계속', exact: true }),
  ).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  const panel = group.getByRole('tabpanel');
  expect(await panel.evaluate((node) => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  await page.screenshot({ path: info.outputPath('clarification-group-mobile.png') });
  expect(posted).toHaveLength(0);
  const accessibility = await new AxeBuilder({ page }).include('.clarification-group').analyze();
  expect(
    accessibility.violations.filter((violation) =>
      ['serious', 'critical'].includes(violation.impact ?? ''),
    ),
  ).toEqual([]);
  await group.getByRole('button', { name: '답변 제출하고 계속', exact: true }).click();
  await expect.poll(() => posted.length).toBe(1);
  const replies = [
    { scope_selection_id: 'b'.repeat(64), selected_parts: [2] },
    { option: 0, remember: false },
    { text: '승인 담당자만 포함합니다.', remember: false },
    { option: 1, remember: false },
  ];
  expect(posted[0].reply_batch).toEqual(
    children.map((child, index) => ({
      question_id: child.id,
      knowledge_version: child.answer.knowledge_version,
      clarification: child.answer.clarification,
      scope_selection: child.answer.scope_selection,
      reply: replies[index],
    })),
  );
  expect(posted[0].reply_to).toBe(children[0].id);
  expect(posted[0].reply).toEqual(replies[0]);
  await expect.poll(() => runtime.length).toBe(1);
  await expect(group.getByText('선택한 답변을 반영했습니다.', { exact: true })).toBeVisible();
  expect(errors).toEqual([]);
});
