import { expect, test } from '@playwright/test';
import { showcase } from './showcase';
import { expectChoiceThreadScroll } from './choice-scroll';

test('four planned queries remain unstarted until one scope submission', async ({ page }, info) => {
  const project = 'scope-selection-preview';
  const date = '2026-10-31T09:00:00Z';
  const parts = [
    '지난달 팀별 구매 요청 건수를 확인해 주세요. 요청을 접수한 팀과 실제 물품을 사용하는 팀이 다른 경우 어떤 팀에 포함할지 구분하고, 재접수와 취소 후 다시 등록된 요청을 각각 한 건으로 셀지 확인해 주세요.',
    '이번 달 승인 대기 중인 요청 금액을 알려 주세요. 최초 요청 금액과 현재 결재 문서의 금액이 다르면 현재 금액을 기준으로 비교하고, 부가세 및 배송비를 포함하는 범위도 다른 항목과 일치시켜 주세요.',
    '담당자별 완료한 구매 요청 건수를 비교해 주세요. 담당자가 중간에 변경되었거나 다른 담당자가 대신 처리한 요청의 귀속 기준을 확인하고, 완료 이후 반품 또는 정정된 요청의 집계 기준도 함께 표시해 주세요.',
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
    term_answer: {
      question_id: original.id,
      option: null,
      text: null,
      scope_selection_id: original.answer.scope_selection.id,
      selected_parts: [0, 1, 2, 3],
    },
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
  const currentChoices = page.locator('.conversation-choices');
  const history = page.locator('.agent-exchange > .answer-slot, .agent-exchange > .agent-results');
  const activity = page.locator('.question-thread');
  const activityInputs = page
    .locator('.conversation-activity-dialog[open]')
    .locator(
      'input:enabled, textarea:enabled, button[role=radio]:enabled, button[role=tab]:enabled',
    );
  const scope = currentChoices.getByRole('region', { name: '조회할 대상을 확인해 주세요' });
  const wheelCurrentForm = async (
    viewport: { width: number; height: number },
    tabName = '검토',
  ) => {
    await page.setViewportSize(viewport);
    const tab = scope.getByRole('tab', { name: tabName, exact: true });
    await tab.click();
    const reveal = await scope.getByRole('tabpanel').evaluate((panel) => {
      const footer = panel.parentElement!.querySelector('.scope-selection-footer')!;
      return Math.max(
        0,
        panel.getBoundingClientRect().top - footer.getBoundingClientRect().top + 30,
      );
    });
    if (reveal > 0) {
      const before = await page.locator('.question-thread').evaluate((node) => node.scrollTop);
      const box = (await tab.boundingBox())!;
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
      await page.mouse.wheel(0, reveal);
      await expect
        .poll(() => page.locator('.question-thread').evaluate((node) => node.scrollTop))
        .toBeGreaterThan(before);
    }
    expect(posted).toHaveLength(0);
    expect(runtimeCalls).toHaveLength(0);
    await expectChoiceThreadScroll(page, scope, viewport, tabName);
  };
  await expect(scope).toBeVisible();
  await expect(page.locator('details.conversation-activity')).toHaveCount(0);
  const processRecords = activity.locator('.conversation-activity-entry[data-kind=process]');
  await expect(processRecords).toHaveCount(1);
  const processButton = processRecords.first().locator(':scope > button');
  await expect(processButton).toContainText('진행 기록');
  await processButton.scrollIntoViewIfNeeded();
  const beforePopup = await activity.evaluate((node) => node.scrollTop);
  await processButton.click();
  const processDialog = page.getByRole('dialog', { name: '진행 기록', exact: true });
  await expect(processDialog.locator('.progress-step-list')).toBeVisible();
  await expect(activityInputs).toHaveCount(0);
  expect(await activity.evaluate((node) => node.scrollTop)).toBe(beforePopup);
  await page.keyboard.press('Escape');
  await expect(processDialog).not.toBeVisible();
  await expect(processButton).toBeFocused();
  await processButton.press('Enter');
  await expect(processDialog).toBeVisible();
  await processDialog.getByRole('button', { name: '닫기', exact: true }).click();
  await expect(processDialog).not.toBeVisible();
  await expect(activity.locator('[data-kind=selection]')).toHaveCount(0);
  expect(posted).toHaveLength(0);
  await expect(history.locator('.choice-history-note')).toHaveCount(0);
  await expect(
    history.locator('input:enabled, textarea:enabled, button[role=radio]:enabled'),
  ).toHaveCount(0);
  await expect(currentChoices.getByRole('radiogroup')).toHaveCount(1);
  await expect(scope.getByText('4 / 4개 선택', { exact: true })).toBeVisible();
  await expect(page.getByText('이전의 긴 안내문은 표시하지 않습니다.')).toHaveCount(0);
  await expect(scope.getByRole('button', { name: '선택한 대상 조회', exact: true })).toHaveCount(0);
  await expect(
    scope.getByText(
      '요청하신 내용을 확인할 조회 대상이 4개 있습니다. 포함할 대상을 확인한 뒤 조회를 시작해 주세요.',
      { exact: true },
    ),
  ).toBeVisible();
  await expect(scope.getByRole('tab', { name: /^질문 \d+$/ })).toHaveCount(0);
  await expect(page.locator('[data-result-id]')).toHaveCount(0);
  await expect(page.locator('.question-progress')).toHaveCount(0);
  expect(posted).toHaveLength(0);
  expect(runtimeCalls).toHaveLength(0);
  await scope.getByRole('tab', { name: '대상 2', exact: true }).click();
  await scope.getByRole('radio', { name: /제외/ }).click();
  expect(posted).toHaveLength(0);
  await scope.screenshot({ path: info.outputPath('scope-question-desktop.png') });
  await scope.getByRole('tab', { name: '대상 2', exact: true }).focus();
  await page.keyboard.press('End');
  await expect(scope.getByRole('tab', { name: '검토', exact: true })).toBeFocused();
  await expect(scope.getByRole('tabpanel')).toContainText(parts[3].question);
  const reviewRows = scope.getByRole('tabpanel').getByRole('listitem');
  await expect(reviewRows).toHaveCount(parts.length);
  for (const [index, part] of parts.entries()) {
    const status = index === 1 ? '제외됨' : '포함됨';
    await expect(
      reviewRows.nth(index).getByRole('button', {
        name: `${index + 1}. ${part.question} (${status})`,
        exact: true,
      }),
    ).toBeVisible();
  }
  await scope.screenshot({ path: info.outputPath('scope-review-desktop.png') });
  expect(posted).toHaveLength(0);

  await wheelCurrentForm({ width: 390, height: 640 }, '대상 1');
  expect(posted).toHaveLength(0);
  expect(runtimeCalls).toHaveLength(0);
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
  for (const viewport of [
    { width: 1440, height: 1000 },
    { width: 900, height: 650 },
    { width: 390, height: 640 },
  ]) {
    await wheelCurrentForm(viewport);
    expect(posted).toHaveLength(0);
    expect(runtimeCalls).toHaveLength(0);
    await page.screenshot({ path: info.outputPath(`scope-selection-wheel-${viewport.width}.png`) });
  }
  await scope.getByRole('button', { name: '선택한 대상 조회', exact: true }).click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0].reply).toEqual({
    scope_selection_id: 'a'.repeat(64),
    selected_parts: [0, 1, 2, 3],
  });
  expect(posted[0].reply_to).toBe(original.id);
  await expect.poll(() => runtimeCalls.length).toBe(1);
  await expect(page.locator('[data-result-id]')).toHaveCount(0);
  await expect(page.locator('.agent-results .question-progress')).toHaveCount(0);
  await expect(page.locator('.request-work .thinking-indicator')).toHaveCount(1);
  await expect(currentChoices).toHaveCount(1);
  await expect(currentChoices).toBeHidden();
  await expect(page.getByText('어떤 구매 유형을 확인할까요?', { exact: true })).not.toBeVisible();
  expect(posted).toHaveLength(1);
  await expect(currentChoices.getByRole('radiogroup', { includeHidden: true })).toHaveCount(1);
  await expect(
    history.locator('input:enabled, textarea:enabled, button[role=radio]:enabled'),
  ).toHaveCount(0);
  const submittedScope = activity.locator('[data-kind=selection][data-record-id="scope-question"]');
  await expect(submittedScope).toHaveCount(1);
  await expect(submittedScope.locator('dialog')).not.toBeVisible();
  await submittedScope.locator(':scope > button').click();
  await expect(submittedScope.locator('.scope-selection-complete')).toBeVisible();
  await expect(activity.locator('[data-kind=process]')).toHaveCount(2);
  await expect(activityInputs).toHaveCount(0);
  await expect(currentChoices).toBeHidden();
  await expect(currentChoices.getByRole('radio')).toHaveCount(0);
  await page.getByRole('dialog').getByRole('button', { name: '닫기', exact: true }).click();
  await expect(submittedScope.locator('dialog')).not.toBeVisible();

  // A durable split child proves the original selection was accepted even if its
  // old needs_clarification projection is returned on the next page load.
  const acceptedSplit = {
    ...original,
    id: 'accepted-scope-split',
    agent_turn_id: completed.id,
    status: 'split',
    parts: children.map((child) => child.id),
    term_answer: {
      question_id: original.id,
      option: null,
      text: null,
      scope_selection_id: original.answer.scope_selection.id,
      selected_parts: [0, 1, 2, 3],
    },
    answer: {
      ...original.answer,
      status: 'split',
      message: '',
      clarification: null,
      scope_selection: null,
    },
  };
  questions = [
    original,
    completed,
    acceptedSplit,
    ...children.map((child) => ({ ...child, parent_id: acceptedSplit.id })),
  ];
  turns = [turn, { ...nextTurn, question_ids: [acceptedSplit.id, ...nextTurn.question_ids] }];
  await page.reload();
  await expect(currentChoices).toHaveCount(1);
  await expect(
    currentChoices.getByRole('region', {
      name: '조회할 대상을 확인해 주세요',
      includeHidden: true,
    }),
  ).toHaveCount(0);
  await expect(
    currentChoices.getByRole('radiogroup', {
      name: '어떤 구매 유형을 확인할까요?',
      includeHidden: true,
    }),
  ).toHaveCount(1);
  await expect(currentChoices).toBeHidden();
  await expect(currentChoices.getByRole('radio')).toHaveCount(0);
  await expect(page.locator('.conversation-activity-dialog[open]')).toHaveCount(0);
  await expect(submittedScope).toHaveCount(1);
  await expect(submittedScope.locator('dialog')).not.toBeVisible();
  await submittedScope.locator(':scope > button').click();
  await expect(submittedScope.locator('.scope-selection-complete')).toBeVisible();
  await expect(activity.locator('[data-kind=process]')).toHaveCount(2);
  await expect(activityInputs).toHaveCount(0);
  await expect(currentChoices).toBeHidden();
  await expect(currentChoices.getByRole('radio')).toHaveCount(0);
  await page.getByRole('dialog').getByRole('button', { name: '닫기', exact: true }).click();
  await expect(submittedScope.locator('dialog')).not.toBeVisible();
  await expect(
    history.locator('input:enabled, textarea:enabled, button[role=radio]:enabled'),
  ).toHaveCount(0);
  await expect(page.locator('[data-result-id]')).toHaveCount(0);
  await expect(page.locator('.agent-results .question-progress')).toHaveCount(0);
  await expect(page.locator('.request-work .thinking-indicator')).toHaveCount(1);
  expect(posted).toHaveLength(1);
  expect(runtimeCalls).toHaveLength(1);
  await page.screenshot({ path: info.outputPath('scope-current-after-reload.png') });
  expect(errors).toEqual([]);
});
