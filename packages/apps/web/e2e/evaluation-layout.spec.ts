import { knowledgeDeck } from './conversation-navigation';
import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

for (const width of [1440, 390]) {
  test(`evaluation stays the same size while loading and switching tabs at ${width}px`, async ({
    page,
    request,
  }) => {
    const name = 'e2e evaluation layout';
    const made = await request.post('/api/projects', { data: { name } });
    const projectId = (await made.json()).id;
    let releaseCases!: () => void;
    let releaseRuns!: () => void;
    const casesReady = new Promise<void>((resolve) => {
      releaseCases = resolve;
    });
    const runsReady = new Promise<void>((resolve) => {
      releaseRuns = resolve;
    });
    try {
      await showcase(page, projectId);
      await page.route(`**/api/projects/${projectId}/evaluations/cases**`, async (route) => {
        await casesReady;
        await route.fulfill({ json: { cases: [], total: 0 } });
      });
      await page.route(`**/api/projects/${projectId}/evaluations/runs`, async (route) => {
        await runsReady;
        await route.fulfill({ json: { runs: [] } });
      });
      await page.route(`**/api/projects/${projectId}/evaluations/imports`, (route) =>
        route.fulfill({ json: { sessions: [] } }),
      );
      await page.setViewportSize({ width, height: 900 });
      await page.goto(`/projects/${projectId}`);
      // The deck lives in the conversation sidebar (its drawer on a narrow screen).
      await knowledgeDeck(page);
      await page.getByRole('button', { name: '지식 그래프 보기', exact: true }).click();
      await page
        .getByRole('dialog', { name: '지식 그래프', exact: true })
        .getByRole('button', { name: '지식 평가', exact: true })
        .click();
      const dialog = page.getByRole('dialog', { name: '지식 평가', exact: true });
      const loading = dialog.locator('.evaluation-loading');
      await expect(loading).toBeVisible();
      const original = await dialog.boundingBox();
      releaseCases();
      await expect(dialog.getByText('첫 기준 질문을 남겨 보세요')).toBeVisible();
      expect(await dialog.boundingBox()).toEqual(original);
      await dialog.getByRole('button', { name: '평가 실행', exact: true }).click();
      await expect(loading).toBeVisible();
      expect(await dialog.boundingBox()).toEqual(original);
      releaseRuns();
      await expect(dialog.getByText('아직 평가한 기록이 없습니다.')).toBeVisible();
      expect(await dialog.boundingBox()).toEqual(original);
      await dialog.getByRole('button', { name: '파일·대화로 등록', exact: true }).click();
      await expect(dialog.locator('.evaluation-registration')).toBeVisible();
      expect(await dialog.boundingBox()).toEqual(original);
      expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
      expect(await dialog.evaluate((el) => el.scrollHeight <= el.clientHeight + 1)).toBe(true);
      await page.screenshot({ path: `../../../docs/local/ui-review/evaluation-tabs-${width}.png` });
    } finally {
      releaseCases();
      releaseRuns();
      expect(
        (await request.delete(`/api/projects/${projectId}`, { data: { confirm: name } })).ok(),
      ).toBe(true);
    }
  });
}
