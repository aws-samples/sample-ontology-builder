import { expect, test } from '@playwright/test';
import { routeRuntime } from './runtime';
import { knowledgePage, showcase, showcaseSnapshot } from './showcase';

test('empty results share one table while unresolved results and original details stay accessible', async ({
  page,
}, info) => {
  const project = 'result-summary-preview';
  const date = '2026-11-01T09:00:00Z';
  const targets = [
    { id: 'inventory.stock_asia', label: '재고 서비스 · 아시아' },
    { id: 'inventory.stock_europe', label: '재고 서비스 · 유럽' },
    { id: 'orders.orders_asia', label: '주문 서비스 · 아시아' },
    { id: 'orders.orders_europe', label: '주문 서비스 · 유럽' },
  ];
  const ledger = { id: 'inventory.ledger', label: '품목 원장 · 입출고 이력' };
  const tables = [...targets, ledger].map((target) => ({
    ...showcaseSnapshot.tables[0],
    id: target.id,
    database: target.id.split('.')[0],
    name: target.id.split('.')[1],
    label: target.label,
    role: 'dimension',
    temporal_partition_keys: [],
    latest_partition: {},
    columns: [
      {
        name: 'id',
        label: '품목',
        type: 'varchar',
        role: 'identifier',
        description: '',
        synonyms: [],
        values: [],
        partition_key: false,
      },
    ],
  }));
  const blank = {
    question: '',
    status: 'chat',
    engine: 'queryspec',
    spec: null,
    sql: '',
    columns: [] as string[],
    column_types: [] as string[],
    column_readings: [] as string[],
    rows: [] as string[][],
    notes: [],
    reason_shown: '',
    message: '',
    refusal: null,
    fallthrough: [],
    evidence: [],
    knowledge_version: 12,
    elapsed_ms: {},
    scanned_bytes: 0,
    clarification: null,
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
  const parent = {
    ...base,
    id: 'lookup',
    question: '아시아와 유럽의 재고 및 주문 기록을 확인해 주세요.',
    status: 'chat',
    answer: blank,
  };
  const applied = { term: '조회 범위', meaning: '확정된 주문과 가용 재고를 기준으로 조회합니다.' };
  const result = (target: { id: string; label: string }, id: string) => ({
    ...base,
    id,
    agent_turn_id: parent.id,
    question: `${target.label}의 품목 기록을 확인해 주세요.`,
    status: 'answered',
    answer: {
      ...blank,
      status: 'answered',
      sql: `SELECT id FROM ${target.id}`,
      columns: ['품목'],
      column_types: ['varchar'],
      reason_shown: `${target.label}에서 선택한 조건으로 조회했습니다.`,
      notes: [{ code: 'text', params: { text: `원본 해석 메모: ${target.label}` } }],
      spec: {
        answerable: true,
        measures: [],
        dimensions: [{ table: target.id, column: 'id', label: '품목' }],
        filters: [],
        period: null,
        assumed_terms: [],
        used_terms: [],
        defaulted: [],
        reason: '',
      },
      read: {
        knowledge_version: 12,
        tables: [{ id: target.id, label: target.label }],
        joins: [],
        joins_complete: true,
        rules: [],
        periods: [],
        filters: [],
      },
    },
  });
  const empty = targets.map((target, index) => ({
    ...result(target, `empty-${index}`),
    ...(index < 3 ? { applied_answer: applied } : {}),
  }));
  const longReview =
    '입출고 이력을 기준으로 시작한 조회는 아직 이동이 없는 품목을 빠뜨릴 수 있습니다. 원장에만 존재하는 품목도 포함해야 하므로 현재 빈 결과만으로 해당 품목이 없다고 판단할 수 없습니다. 원장 기준으로 범위와 연결 관계를 다시 확인해야 합니다.';
  const uncertain = result(ledger, 'unconfirmed-ledger');
  const uncertainAnswer = {
    ...uncertain.answer,
    reason_shown: longReview,
    fallthrough: [
      {
        engine: 'queryspec',
        kind: 'doubted',
        difference: 'other',
        reason: longReview,
        stated: '원장과 입출고 이력',
        sql: uncertain.answer.sql,
      },
    ],
  };
  const questions = [parent, { ...uncertain, answer: uncertainAnswer }, ...empty];
  const turn = {
    id: parent.id,
    conversation_id: 'c1',
    status: 'completed',
    cancel_requested: false,
    created_at: date,
    finished_at: '2026-11-01T09:00:37Z',
    model_id: 'synthetic',
    calls: [{ id: 'lookup-call', name: 'ask', status: 'completed', elapsed_ms: 37_000 }],
    question_ids: [uncertain.id, ...empty.map((item) => item.id)],
    model_calls: 1,
    input_tokens: 0,
    output_tokens: 0,
    model_usd: 0,
    withheld: '',
    revision: 1,
  };
  const writes: string[] = [];
  const runtime: string[] = [];
  const errors: string[] = [];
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
          name: '재고와 주문 조회',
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
    if (path.endsWith('/chat/availability')) return route.fulfill({ json: { busy: false } });
    return route.fulfill({ status: 404, json: { detail: 'Not needed by this fixture' } });
  });
  await showcase(page, project);
  await page.route(`**/api/projects/${project}/knowledge/pages`, (route) =>
    route.fulfill(
      knowledgePage({
        json: {
          version: { version: 12, status: 'published' },
          snapshot: {
            ...showcaseSnapshot,
            project_id: project,
            tables: [...showcaseSnapshot.tables, ...tables],
          },
        },
      }),
    ),
  );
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
    route.fulfill({ json: { turns: [turn] } }),
  );
  await page.route('**/*', (route) => {
    const request = route.request();
    if (!['GET', 'HEAD', 'OPTIONS'].includes(request.method())) {
      writes.push(`${request.method()} ${new URL(request.url()).pathname}`);
      return route.abort();
    }
    return route.fallback();
  });
  await routeRuntime(page, (route) => {
    runtime.push(route.request().url());
    return route.abort();
  });
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto(`/projects/${project}?conversation=c1`);
  const exchange = page.locator('[data-turn="lookup"]');
  // A request answered in one go is read in its own report, from its first result on.
  const results = exchange.getByRole('region', { name: '분석 결과' });
  const summary = results.locator('.empty-results');
  const table = summary.getByRole('table', { name: '조회 결과 4개 항목' });
  const uncertainCard = results.locator('[data-result-id="unconfirmed-ledger"]');
  const warning = uncertainCard.getByText(
    '조회 결과를 확정하지 못했습니다. 이 결과만으로 기록이 없다고 판단할 수 없습니다.',
    { exact: true },
  );
  const review = uncertainCard.locator('.answer-review-details');
  const conditions = exchange.locator('.applied-conditions');
  const row = (index: number) =>
    summary.locator(`.empty-results-row[data-question-id="empty-${index}"]`);
  await expect(table).toBeVisible();
  await expect(table.getByRole('rowheader')).toHaveCount(4);
  await expect(table.getByRole('columnheader')).toHaveCount(3);
  await expect(summary.getByText('일치하는 기록 없음', { exact: true })).toHaveCount(4);
  await expect(
    summary.getByText('각 항목의 조회 범위와 조건에서 반환된 기록이 없습니다.', { exact: true }),
  ).toBeVisible();
  for (let index = 0; index < targets.length; index++) {
    await expect(row(index).getByRole('rowheader')).toHaveText(targets[index].label);
    await expect(row(index).getByRole('rowheader').locator('span')).toHaveAttribute(
      'title',
      targets[index].label,
    );
  }
  expect(
    await exchange
      .locator('.qa-question')
      .evaluate((node) =>
        Boolean(
          node.compareDocumentPosition(document.querySelector('.empty-results')!) &
          Node.DOCUMENT_POSITION_FOLLOWING,
        ),
      ),
  ).toBe(true);
  await expect(summary.locator('.answer-slot')).toHaveCount(0);
  await expect(results).toHaveCount(1);
  await expect(page.locator('.request-results')).toHaveCount(0);
  // The one to be looked at again, then one overview for the four that came back empty.
  await expect(results.locator('[data-result-id]')).toHaveCount(2);
  // Each of the four can be read on the desk; the one not confirmed is not among them.
  await expect(results.getByRole('button', { name: '계산 결과 4개와 근거' })).toBeVisible();
  await expect(warning).toBeVisible();
  await expect(review).toHaveJSProperty('open', false);
  await expect(review.locator('.answer-reason')).not.toBeVisible();
  // Named once, by the report.
  await expect(uncertainCard.getByRole('heading')).toHaveCount(1);
  await expect(uncertainCard.getByRole('heading')).toContainText(ledger.label);
  await expect(conditions).toHaveCount(1);
  await expect(conditions.locator(':scope > summary')).toHaveText('이번 조회에 적용한 조건');
  await expect(exchange.getByText('이 질문에만 쓴 답', { exact: true })).toHaveCount(0);
  await conditions.locator(':scope > summary').click();
  await expect(conditions.locator('.applied-answer-detail > p')).toHaveCount(1);
  await expect(conditions).toContainText(applied.meaning);
  await conditions.locator(':scope > summary').click();
  await review.locator(':scope > summary').click();
  await expect(review.locator('.answer-reason')).toContainText(longReview);
  await expect(review.locator('.answer-reason')).toBeVisible();
  await expect(warning).toBeVisible();
  await review.locator(':scope > summary').click();
  await expect(review.locator('.answer-reason')).not.toBeVisible();
  await expect(warning).toBeVisible();
  await page.screenshot({ path: info.outputPath('result-summary-desktop.png') });

  await row(0).getByRole('button').click();
  const firstDetails = summary.locator('.answer-slot[data-question-id="empty-0"]');
  await expect(firstDetails).toBeVisible();
  await expect(summary.locator('.answer-slot')).toHaveCount(1);
  await expect(firstDetails.getByText(empty[0].answer.reason_shown, { exact: true })).toBeVisible();
  await expect(
    firstDetails.getByRole('button', { name: '자세히 보기', exact: true }),
  ).toBeEnabled();
  await expect(firstDetails.getByRole('button', { name: 'Knoria AI', exact: true })).toBeEnabled();
  await firstDetails.getByRole('button', { name: '해석 노트 1', exact: true }).click();
  const notes = page.getByRole('dialog', { name: '이 답을 어떻게 읽고 셌는지' });
  await expect(
    notes.getByText(`원본 해석 메모: ${targets[0].label}`, { exact: true }),
  ).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(notes).not.toBeVisible();
  await expect(exchange.locator('.applied-answer-note')).toHaveCount(1);
  await expect(results.locator('.applied-answer-note')).toHaveCount(0);
  await expect(warning).toBeVisible();
  await row(1).getByRole('button').click();
  await expect(firstDetails).toHaveCount(0);
  await expect(summary.locator('.answer-slot[data-question-id="empty-1"]')).toBeVisible();
  await expect(summary.locator('.answer-slot')).toHaveCount(1);
  await row(1).getByRole('button').click();
  await expect(summary.locator('.answer-slot')).toHaveCount(0);

  await page.setViewportSize({ width: 390, height: 720 });
  await summary.scrollIntoViewIfNeeded();
  await expect(table).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  expect(await summary.evaluate((node) => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  await row(3).getByRole('button').click();
  const mobileDetails = summary.locator('.answer-slot[data-question-id="empty-3"]');
  await expect(mobileDetails).toBeVisible();
  await expect(
    mobileDetails.getByRole('button', { name: '자세히 보기', exact: true }),
  ).toBeEnabled();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  expect(await summary.evaluate((node) => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  await expect(warning).toBeVisible();
  await page.screenshot({ path: info.outputPath('result-summary-mobile-details.png') });
  await row(3).getByRole('button').click();
  await expect(summary.locator('.answer-slot')).toHaveCount(0);
  await expect(review).toHaveJSProperty('open', false);
  await expect(warning).toBeVisible();
  await page.screenshot({ path: info.outputPath('result-summary-mobile.png') });
  expect(writes).toEqual([]);
  expect(runtime).toEqual([]);
  expect(errors).toEqual([]);
});
