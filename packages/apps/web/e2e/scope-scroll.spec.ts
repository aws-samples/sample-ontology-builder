import { expect, test, type Page } from '@playwright/test';
import { expectChoiceThreadScroll } from './choice-scroll';
import { showcase } from './showcase';

async function openScopeReview(page: Page, targets: string[]) {
  const project = 'three-item-review-scroll';
  const date = '2026-11-02T03:00:00Z';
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
    parts: [],
  };
  const earlier = {
    ...base,
    id: 'earlier-answer',
    question: '주문과 반품 기록을 조회할 때 확인할 내용을 정리해 주세요.',
    status: 'chat',
    answer: {
      ...blank,
      // Keep enough prior content for 120px wheel gestures above the compact card, in the
      // wider conversation column the sidebar deck leaves.
      message: [
        '주문 기록에는 접수 시점과 상품, 고객, 결제 금액이 포함됩니다.',
        '주문을 비교할 때는 조회 기간과 취소된 주문의 포함 여부를 확인합니다.',
        '반품 기록에는 반품 접수일과 사유, 원래 주문을 연결하는 값이 있습니다.',
        '반품 이력이 없는 주문도 전체 주문 목록에는 그대로 포함됩니다.',
        '고객별로 집계할 때는 고객이 남긴 여러 주문을 같은 고객으로 묶습니다.',
        '각 조회에서 사용한 기준과 기록의 범위를 결과와 함께 확인할 수 있습니다.',
      ]
        .join('\n\n')
        .repeat(8),
    },
  };
  const parts = targets.map((question, index) => ({ index, question }));
  const pending = {
    ...base,
    id: 'three-item-selection',
    asked_at: '2026-11-02T03:01:00Z',
    finished_at: '2026-11-02T03:01:00Z',
    question: '지난달 주문과 반품 현황을 세 가지 기준으로 확인해 주세요.',
    status: 'needs_clarification',
    answer: {
      ...blank,
      status: 'needs_clarification',
      clarification: {
        kind: 'choice',
        term: '조회할 항목',
        question: '조회할 항목을 선택하세요.',
        options: [],
      },
      scope_selection: { id: 'c'.repeat(64), parts, max_selected: parts.length },
    },
  };
  const errors: string[] = [];
  const writes: string[] = [];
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
          name: '주문과 반품 조회',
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
          { id: 'c1', title: pending.question, created_at: date, updated_at: pending.asked_at },
        ],
      },
    }),
  );
  await page.route(`**/api/projects/${project}/chat/conversations/c1/questions`, (route) =>
    route.fulfill({ json: { questions: [earlier, pending] } }),
  );
  await page.route(`**/api/projects/${project}/chat/conversations/c1/turns`, (route) =>
    route.fulfill({ json: { turns: [] } }),
  );
  await page.route(`**/api/projects/${project}/chat/availability`, (route) =>
    route.fulfill({ json: { busy: false } }),
  );
  await page.route('**/*', (route) => {
    if (['GET', 'HEAD', 'OPTIONS'].includes(route.request().method())) return route.fallback();
    writes.push(`${route.request().method()} ${new URL(route.request().url()).pathname}`);
    return route.fulfill({ status: 418, json: { detail: 'This review has not been submitted' } });
  });

  await page.goto(`/projects/${project}?conversation=c1`);
  const card = page.locator('.conversation-choices .scope-selection');
  return { card, parts, writes, errors };
}

test('a fitting three-item review lets the conversation scroll and contains overflow after resizing', async ({
  page,
}, info) => {
  const desktop = { width: 1440, height: 1000 };
  await page.setViewportSize(desktop);
  const { card, parts, writes, errors } = await openScopeReview(page, [
    '지난달 접수한 주문의 목록과 고객별 주문 금액을 확인해 주세요.',
    '지난달 반품을 접수한 주문의 목록과 반품 사유를 확인해 주세요.',
    '반품 이력이 없는 주문도 포함하여 전체 주문과 반품 금액을 비교해 주세요.',
  ]);
  const panel = card.getByRole('tabpanel');
  const thread = page.locator('.question-thread');
  const footer = card.locator('.scope-selection-footer');
  await card.getByRole('tab', { name: '검토', exact: true }).click();
  await expect(panel.getByRole('listitem')).toHaveCount(3);
  const firstTarget = panel.getByRole('button', {
    name: `1. ${parts[0].question} (포함됨)`,
    exact: true,
  });
  await expect(firstTarget).toBeVisible();
  const textHeight = await firstTarget.evaluate((button) => {
    const text = document.createRange();
    text.selectNodeContents(button);
    return text.getBoundingClientRect().height;
  });
  expect(textHeight, 'A short target and its status fit on one desktop line').toBeLessThan(30);

  const scrollConversation = async () => {
    expect((await card.boundingBox())!.height).toBeLessThanOrEqual(441);
    await expect
      .poll(() => panel.evaluate((node) => node.scrollHeight - node.clientHeight))
      .toBe(0);
    await expect(panel).toHaveCSS('overscroll-behavior-y', 'auto');
    await expect(card.getByRole('button', { name: '다음 대상 보기' })).toHaveCount(0);
    await expect(card.getByRole('button', { name: '맨 위로' })).toHaveCount(0);
    await expect.poll(() => thread.evaluate((node) => node.scrollTop)).toBeGreaterThan(120);
    const before = await thread.evaluate((node) => node.scrollTop);
    const footerBefore = (await footer.boundingBox())!.y;
    const pageBefore = await page.evaluate(() => window.scrollY);
    const pointAtBody = async () => {
      const point = await panel.evaluate((node) => {
        const body = node.getBoundingClientRect();
        const outer = node.closest('.question-thread')!.getBoundingClientRect();
        const top = Math.max(body.top, outer.top);
        const bottom = Math.min(body.bottom, outer.bottom);
        const x = body.left + body.width / 2;
        const y = top + (bottom - top) * 0.75;
        const hit = document.elementFromPoint(x, y);
        return { x, y, height: bottom - top, overBody: hit === node || node.contains(hit) };
      });
      expect(point.height).toBeGreaterThan(120);
      expect(point.overBody).toBe(true);
      await page.mouse.move(point.x, point.y);
    };

    // Use actual wheel gestures over the review, including its blank body area.
    // No locator action or direct scroll assignment can reveal the conversation.
    await pointAtBody();
    await page.mouse.wheel(0, -120);
    await expect.poll(() => thread.evaluate((node) => node.scrollTop)).toBeCloseTo(before - 120, 0);
    expect(await panel.evaluate((node) => node.scrollTop)).toBe(0);
    await pointAtBody();
    await page.mouse.wheel(0, 120);
    await expect.poll(() => thread.evaluate((node) => node.scrollTop)).toBeCloseTo(before, 0);
    expect(await panel.evaluate((node) => node.scrollTop)).toBe(0);
    expect(Math.abs((await footer.boundingBox())!.y - footerBefore)).toBeLessThanOrEqual(1);
    expect(await page.evaluate(() => window.scrollY)).toBe(pageBefore);
  };

  await scrollConversation();
  const mobile = { width: 390, height: 640 };
  await page.setViewportSize(mobile);
  await expect
    .poll(() => panel.evaluate((node) => node.scrollHeight - node.clientHeight))
    .toBeGreaterThan(1);
  await expect(panel).toHaveCSS('overscroll-behavior-y', 'contain');
  const scrollMore = card.getByRole('button', { name: '다음 대상 보기' });
  await scrollMore.focus();
  const toTop = card.getByRole('button', { name: '맨 위로' });
  // Where it comes to rest: at the end the same button turns into the way back up, and one
  // more Enter on the way there would take it.
  const rest = () =>
    panel.evaluate(async (node) => {
      for (let still = 0, top = -1; still < 10; still += 1) {
        await new Promise(requestAnimationFrame);
        if (node.scrollTop !== top) still = 0;
        top = node.scrollTop;
      }
      return node.scrollTop;
    });
  for (let i = 0; i < 6 && !(await toTop.count()); i++) {
    const previous = await rest();
    await page.keyboard.press('Enter');
    await expect.poll(rest).toBeGreaterThan(previous);
  }
  await expect(card.getByRole('button', { name: '맨 위로' })).toBeFocused();
  await expect(panel.getByRole('listitem').last()).toBeInViewport({ ratio: 1 });
  await page.keyboard.press('Enter');
  await expect(scrollMore).toBeFocused();
  await expect.poll(() => panel.evaluate((node) => node.scrollTop)).toBe(0);
  await expectChoiceThreadScroll(page, card, mobile);

  // The same review becomes nonoverflowing again without changing its active tab.
  await page.setViewportSize(desktop);
  await scrollConversation();
  await page.screenshot({ path: info.outputPath('three-item-review-scroll.png') });
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test('six English query targets are reachable from the overflowing review', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('knoria.language', 'en'));
  await page.setViewportSize({ width: 1440, height: 960 });
  const { card, writes } = await openScopeReview(page, [
    'Revenue by channel last month',
    'Orders by channel last month',
    'Buyers by channel last month',
    'Average order amount by channel last month',
    'Returns by reason last month',
    'Visitors by device last month',
  ]);
  await card.getByRole('tab', { name: 'Review', exact: true }).click();
  const panel = card.getByRole('tabpanel');
  const targets = panel.getByRole('button');
  await expect(targets).toHaveCount(6);
  const more = card.getByRole('button', { name: 'More targets' });
  await expect(more).toBeVisible();
  await panel.focus();
  for (let i = 0; i < 6; i++) {
    await page.keyboard.press('Tab');
    await expect(targets.nth(i)).toBeFocused();
  }
  await expect(targets.last()).toBeInViewport({ ratio: 1 });
  await expect(card.getByRole('button', { name: 'Back to top' })).toBeVisible();
  expect(writes).toEqual([]);
});
