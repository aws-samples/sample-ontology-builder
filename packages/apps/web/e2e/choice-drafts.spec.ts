import { conversationHistory } from './conversation-navigation';
import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

test('older choices and partial-result barriers survive a newer request and conversation switches', async ({
  page,
}, info) => {
  const project = 'draft-transition-preview';
  const date = '2026-11-01T09:00:00Z';
  const blank = {
    question: '',
    status: 'chat',
    spec: null,
    sql: '',
    columns: [] as string[],
    rows: [] as string[][],
    notes: [],
    message: '',
    clarification: null,
    knowledge_version: 12,
    elapsed_ms: {},
    scanned_bytes: 0,
  };
  const base = {
    conversation_id: 'c1',
    asked_at: date,
    finished_at: date,
    error: '',
    term_answer: null,
    knowledge_added: null,
    response_language: 'ko',
    remembered: [],
  };
  const original = {
    ...base,
    id: 'older-request',
    question: '이전 기기 조회',
    status: 'chat',
    parts: ['older-choice', 'partial-result'],
    answer: { ...blank, message: '조회할 회사 범위를 확인합니다.' },
  };
  const choice = {
    ...base,
    id: 'older-choice',
    agent_turn_id: original.id,
    question: '이전 기기의 회사 범위',
    status: 'needs_clarification',
    answer: {
      ...blank,
      status: 'needs_clarification',
      clarification: {
        kind: 'choice',
        term: '회사',
        question: '이전 조회의 회사 범위를 선택하세요.',
        options: [
          { label: '우리 회사만', description: '', meaning: '', refers: [] },
          { label: '전체 회사', description: '', meaning: '', refers: [] },
        ],
      },
    },
  };
  const partial = {
    ...base,
    id: 'partial-result',
    agent_turn_id: original.id,
    question: '먼저 완료된 원장 기록',
    status: 'answered',
    answer: {
      ...blank,
      status: 'answered',
      sql: 'SELECT id FROM shop.orders',
      columns: ['기록'],
      rows: [['HIDDEN-PARTIAL-RECORD']],
    },
  };
  const questions: object[] = [original, choice, partial];
  const other = {
    ...base,
    conversation_id: 'c2',
    id: 'other-request',
    question: '다른 대화',
    status: 'chat',
    answer: { ...blank, message: '다른 대화의 저장된 답변입니다.' },
  };
  let newQuestion: Record<string, unknown> | undefined;
  const writes: string[] = [];
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route('**/config.json', (route) =>
    route.fulfill({
      json: { auth: 'dev', realtime: false, agentChat: false, answerStream: false },
    }),
  );
  await page.route('**/api/**', (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === `/api/projects/${project}`)
      return route.fulfill({
        json: {
          id: project,
          name: '선택값 전환 검증',
          description: '',
          role: 'viewer',
          knowledge_languages: ['ko'],
        },
      });
    if (path.endsWith('/documents')) return route.fulfill({ json: { documents: [] } });
    if (path.endsWith('/document-collections')) return route.fulfill({ json: { collections: [] } });
    if (path.endsWith('/web-sources')) return route.fulfill({ json: { sources: [] } });
    if (path.endsWith('/analyses')) return route.fulfill({ json: { analyses: [] } });
    if (path.endsWith('/knowledge/review/settings'))
      return route.fulfill({ json: { enabled: false } });
    return route.fulfill({ status: 404, json: { detail: 'Not used by this fixture' } });
  });
  await showcase(page, project);
  await page.route(`**/api/projects/${project}/chat/question-options`, (route) =>
    route.fulfill({
      json: {
        agent_chat: false,
        models: [{ id: 'synthetic', label: 'Test model' }],
        default_model: 'synthetic',
        stop: false,
      },
    }),
  );
  await page.route(`**/api/projects/${project}/chat/conversations`, (route) =>
    route.fulfill({
      json: {
        conversations: [
          { id: 'c1', title: original.question, created_at: date, updated_at: date },
          { id: 'c2', title: other.question, created_at: date, updated_at: date },
        ],
      },
    }),
  );
  await page.route(`**/api/projects/${project}/chat/conversations/c1/questions`, (route) =>
    route.fulfill({ json: { questions } }),
  );
  await page.route(`**/api/projects/${project}/chat/conversations/c2/questions`, (route) =>
    route.fulfill({ json: { questions: [other] } }),
  );
  await page.route(`**/api/projects/${project}/chat/questions/new-request`, (route) =>
    route.fulfill({ json: newQuestion }),
  );
  await page.route(`**/api/projects/${project}/chat/questions`, (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    writes.push(route.request().method());
    newQuestion = {
      ...base,
      id: 'new-request',
      asked_at: '2026-11-01T09:01:00Z',
      finished_at: null,
      question: route.request().postDataJSON().question,
      status: 'running',
      answer: null,
    };
    questions.push(newQuestion);
    return route.fulfill({ status: 202, json: newQuestion });
  });
  await page.route('**/*', (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (
      !['GET', 'HEAD', 'OPTIONS'].includes(request.method()) &&
      path !== `/api/projects/${project}/chat/questions`
    )
      throw new Error(`Unexpected write: ${request.method()} ${path}`);
    return route.fallback();
  });
  await page.goto(`/projects/${project}?conversation=c1`);
  const earlierRadio = page.getByRole('radio', { name: /전체 회사/ });
  await earlierRadio.click();
  await expect(earlierRadio).toHaveAttribute('aria-checked', 'true');
  await expect(page.getByText('HIDDEN-PARTIAL-RECORD')).toHaveCount(0);
  const earlierExchange = page
    .locator('.agent-exchange')
    .filter({ has: page.getByText(original.question, { exact: true }) });
  await expect(earlierExchange.locator('.request-selection-summary')).toHaveCount(0);
  await earlierRadio.evaluate((element) => {
    (window as unknown as { retainedRadio: Element }).retainedRadio = element;
  });
  const composer = page.getByRole('textbox', { name: '질문', exact: true });
  await composer.fill('새 독립 질문');
  await composer.press('Enter');
  await expect.poll(() => writes.length).toBe(1);
  await expect(page.getByText('HIDDEN-PARTIAL-RECORD')).toHaveCount(0);
  Object.assign(newQuestion!, {
    status: 'chat',
    finished_at: '2026-11-01T09:01:02Z',
    answer: { ...blank, message: '새 독립 질문의 답변입니다.' },
  });
  await expect(page.getByText('새 독립 질문의 답변입니다.', { exact: true })).toBeVisible();
  await expect(earlierRadio).toHaveAttribute('aria-checked', 'true');
  expect(
    await earlierRadio.evaluate(
      (element) => element === (window as unknown as { retainedRadio: Element }).retainedRadio,
    ),
  ).toBe(true);
  await expect(earlierExchange.locator('.request-selection-summary')).toHaveCount(0);
  await expect(page.getByText('HIDDEN-PARTIAL-RECORD')).toHaveCount(0);
  await (
    await conversationHistory(page)
  )
    .locator('.sidebar-history-item', { hasText: '다른 대화' })
    .click();
  await expect(page.getByText('다른 대화의 저장된 답변입니다.', { exact: true })).toBeVisible();
  await (
    await conversationHistory(page)
  )
    .locator('.sidebar-history-item', { hasText: '이전 기기 조회' })
    .click();
  const restored = page.getByRole('radio', { name: /전체 회사/ });
  await expect(restored).toHaveAttribute('aria-checked', 'true');
  await restored.focus();
  await expect(restored).toBeFocused();
  await expect(earlierExchange.locator('.request-selection-summary')).toHaveCount(0);
  await expect(page.getByText('HIDDEN-PARTIAL-RECORD')).toHaveCount(0);
  await page.screenshot({ path: info.outputPath('desktop-drafts.png'), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(restored).toHaveAttribute('aria-checked', 'true');
  await expect(page.getByText('HIDDEN-PARTIAL-RECORD')).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  );
  const submit = page.getByRole('button', { name: '답하기', exact: true });
  await submit.scrollIntoViewIfNeeded();
  const [buttonBox, composerBox] = await Promise.all([
    submit.boundingBox(),
    composer.boundingBox(),
  ]);
  expect(buttonBox!.y + buttonBox!.height).toBeLessThanOrEqual(composerBox!.y);
  await page.screenshot({ path: info.outputPath('mobile-drafts.png'), fullPage: true });
  expect(writes).toEqual(['POST']);
  expect(errors).toEqual([]);
});
