import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';
import type { ClarificationBatchItem } from '../src/lib/questions';
import { showcase } from './showcase';
import { expectChoiceThreadScroll } from './choice-scroll';

test('four independent clarifications use one reviewed batch on desktop and mobile', async ({
  page,
}, info) => {
  const project = 'clarification-group-preview';
  const date = '2026-10-31T09:00:00Z';
  const subjects = [
    '부서별 구매 요청의 신규 건수와 완료 건수를 각각 확인해 주세요. 구매 요청을 접수한 담당 부서와 처리한 담당 부서를 구분하고, 승인 전에 취소된 요청 및 완료 후 반품된 요청을 집계에 포함할지도 함께 정해 주세요.',
    '담당 팀별 일반 비품 구매 금액을 비교해 주세요. 구매 요청에 기록된 금액과 최종 승인된 금액을 구분하고, 부가세 및 배송비가 포함된 기준인지 확인한 뒤 같은 통화와 집계 단위로 비교해 주세요.',
    '지난달 승인 요청에서 집계할 담당자의 범위를 정해 주세요. 최초 요청자와 최종 승인자가 서로 다른 경우 어떤 담당자를 기준으로 삼을지 정하고, 대결 승인과 담당자 변경 이력이 있는 요청의 처리 기준도 확인해 주세요.',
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
    term_answer: {
      question_id: original.id,
      option: null,
      text: null,
      scope_selection_id: original.answer.scope_selection.id,
      selected_parts: original.answer.scope_selection.parts.map((part) => part.index),
    },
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
  let acknowledgeReply!: () => void;
  const replyAcknowledged = new Promise<void>((resolve) => {
    acknowledgeReply = resolve;
  });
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
  await page.route(`**/api/projects/${project}/chat/turns`, async (route) => {
    const payload = route.request().postDataJSON();
    posted.push(payload);
    await replyAcknowledged;
    const receipts = (payload.reply_batch as ClarificationBatchItem[]).map((item, index) => ({
      ...base,
      id: `accepted-selection-${index}`,
      agent_turn_id: response.id,
      question: children[index].question,
      status: 'chat',
      answer: blank,
      term_answer: {
        question_id: item.question_id,
        option: null,
        text: null,
        ...item.reply,
      },
    }));
    responseTurn.question_ids = receipts.map((receipt) => receipt.id);
    questions = [
      original,
      parent,
      ...children.map((child) => ({ ...child, status: 'clarified' })),
      response,
      ...receipts,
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
  const currentChoices = page.locator('.conversation-choices');
  const history = page.locator('.agent-exchange > .answer-slot, .agent-exchange > .agent-results');
  const activity = page.locator('details.conversation-activity');
  const activitySummary = activity.locator(':scope > summary');
  const activityInputs = activity.locator(
    'input:enabled, textarea:enabled, button[role=radio]:enabled, button[role=tab]:enabled',
  );
  const group = currentChoices.getByRole('region', { name: '확인할 사항' });
  const selections = page.locator('.request-selection-summary');
  const selectedEntry = (id: string) => selections.locator(`[data-selection-id="${id}"]`);
  const expectPriorSelectionsOnly = async () => {
    await expect(selections).toHaveCount(1);
    await expect(selectedEntry(original.id).getByRole('listitem')).toHaveText(subjects);
    for (const child of children) await expect(selectedEntry(child.id)).toHaveCount(0);
    await expect(selections.locator('[data-draft]')).toHaveCount(0);
  };
  const expectSubmittedSelections = async () => {
    await expect(selections).toHaveCount(1);
    await expect(selections.locator('.request-selection-entry')).toHaveCount(children.length + 1);
    const overview = selections.locator('.request-selection-targets');
    await expect(overview.locator('.request-selection-target')).toHaveCount(subjects.length);
    for (const [index, subject] of subjects.entries()) {
      await expect(overview.locator(`[data-target-number="${index + 1}"]`)).toContainText(subject);
      expect((await overview.innerText()).split(subject)).toHaveLength(2);
    }
    const selectionHistory = selections.locator('.request-selection-history');
    await expect(selectionHistory).toHaveJSProperty('open', false);
    await expect(selectedEntry(original.id)).not.toBeVisible();
    await selectionHistory.locator(':scope > summary').click();
    await expect(selectedEntry(original.id).getByRole('listitem')).toHaveText(subjects);
    await expect(
      selectedEntry(children[0].id).getByText('신규 구매 요청 건수', { exact: true }),
    ).toBeVisible();
    await expect(selectedEntry(children[0].id)).not.toContainText('완료된 구매 요청 건수');
    await expect(
      selectedEntry(children[1].id).getByText('일반 비품', { exact: true }),
    ).toBeVisible();
    await expect(
      selectedEntry(children[2].id).getByText('승인 담당자만 포함합니다.', { exact: true }),
    ).toBeVisible();
    await expect(
      selectedEntry(children[3].id).getByText('업무용 장비', { exact: true }),
    ).toBeVisible();
    for (const id of [original.id, ...children.map((child) => child.id)]) {
      await expect(selectedEntry(id)).toHaveCount(1);
      await expect(selectedEntry(id)).toBeVisible();
    }
    await expect(selections.locator('input, textarea, button')).toHaveCount(0);
    await selectionHistory.locator(':scope > summary').click();
    await expect(selectionHistory).toHaveJSProperty('open', false);
  };
  const wheelCurrentForm = async (
    viewport: { width: number; height: number },
    tabName = '검토',
  ) => {
    await page.setViewportSize(viewport);
    const tab = group.getByRole('tab', { name: tabName, exact: true });
    await tab.click();
    const reveal = await group.getByRole('tabpanel').evaluate((panel) => {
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
    expect(runtime).toHaveLength(0);
    await expectChoiceThreadScroll(page, group, viewport, tabName);
  };
  await expect(group).toBeVisible();
  await expect(activity).toHaveCount(1);
  await expect(activity).toHaveJSProperty('open', false);
  await expect(activitySummary).toHaveText('진행·선택 기록');
  await expect(activity.locator('summary:visible')).toHaveCount(1);
  await expect(history.locator('.agent-turn-history')).toHaveCount(0);
  await expect(activity.locator('[data-kind=process]')).toHaveCount(2);
  const originalReceipt = activity.locator('[data-kind=selection][data-record-id=original]');
  await expect(originalReceipt).not.toBeVisible();
  await activitySummary.click();
  await expect(activity).toHaveJSProperty('open', true);
  await expect(originalReceipt.locator('.scope-selection-complete')).toBeVisible();
  await expect(activity.locator('.agent-turn-history > summary:visible')).toHaveCount(2);
  await activity.locator('.agent-turn-history > summary').first().click();
  await expect(activity.locator('.progress-step-list').first()).toBeVisible();
  await expect(activityInputs).toHaveCount(0);
  await expect(group).toBeVisible();
  await activitySummary.click();
  await expect(activity).toHaveJSProperty('open', false);
  await expect(originalReceipt).not.toBeVisible();
  await expect(activity.locator('summary:visible')).toHaveCount(1);
  // Stable pointer layout must leave native keyboard disclosure intact.
  await activitySummary.focus();
  await activitySummary.press('Enter');
  await expect(activity).toHaveJSProperty('open', true);
  await expect(originalReceipt).toBeVisible();
  await activitySummary.press('Space');
  await expect(activity).toHaveJSProperty('open', false);
  await expect(originalReceipt).not.toBeVisible();
  expect(
    await activity.evaluate((node) =>
      Boolean(
        node.compareDocumentPosition(document.querySelector('.conversation-choices')!) &
        Node.DOCUMENT_POSITION_PRECEDING,
      ),
    ),
  ).toBe(true);
  expect(posted).toHaveLength(0);
  await expect(history.locator('.choice-history-note')).toHaveCount(0);
  await expect(
    history.locator('input:enabled, textarea:enabled, button[role=radio]:enabled'),
  ).toHaveCount(0);
  await expect(currentChoices.locator('.clarification-group')).toHaveCount(1);
  await expect(group.getByRole('tab')).toHaveCount(5);
  await expect(page.locator('.agent-results .clarify')).toHaveCount(0);
  await expect(page.getByText('조회 요청 중…', { exact: true })).toHaveCount(0);
  await expect(group.getByText('선택 완료 1 / 4', { exact: true })).toBeVisible();
  await expect(group.getByRole('checkbox')).toHaveCount(2);
  await expectPriorSelectionsOnly();
  await group.getByRole('checkbox', { name: '완료된 구매 요청 건수' }).uncheck();
  await wheelCurrentForm({ width: 390, height: 640 }, subjects[1]);
  expect(posted).toHaveLength(0);
  expect(runtime).toHaveLength(0);
  await page.setViewportSize({ width: 1440, height: 1000 });
  await group.getByRole('tab', { name: subjects[1], exact: true }).click();
  const radio = group.getByRole('radio', { name: /^일반 비품/ });
  await radio.scrollIntoViewIfNeeded();
  const beforeChoice = {
    card: (await group.boundingBox())!,
    footer: (await group.locator('.scope-selection-footer').boundingBox())!,
    submitted: await selections.innerHTML(),
  };
  await radio.check();
  await expect(group.getByRole('radio', { name: /^일반 비품/ })).toBeChecked();
  await expectPriorSelectionsOnly();
  expect(await selections.innerHTML()).toBe(beforeChoice.submitted);
  expect(Math.abs((await group.boundingBox())!.y - beforeChoice.card.y)).toBeLessThanOrEqual(1);
  expect(
    Math.abs(
      (await group.locator('.scope-selection-footer').boundingBox())!.y - beforeChoice.footer.y,
    ),
  ).toBeLessThanOrEqual(1);
  expect(posted).toHaveLength(0);
  await page.screenshot({ path: info.outputPath('clarification-group-desktop.png') });
  await group.getByRole('tab', { name: subjects[1], exact: true }).focus();
  await page.keyboard.press('ArrowRight');
  await expect(group.getByRole('tab', { name: subjects[2], exact: true })).toBeFocused();
  await group.getByRole('radio', { name: '직접 입력', exact: true }).check();
  const beforeTyping = {
    card: (await group.boundingBox())!,
    footer: (await group.locator('.scope-selection-footer').boundingBox())!,
    submitted: await selections.innerHTML(),
  };
  await group.getByRole('textbox').fill('승인 담당자만 포함합니다.');
  await expectPriorSelectionsOnly();
  expect(await selections.innerHTML()).toBe(beforeTyping.submitted);
  expect(Math.abs((await group.boundingBox())!.y - beforeTyping.card.y)).toBeLessThanOrEqual(1);
  expect(
    Math.abs(
      (await group.locator('.scope-selection-footer').boundingBox())!.y - beforeTyping.footer.y,
    ),
  ).toBeLessThanOrEqual(1);
  await page.keyboard.press('Enter');
  expect(posted).toHaveLength(0);
  expect(runtime).toHaveLength(0);
  await group.getByRole('tab', { name: subjects[3], exact: true }).click();
  await group.getByRole('radio', { name: /^업무용 장비/ }).check();
  await expectPriorSelectionsOnly();
  expect(posted).toHaveLength(0);
  await group.getByRole('tab', { name: '검토', exact: true }).click();
  await expect(
    group.getByRole('button', { name: '답변 제출하고 계속', exact: true }),
  ).toBeEnabled();
  await expect(group.getByRole('tabpanel')).toContainText(subjects[3]);
  for (const viewport of [
    { width: 1440, height: 1000 },
    { width: 900, height: 650 },
    { width: 390, height: 640 },
  ]) {
    await wheelCurrentForm(viewport);
    expect(posted).toHaveLength(0);
    expect(runtime).toHaveLength(0);
    await page.screenshot({
      path: info.outputPath(`clarification-group-wheel-${viewport.width}.png`),
    });
  }
  const accessibility = await new AxeBuilder({ page }).include('.clarification-group').analyze();
  expect(
    accessibility.violations.filter((violation) =>
      ['serious', 'critical'].includes(violation.impact ?? ''),
    ),
  ).toEqual([]);
  await group.getByRole('button', { name: '답변 제출하고 계속', exact: true }).click();
  await expect.poll(() => posted.length).toBe(1);
  // The form becomes history, but both selection stages stay in the current request.
  await expect(group).toHaveCount(0);
  await expectSubmittedSelections();
  await expect(selections.locator('[data-draft]')).toHaveCount(0);
  await expect(activity.locator('[data-record-id="group-chosen"]')).toHaveCount(1);
  await expect(activity.locator('[data-record-id="group-chosen"]')).not.toBeVisible();
  expect(runtime).toHaveLength(0);
  acknowledgeReply();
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
  await expectSubmittedSelections();
  const submittedGroup = activity.locator('[data-kind=selection][data-record-id="group-chosen"]');
  await expect(submittedGroup).toHaveCount(1);
  await expect(submittedGroup).not.toBeVisible();
  await expect(currentChoices.locator('.clarification-group')).toHaveCount(0);
  // Keep the press across a frame: the disappearing to-end button must not move it.
  await activitySummary.click({ delay: 150 });
  await expect(
    submittedGroup.getByText('선택한 답변을 반영했습니다.', { exact: true }),
  ).toBeVisible();
  await expect(submittedGroup.locator('.clarification-group-submitted li')).toHaveCount(4);
  await expect(activity.locator('[data-kind=process]')).toHaveCount(3);
  await expect(activityInputs).toHaveCount(0);
  await activitySummary.click();
  await expect(activity.locator('summary:visible')).toHaveCount(1);
  await expect(submittedGroup).not.toBeVisible();
  await expect(
    history.locator('input:enabled, textarea:enabled, button[role=radio]:enabled'),
  ).toHaveCount(0);

  await page.reload();
  await expectSubmittedSelections();
  await expect(currentChoices.locator('.clarification-group')).toHaveCount(0);
  expect(posted).toHaveLength(1);
  expect(runtime).toHaveLength(1);

  // A reload can read the old pending projection after a real child was accepted.
  // That original must stay read-only; its three unanswered siblings stay current.
  const acceptedChild = {
    ...base,
    id: 'accepted-choice-result',
    agent_turn_id: response.id,
    question: subjects[0],
    status: 'answered',
    term_answer: { question_id: children[0].id, option: null, text: null },
    answer: { ...blank, status: 'answered', columns: ['건수'], rows: [['2']] },
  };
  questions = [
    original,
    parent,
    ...children,
    { ...response, term_answer: { question_id: children[0].id, option: null, text: null } },
    acceptedChild,
  ];
  turns = turns.map((item) =>
    item.id === response.id ? { ...item, question_ids: [acceptedChild.id] } : item,
  );
  await page.reload();
  await expect(group).toBeVisible();
  await expect(group.getByRole('tab')).toHaveCount(4);
  await expect(group.getByRole('tab', { name: subjects[0], exact: true })).toHaveCount(0);
  await expect(group.getByRole('checkbox')).toHaveCount(0);
  for (const subject of subjects.slice(1))
    await expect(group.getByRole('tab', { name: subject, exact: true })).toHaveCount(1);
  await expect(group.getByRole('radio', { name: /^일반 비품/ })).toBeEnabled();
  await expect(activity).toHaveJSProperty('open', false);
  await expect(activity.locator('summary:visible')).toHaveCount(1);
  const acceptedReceipt = activity.locator('[data-kind=selection][data-record-id="choice-0"]');
  await expect(acceptedReceipt).toHaveCount(1);
  await expect(acceptedReceipt).not.toBeVisible();
  const acceptedAnswer = page.locator(`[data-result-id="${acceptedChild.id}"]`);
  await expect(acceptedAnswer).toHaveCount(0);
  await expect(
    page.locator('.conversation-progress').getByRole('button', { name: '결과 보기' }),
  ).toHaveCount(0);
  await activitySummary.click();
  await expect(acceptedReceipt.locator('.scope-selection-complete')).toBeVisible();
  await expect(activity.locator('[data-kind=process]')).toHaveCount(3);
  await expect(activityInputs).toHaveCount(0);
  await expect(group.getByRole('radio', { name: /^일반 비품/ })).toBeEnabled();
  await activitySummary.click();
  await expect(activity.locator('summary:visible')).toHaveCount(1);
  await expect(acceptedReceipt).not.toBeVisible();
  await expect(acceptedAnswer).toHaveCount(0);
  await expect(group).toBeVisible();
  await expect(
    history.locator('input:enabled, textarea:enabled, button[role=radio]:enabled'),
  ).toHaveCount(0);
  expect(posted).toHaveLength(1);
  expect(runtime).toHaveLength(1);
  await page.screenshot({ path: info.outputPath('clarification-current-after-reload.png') });
  expect(errors).toEqual([]);
});
