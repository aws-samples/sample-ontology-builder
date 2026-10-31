import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

test('four planned queries remain unstarted until one scope submission', async ({ page }, info) => {
  const project = 'scope-selection-preview';
  const date = '2026-10-31T09:00:00Z';
  const parts = [
    '지난달 팀별 구매 요청 건수를 확인해 주세요.',
    '이번 달 승인 대기 중인 요청 금액을 알려 주세요.',
    '담당자별 완료한 구매 요청 건수를 비교해 주세요.',
    '부서별로 구입한 일반 비품과 업무용 소프트웨어의 구매 금액을 각각 비교하고, 집계 기간과 제외된 취소 요청의 기준을 함께 확인해 주세요.',
  ].map((question, index) => ({ index, question }));
  const original = {
    id: 'scope-question',
    conversation_id: 'c1',
    question: '구매 요청 현황을 여러 기준으로 확인해 주세요.',
    asked_at: date,
    finished_at: date,
    status: 'needs_clarification',
    response_language: 'ko',
    error: '',
    term_answer: null,
    knowledge_added: null,
    parts: [],
    answer: {
      status: 'needs_clarification',
      question: '',
      message: '이전의 긴 안내문은 표시하지 않습니다.',
      spec: null,
      sql: '',
      columns: [],
      rows: [],
      notes: [],
      knowledge_version: 12,
      elapsed_ms: {},
      scanned_bytes: 0,
      clarification: {
        kind: 'choice',
        term: '긴 원래 질문',
        question: '이전의 긴 안내문은 표시하지 않습니다.',
        options: [],
      },
      scope_selection: { id: 'a'.repeat(64), parts, max_selected: 4 },
    },
  };
  const turn = {
    id: original.id,
    conversation_id: 'c1',
    status: 'completed',
    cancel_requested: false,
    created_at: date,
    finished_at: date,
    model_id: 'synthetic',
    calls: [],
    question_ids: [],
    model_calls: 1,
    input_tokens: 0,
    output_tokens: 0,
    model_usd: 0,
    withheld: '',
    revision: 1,
  };
  const completed = {
    ...original,
    id: 'scope-answer',
    status: 'chat',
    term_answer: { question_id: original.id, option: null, text: null },
    answer: {
      ...original.answer,
      status: 'chat',
      clarification: null,
      scope_selection: null,
      message: '선택한 질문을 접수했습니다.',
    },
  };
  const children = parts.map((part) => ({
    ...original,
    id: `scope-child-${part.index}`,
    agent_turn_id: completed.id,
    question: part.question,
    status: part.index === 0 ? 'needs_clarification' : 'running',
    finished_at: part.index === 0 ? date : null,
    stage: part.index === 0 ? '' : 'queryspec',
    step: part.index === 0 ? '' : 'query',
    answer:
      part.index === 0
        ? {
            ...original.answer,
            scope_selection: null,
            message: '',
            clarification: {
              kind: 'choice',
              term: '구매 유형',
              question: '어떤 구매 유형을 확인할까요?',
              options: [
                { label: '일반 비품', description: '일반 비품 구매', meaning: '', refers: [] },
                { label: '업무용 장비', description: '업무용 장비 구매', meaning: '', refers: [] },
              ],
            },
          }
        : null,
  }));
  const nextTurn = { ...turn, id: completed.id, question_ids: children.map((child) => child.id) };
  let questions: unknown[] = [original];
  let turns: unknown[] = [turn];
  const posted: Record<string, unknown>[] = [];
  const runtimeCalls: unknown[] = [];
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
          name: '질문 범위 미리보기',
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
    const body = route.request().postDataJSON();
    posted.push(body);
    questions = [{ ...original, status: 'clarified' }, completed, ...children];
    turns = [turn, nextTurn];
    return route.fulfill({ status: 202, json: { turn: nextTurn, question: completed } });
  });
  await page.route(`**/api/projects/${project}/chat/questions/scope-child-*`, (route) => {
    expect(posted).toHaveLength(1);
    const id = new URL(route.request().url()).pathname.split('/').at(-1);
    return route.fulfill({ json: children.find((child) => child.id === id) });
  });
  await page.route('**/answerer/**', (route) => {
    runtimeCalls.push(route.request().postDataJSON());
    return route.fulfill({
      contentType: 'text/event-stream',
      body: `data: ${JSON.stringify({ type: 'done', question_id: completed.id })}\n\n`,
    });
  });
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto(`/projects/${project}?conversation=c1`);
  const scope = page.getByRole('region', { name: '조회할 항목 선택' });
  await expect(scope).toBeVisible();
  await expect(scope.getByText('4 / 4개 선택', { exact: true })).toBeVisible();
  await expect(page.getByText('이전의 긴 안내문은 표시하지 않습니다.')).toHaveCount(0);
  await expect(scope.getByRole('button', { name: '선택한 항목 조회', exact: true })).toHaveCount(0);
  await expect(scope.getByText(/제출해야 선택한 항목의 조회가 시작/)).toBeVisible();
  await expect(page.locator('[data-result-id]')).toHaveCount(0);
  await expect(page.locator('.question-progress')).toHaveCount(0);
  expect(posted).toHaveLength(0);
  expect(runtimeCalls).toHaveLength(0);
  const height = (await scope.boundingBox())!.height;
  await scope.getByRole('tab', { name: '질문 2', exact: true }).click();
  await scope.getByRole('radio', { name: /제외/ }).click();
  expect(posted).toHaveLength(0);
  await scope.screenshot({ path: info.outputPath('scope-question-desktop.png') });
  await scope.getByRole('tab', { name: '질문 2', exact: true }).focus();
  await page.keyboard.press('End');
  await expect(scope.getByRole('tab', { name: '검토', exact: true })).toBeFocused();
  expect(Math.abs((await scope.boundingBox())!.height - height)).toBeLessThanOrEqual(1);
  await expect(scope.getByText('질문 2 · 제외됨', { exact: true })).toBeVisible();
  await scope.screenshot({ path: info.outputPath('scope-review-desktop.png') });
  expect(posted).toHaveLength(0);

  await page.setViewportSize({ width: 390, height: 844 });
  await scope.getByRole('tab', { name: '질문 1', exact: true }).click();
  await scope.getByRole('radio', { name: /^포함/ }).focus();
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('Enter');
  expect(posted).toHaveLength(0);
  await expect(scope.getByRole('radio', { name: /제외/ })).toBeChecked();
  await scope.getByRole('tab', { name: '검토', exact: true }).click();
  await scope.getByRole('button', { name: '모두 포함', exact: true }).click();
  await expect(scope.getByText('4 / 4개 선택', { exact: true })).toBeVisible();
  await expect(scope.getByRole('listitem')).toHaveCount(4);
  await expect(page.locator('[data-result-id]')).toHaveCount(0);
  await expect(page.locator('.question-progress')).toHaveCount(0);
  expect(runtimeCalls).toHaveLength(0);
  await scope.locator('.scope-selection-footer').scrollIntoViewIfNeeded();
  await expect(
    scope.getByRole('button', { name: '선택한 항목 조회', exact: true }),
  ).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  if (await page.locator('button.to-end').isVisible()) await page.locator('button.to-end').click();
  await scope.screenshot({ path: info.outputPath('scope-review-mobile.png') });
  await scope.getByRole('button', { name: '선택한 항목 조회', exact: true }).click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0].reply).toEqual({
    scope_selection_id: 'a'.repeat(64),
    selected_parts: [0, 1, 2, 3],
  });
  expect(posted[0].reply_to).toBe(original.id);
  await expect.poll(() => runtimeCalls.length).toBe(1);
  await expect(page.locator('[data-result-id]')).toHaveCount(4);
  await expect(page.locator('.agent-results .question-progress')).toHaveCount(3);
  await expect(page.getByText('어떤 구매 유형을 확인할까요?', { exact: true })).toBeVisible();
  expect(posted).toHaveLength(1);
  expect(errors).toEqual([]);
});
