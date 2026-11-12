import { openKnowledgeReview } from './conversation-navigation';
import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';
import {
  showcase,
  showcaseSnapshot,
  knowledgePage,
  metricDecision,
  routeDecisions,
} from './showcase';

// Only synthetic knowledge. The app/API are local; no warehouse or model is invoked.
const NAME = 'e2e knowledge review';
let projectId = '';
test.beforeEach(async ({ page, request }) => {
  const made = await request.post('/api/projects', { data: { name: NAME } });
  projectId = (await made.json()).id;
  await showcase(page, projectId);
});
test.afterEach(async ({ request }) => {
  expect(
    (await request.delete(`/api/projects/${projectId}`, { data: { confirm: NAME } })).ok(),
  ).toBe(true);
});

test('187 proposals are navigable as decisions, with a single readable detail and a contextual model', async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 1440, height: 1050 });
  const base = showcaseSnapshot.metrics.find((m) => m.id === 'shop.sessions:visitors')!;
  const metrics = Array.from({ length: 187 }, (_, i) => ({
    ...base,
    id: `shop.sessions:metric_${i}`,
    name: `metric_${i}`,
    label: `방문 사용자 ${String(i + 1).padStart(3, '0')}`,
    description: '방문한 사용자를 사용자 ID 기준으로 한 번씩 셉니다.',
    proposed: {
      ...base,
      label: `방문 기록 ${String(i + 1).padStart(3, '0')}`,
      description: '방문 이벤트의 행 수를 셉니다.',
      target_column: 'id',
      aggregation: 'count',
    },
  }));
  await page.route(`**/api/projects/${projectId}/knowledge/pages`, (route) =>
    route.fulfill(
      knowledgePage({
        json: {
          version: {
            version: 12,
            status: 'active',
            applied: 'approved',
            created_at: '2026-10-09T00:00:00Z',
            tables: 5,
            valid_metrics: 187,
          },
          snapshot: { ...showcaseSnapshot, project_id: projectId, metrics },
        },
      }),
    ),
  );
  // Each a changed calculation of a metric in use: 187 decisions, as the API counts them.
  await routeDecisions(page, projectId, metrics.map(metricDecision));
  await page.goto(`/projects/${projectId}`);
  const inbox = await openKnowledgeReview(page);
  await expect(inbox.getByText('독립 결정 187건')).toBeVisible();
  // One decision's review opens in the workspace, on that decision alone.
  await inbox
    .getByRole('article')
    .first()
    .getByRole('button', { name: '변경 내용과 영향 검토' })
    .click();
  const back = inbox.getByRole('button', { name: '판단 목록으로' });
  await expect(back).toBeFocused();
  await expect(inbox.locator('.decision-detail li.proposal')).toHaveCount(1);
  // All the analysis's proposals together, from the workspace's tools.
  await back.click();
  await inbox.locator('summary').filter({ hasText: '검토 도구' }).click();
  await inbox.getByRole('button', { name: /^분석이 제안한 변경/ }).click();
  const dialog = inbox.locator('.review-workspace-detail');
  await expect(dialog).toBeVisible();
  // One group of all 187, read 25 more at a time (0fc38277: no pages).
  const items = dialog.getByRole('button', { name: /^방문 사용자 \d+ 검토$/ });
  await expect(items).toHaveCount(25);
  await expect(dialog.locator('.decision-detail li.proposal')).toHaveCount(1);
  await expect(
    dialog.getByText('무엇을 하나로 세는지가 달라집니다.', { exact: false }),
  ).toBeVisible();
  await expect(dialog.getByText('검토할 항목 187건')).toBeVisible();
  await dialog.getByRole('searchbox').fill('사용자 187');
  await expect(items).toHaveCount(1);
  await dialog.getByRole('searchbox').clear();
  await dialog.getByRole('button', { name: '남은 162건 더 보기', exact: true }).click();
  await expect(items).toHaveCount(50);
  await expect(
    dialog.getByRole('button', { name: '남은 137건 더 보기', exact: true }),
  ).toBeVisible();
  // Read on where it was, the 26th next: no page to return to the top of.
  await expect(items.nth(25)).toBeVisible();
  await expect(dialog.locator('.decision-detail h3')).toBeInViewport();
  await page.screenshot({ path: info.outputPath('review-desktop.png'), fullPage: true });

  await page.emulateMedia({ reducedMotion: 'reduce' });
  await dialog.getByRole('button', { name: '모형으로 연결 살펴보기' }).click();
  const model = page.getByRole('dialog', { name: '현재 지식과의 연결' });
  await expect(model.locator('canvas')).toBeVisible();
  await expect(model.getByRole('navigation')).toBeVisible();
  await page.screenshot({ path: info.outputPath('review-model.png'), fullPage: true });
  // The modes are named by an icon and their words since 3d252b6c4, no longer numbered.
  await model
    .getByRole('navigation', { name: '모형 보기 방식' })
    .getByRole('button', { name: '개념 분해', exact: true })
    .click();
  const layerButtons = model.locator('.diorama-label-layer');
  const layers = await layerButtons.count();
  expect(layers).toBeGreaterThan(0);
  const layerName = await layerButtons.first().locator('span').textContent();
  await layerButtons.first().click();
  await expect(model.locator('.diorama-caption h3')).toHaveText(layerName!);
  await expect(layerButtons).toHaveCount(0);
  await expect(model.getByRole('button', { name: '전체 층으로' })).toBeFocused();
  await page.screenshot({ path: info.outputPath('review-model-layer.png'), fullPage: true });
  await model.getByRole('button', { name: '전체 층으로' }).click();
  await expect(layerButtons).toHaveCount(layers);
  await expect(layerButtons.first()).toBeFocused();
  const path = await model.locator('.diorama-leaders path').first().getAttribute('d');
  const corner = /^M ([\d.-]+) ([\d.-]+)/.exec(path!)!;
  await model.locator('canvas').click({
    position: { x: Number(corner[1]) - 8, y: Number(corner[2]) - 8 },
  });
  await expect(model.getByRole('button', { name: '전체 층으로' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(model).toBeVisible();
  await expect(layerButtons).toHaveCount(layers);
  await expect(model.getByRole('button', { name: '전체 층으로' })).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(model).not.toBeVisible();
  await expect(dialog).toBeVisible();

  await page.setViewportSize({ width: 390, height: 844 });
  await dialog.getByRole('button', { name: '방문 사용자 026 검토', exact: true }).click();
  await expect(dialog.locator('.decision-detail h3')).toBeInViewport();
  await expect(dialog).toBeVisible();
  expect(await dialog.evaluate((e) => e.scrollWidth <= e.clientWidth + 2)).toBe(true);
  await page.screenshot({ path: info.outputPath('review-mobile.png') });
  const violations = (
    await new AxeBuilder({ page }).include('.knowledge-review-dialog').analyze()
  ).violations
    .filter((v) => v.impact === 'serious' || v.impact === 'critical')
    .map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`);
  expect(violations).toEqual([]);
});

test('a reference question can be saved, selected and evaluated with a visible outcome', async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const runs: unknown[] = [];
  let captured: Record<string, unknown> = {};
  await page.route(`**/api/projects/${projectId}/evaluations/runs`, async (route) => {
    if (route.request().method() === 'POST') {
      captured = route.request().postDataJSON();
      const summary = {
        id: 'example-run',
        status: 'completed',
        created_at: '2026-10-09T01:00:00Z',
        base_version: 12,
        cases: 1,
        completed: 1,
        passed: 1,
        failed: 0,
        unverified: 0,
        compare: true,
        improved: 1,
        regressed: 0,
        billed_bytes: 0,
      };
      runs.push(summary);
      return route.fulfill({ json: summary });
    }
    return route.fulfill({ json: { runs } });
  });
  await page.route(`**/api/projects/${projectId}/evaluations/runs/example-run`, async (route) => {
    const caseId = (captured.case_ids as string[])[0];
    return route.fulfill({
      json: {
        id: 'example-run',
        status: 'completed',
        base_version: 12,
        today: '2026-10-09',
        compare: true,
        cases: [
          { id: caseId, title: '결제 사용자 확인', question: '결제한 사용자는 몇 명인가요?' },
        ],
        results: [
          {
            case_id: caseId,
            revision: 1,
            title: '결제 사용자 확인',
            change: 'improved',
            before: {
              status: 'needs_clarification',
              verdict: 'failed',
              columns: [],
              rows: [],
              total_rows: 0,
              elapsed_ms: 800,
              billed_bytes: 0,
              message: '결제 사용자의 기준을 알려 주세요.',
              checks: [{ kind: 'number', required: true, verdict: 'failed', reason: '' }],
            },
            after: {
              status: 'answered',
              verdict: 'passed',
              columns: ['결제 사용자'],
              rows: [['125']],
              total_rows: 1,
              elapsed_ms: 1500,
              billed_bytes: 0,
              checks: [{ kind: 'number', required: true, verdict: 'passed', reason: '125' }],
            },
          },
        ],
      },
    });
  });
  await page.goto(`/projects/${projectId}`);
  await expect(page.getByRole('button', { name: '지식 평가', exact: true })).toHaveCount(0);
  await page.getByRole('button', { name: '지식 그래프 보기', exact: true }).click();
  const knowledge = page.getByRole('dialog', { name: '지식 그래프', exact: true });
  const actions = knowledge.locator('.knowledge-actions');
  await expect(
    actions.getByRole('button', { name: '이 버전에서 바뀐 것', exact: true }),
  ).toBeVisible();
  await expect(actions.getByRole('button', { name: '지식 평가', exact: true })).toBeVisible();
  await expect(knowledge.locator('.knowledge-summary .knowledge-evaluation-open')).toHaveCount(0);
  await knowledge.getByRole('button', { name: /^버전 고르기/ }).click();
  const versions = knowledge.getByRole('region', { name: '버전 고르기', exact: true });
  await expect(versions).toBeInViewport({ ratio: 1 });
  await expect(versions).toHaveCSS('opacity', '1');
  await page.screenshot({ path: info.outputPath('knowledge-version-combo.png') });
  await page.keyboard.press('Escape');
  await expect(knowledge).toBeVisible();
  await expect(knowledge.getByRole('region', { name: '버전 고르기', exact: true })).toHaveCount(0);
  await actions.getByRole('button', { name: '지식 평가', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: '지식 평가' });
  await expect(dialog.getByRole('searchbox')).toHaveCount(0);
  await expect(dialog.getByText('첫 기준 질문을 남겨 보세요')).toBeVisible();
  await page.screenshot({ path: info.outputPath('evaluation-empty.png') });
  await dialog.getByRole('button', { name: '첫 기준 질문 등록' }).click();
  await expect(dialog.getByLabel('질문', { exact: true })).toBeFocused();
  await dialog.getByLabel('질문', { exact: true }).fill('결제한 사용자는 몇 명인가요?');
  await expect(dialog.getByLabel('제목', { exact: true })).toBeHidden();
  await page.screenshot({ path: info.outputPath('reference-editor.png') });
  await dialog.getByRole('button', { name: /^SQL 결과/ }).click();
  await dialog
    .getByLabel('정답으로 비교할 SQL')
    .fill('SELECT count(DISTINCT customer_id) FROM shop.orders');
  await expect(dialog.getByRole('button', { name: '저장', exact: true })).toBeInViewport();
  await page.screenshot({ path: info.outputPath('reference-editor-sql.png') });
  await dialog.getByRole('button', { name: /^숫자 결과/ }).click();
  await dialog.getByLabel('기대하는 값', { exact: true }).fill('125');
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await dialog.evaluate((e) => e.scrollWidth <= e.clientWidth + 2)).toBe(true);
  await expect(dialog.getByRole('button', { name: '저장', exact: true })).toBeInViewport();
  await dialog.getByLabel('기대하는 값', { exact: true }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath('reference-editor-mobile.png') });
  const formViolations = (
    await new AxeBuilder({ page }).include('.evaluation-dialog').analyze()
  ).violations
    .filter((v) => v.impact === 'serious' || v.impact === 'critical')
    .map((v) => v.id);
  expect(formViolations).toEqual([]);
  await page.setViewportSize({ width: 1440, height: 1000 });
  await expect(dialog.getByLabel('기대하는 값', { exact: true })).toHaveValue('125');
  await dialog.getByRole('button', { name: '저장', exact: true }).click();
  await expect(dialog.getByText('결제한 사용자는 몇 명인가요?', { exact: true })).toBeVisible();
  const searchLayout = await dialog.locator('.evaluation-search').evaluate((el) => {
    const input = el.querySelector('input')!;
    const icon = el.querySelector('svg')!;
    const a = input.getBoundingClientRect(),
      b = icon.getBoundingClientRect();
    return {
      aligned: Math.abs(a.y + a.height / 2 - b.y - b.height / 2) < 2,
      border: getComputedStyle(input).borderTopWidth,
    };
  });
  expect(searchLayout).toEqual({ aligned: true, border: '0px' });
  await page.screenshot({ path: info.outputPath('evaluation-list.png') });
  await dialog.getByLabel('변경 전후 비교', { exact: true }).check();
  await dialog.getByRole('button', { name: '선택한 질문 평가' }).click();
  await expect(dialog.getByRole('region', { name: '결과' })).toBeVisible();
  expect(captured.case_revisions).toEqual({ [(captured.case_ids as string[])[0]]: 1 });
  await page.screenshot({ path: info.outputPath('evaluation-results.png'), fullPage: true });
});
