import { expect, test, type Page } from '@playwright/test';
import type { ClarificationBatchItem } from '../src/lib/questions';
import { showcase } from './showcase';

const date = '2026-11-02T06:00:00Z';
const subjects = [
  '주문 기록에서\n주문 번호와 현재 상태를 조회합니다.',
  '반품 기록에서\n접수 번호와 현재 상태를 조회합니다.',
  '배송 기록에서\n운송장 번호와 현재 상태를 조회합니다.',
];
const companyOptions = ['우리 회사(샘플 회사) 기준', '접근 가능한 모든 회사 기준'];

async function install(page: Page) {
  const project = 'compact-clarification';
  const base = {
    conversation_id: 'c1',
    asked_at: date,
    finished_at: date,
    error: '',
    term_answer: null,
    knowledge_added: null,
    response_language: 'ko',
    remembered: [],
    parts: [] as string[],
  };
  const blank = {
    question: '',
    status: 'chat',
    spec: null,
    sql: '',
    columns: [],
    rows: [],
    notes: [],
    message: '',
    clarification: null,
    scope_selection: null,
    knowledge_version: 12,
    elapsed_ms: {},
    scanned_bytes: 0,
  };
  const parent = {
    ...base,
    id: 'parent',
    question: '주문과 반품, 배송의 기록을 함께 확인해 주세요.',
    status: 'chat',
    answer: { ...blank, message: '각 기록에서 조회할 회사 범위를 확인합니다.' },
  };
  const children = subjects.map((question, index) => ({
    ...base,
    id: `item-${index + 1}`,
    agent_turn_id: parent.id,
    question,
    status: 'needs_clarification',
    answer: {
      ...blank,
      status: 'needs_clarification',
      clarification: {
        kind: 'choice',
        term: `회사 범위 ${index + 1}`,
        question: '조회할 회사 범위를\n선택해 주세요.',
        options: companyOptions.map((label) => ({
          label,
          description: '',
          meaning: '',
          refers: [],
        })),
      },
    },
  }));
  const turn = (id: string, questionIds: string[]) => ({
    id,
    conversation_id: 'c1',
    status: 'completed',
    cancel_requested: false,
    created_at: date,
    finished_at: date,
    model_id: 'synthetic',
    calls: [],
    question_ids: questionIds,
    model_calls: 1,
    input_tokens: 0,
    output_tokens: 0,
    model_usd: 0,
    withheld: '',
    revision: 1,
  });
  let questions: unknown[] = [parent, ...children.toReversed()];
  let turns = [
    turn(
      parent.id,
      children.map((child) => child.id),
    ),
  ];
  const posted: { reply_batch: ClarificationBatchItem[] }[] = [];
  const unexpected: string[] = [];
  const errors: string[] = [];
  let acknowledge!: () => void;
  const acknowledgement = new Promise<void>((resolve) => {
    acknowledge = resolve;
  });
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
          name: '간결한 조회 조건 검증',
          description: '',
          role: 'viewer',
          knowledge_languages: ['ko'],
        },
      });
    for (const [suffix, key] of [
      ['/documents', 'documents'],
      ['/document-collections', 'collections'],
      ['/web-sources', 'sources'],
      ['/analyses', 'analyses'],
    ])
      if (path.endsWith(suffix)) return route.fulfill({ json: { [key]: [] } });
    if (path.endsWith('/knowledge/review/settings'))
      return route.fulfill({ json: { enabled: false } });
    return route.fulfill({ status: 404, json: { detail: 'Unused fixture endpoint' } });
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
  await page.route(`**/api/projects/${project}/chat/conversations`, (route) =>
    route.fulfill({
      json: {
        conversations: [{ id: 'c1', title: parent.question, created_at: date, updated_at: date }],
      },
    }),
  );
  await page.route(`**/api/projects/${project}/chat/conversations/c1/questions`, (route) =>
    route.fulfill({ json: { questions } }),
  );
  await page.route(`**/api/projects/${project}/chat/conversations/c1/turns`, (route) =>
    route.fulfill({ json: { turns } }),
  );
  await page.route(`**/api/projects/${project}/chat/availability`, (route) =>
    route.fulfill({ json: { busy: false } }),
  );
  await page.route(`**/api/projects/${project}/chat/turns`, async (route) => {
    const payload = route.request().postDataJSON();
    posted.push(payload);
    await acknowledgement;
    const response = {
      ...base,
      id: 'batch-result',
      question: parent.question,
      status: 'chat',
      answer: blank,
    };
    const receipts = (payload.reply_batch as ClarificationBatchItem[]).map((item, index) => ({
      ...base,
      id: `receipt-${index}`,
      agent_turn_id: response.id,
      question: children[index].question,
      status: 'chat',
      answer: blank,
      term_answer: { question_id: item.question_id, option: null, text: null, ...item.reply },
    }));
    const responseTurn = turn(
      response.id,
      receipts.map((receipt) => receipt.id),
    );
    questions = [
      parent,
      ...children.map((child) => ({ ...child, status: 'clarified' })),
      response,
      ...receipts,
    ];
    turns = [...turns, responseTurn];
    return route.fulfill({ status: 202, json: { question: response, turn: responseTurn } });
  });
  await page.route('**/answerer/**', (route) =>
    route.fulfill({
      contentType: 'text/event-stream',
      body: `data: ${JSON.stringify({ type: 'done', question_id: 'batch-result' })}\n\n`,
    }),
  );
  await page.route('**/*', (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (
      ['GET', 'HEAD', 'OPTIONS'].includes(request.method()) ||
      path === `/api/projects/${project}/chat/turns` ||
      path.startsWith('/answerer/')
    )
      return route.fallback();
    unexpected.push(`${request.method()} ${path}`);
    return route.fulfill({ status: 418, json: { detail: 'Unexpected fixture write' } });
  });
  return { project, children, posted, unexpected, errors, acknowledge };
}

for (const viewport of [
  { name: 'desktop', width: 1440, height: 1000 },
  { name: 'mobile', width: 390, height: 760 },
])
  test(`short clarification choices stay compact and submit only after review on ${viewport.name}`, async ({
    page,
  }, info) => {
    const fixture = await install(page);
    await page.setViewportSize(viewport);
    await page.goto(`/projects/${fixture.project}?conversation=c1`);
    const group = page.locator('.conversation-choices .clarification-group');
    const panel = group.getByRole('tabpanel');
    const footer = group.locator('.scope-selection-footer');
    const summary = page.locator('.request-selection-summary');
    await expect(group.getByRole('tab')).toHaveCount(4);
    await expect(group.getByRole('tab').first()).toHaveAttribute('aria-selected', 'true');
    await expect(panel.locator('h4')).toHaveText(subjects[0]);
    await expect(panel.locator('h4')).toHaveCSS('white-space', 'normal');
    // A second look at what is open is asked a line for each.
    await expect(panel.locator('.clarification-group-prompt')).toHaveCSS('white-space', 'pre-line');
    await expect(panel).toHaveCSS('opacity', '1');

    const initial = await group.evaluate((node) => {
      const panel = node.querySelector<HTMLElement>('.scope-selection-panel')!;
      return {
        height: node.getBoundingClientRect().height,
        overflow: panel.scrollHeight - panel.clientHeight,
        options: [...node.querySelectorAll('.clarification-group-option')].map((option) => {
          const box = option.getBoundingClientRect();
          return { top: box.top, height: box.height, right: box.right };
        }),
      };
    });
    if (viewport.name === 'desktop') {
      expect(
        initial.height,
        'A short question does not reserve a large blank card',
      ).toBeLessThanOrEqual(341);
      expect(initial.overflow, 'Basic choices fit without their own scrollbar').toBeLessThanOrEqual(
        1,
      );
      expect(
        Math.max(...initial.options.map((option) => option.top)) - initial.options[0].top,
      ).toBeLessThanOrEqual(1);
    } else {
      expect(new Set(initial.options.map((option) => Math.round(option.top))).size).toBeGreaterThan(
        1,
      );
      for (const option of initial.options) expect(option.height).toBeGreaterThanOrEqual(44);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      viewport.width,
    );
    expect(await group.evaluate((node) => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(
      1,
    );
    await expect(summary).toHaveCount(0);
    const footerY = (await footer.boundingBox())!.y;
    const cardHeight = (await group.boundingBox())!.height;
    const expectStable = async () => {
      await expect
        .poll(async () => Math.abs((await footer.boundingBox())!.y - footerY))
        .toBeLessThanOrEqual(1);
      expect(Math.abs((await group.boundingBox())!.height - cardHeight)).toBeLessThanOrEqual(1);
      await expect(summary).toHaveCount(0);
      expect(fixture.posted).toHaveLength(0);
    };

    for (let index = 0; index < subjects.length; index++) {
      await expect(panel.locator('h4')).toHaveText(subjects[index]);
      await panel.getByRole('radio', { name: companyOptions[index % 2], exact: true }).check();
      await expectStable();
      const next = footer.getByRole('button', {
        name: index === subjects.length - 1 ? '검토' : '다음',
        exact: true,
      });
      await expect(next).toBeInViewport({ ratio: 1 });
      const box = (await next.boundingBox())!;
      // A raw click cannot hide a displaced footer by scrolling it into view first.
      await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
      await expectStable();
    }
    await expect(group.getByRole('tab', { name: '검토', exact: true })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    await expect(panel.locator('.clarification-group-review > li')).toHaveCount(3);
    await page.screenshot({ path: info.outputPath(`compact-review-${viewport.name}.png`) });
    const submit = footer.getByRole('button', { name: '답변 제출하고 계속', exact: true });
    await expect(submit).toBeEnabled();
    await submit.click();
    try {
      await expect.poll(() => fixture.posted.length).toBe(1);
      await expect(summary.locator('.request-selection-entry')).toHaveCount(3);
      for (const [index, child] of fixture.children.entries())
        await expect(summary.locator(`[data-selection-id="${child.id}"]`)).toContainText(
          companyOptions[index % 2],
        );
      expect(
        fixture.posted[0].reply_batch.map((item) => ({ id: item.question_id, reply: item.reply })),
      ).toEqual(
        fixture.children.map((child, index) => ({
          id: child.id,
          reply: { option: index % 2, remember: false },
        })),
      );
    } finally {
      fixture.acknowledge();
    }
    expect(fixture.unexpected).toEqual([]);
    expect(fixture.errors).toEqual([]);
  });
