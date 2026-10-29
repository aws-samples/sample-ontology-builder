import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

test('icon history and answer process dialogs stay readable on desktop and mobile', async ({
  page,
  request,
}) => {
  const name = 'History and process dialogs';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  try {
    await showcase(page, id);
    await page.route(`**/api/projects/${id}/chat/conversations`, (route) =>
      route.fulfill({
        json: {
          conversations: Array.from({ length: 35 }, (_, i) => ({
            id: `c${i + 1}`,
            title: i === 0 ? '최근 매출 분석' : `고객 활동 분석 ${i}`,
            created_at: '',
            updated_at: '2026-10-28T10:00:00Z',
          })),
        },
      }),
    );
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto(`/projects/${id}?conversation=c1`);
    const icon = page.getByRole('button', { name: '대화 이력', exact: true });
    await expect(icon).toHaveText('');
    await icon.click();
    const history = page.getByRole('dialog', { name: '대화 이력' });
    await expect(history).toBeVisible();
    await expect(
      history.locator('.conversation-history-item').filter({ hasText: '최근 매출 분석' }),
    ).toHaveAttribute('aria-current', 'true');
    const list = history.locator('.conversation-history-list');
    await list.hover();
    await page.mouse.wheel(0, 700);
    await expect.poll(() => list.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
    expect(await list.evaluate((el) => getComputedStyle(el, '::-webkit-scrollbar').width)).toBe(
      '10px',
    );
    await history.getByRole('searchbox').fill('최근');
    await expect(history.getByRole('listitem')).toHaveCount(1);
    await page.screenshot({ path: '/tmp/knoria-history-popup.png', animations: 'disabled' });
    await page.keyboard.press('Escape');
    await expect(history).toBeHidden();
    await expect(icon).toBeFocused();
    await page.locator('.answer-evidence > button').first().click();
    const process = page.getByRole('dialog', { name: '이 답을 만든 과정' });
    const stages = process.locator('.process-step');
    await expect(stages.nth(0)).toHaveAttribute('open', '');
    await expect(stages.nth(2)).not.toHaveAttribute('open');
    await page.screenshot({ path: '/tmp/knoria-answer-process.png', animations: 'disabled' });
    await stages.nth(2).locator('summary').click();
    await expect(stages.nth(2).locator('pre')).toBeVisible();
    const overview = process.locator('.evidence-overview');
    const overviewBefore = await overview.boundingBox();
    const steps = process.getByRole('list', { name: '답변 처리 단계' });
    await steps.hover();
    await page.mouse.wheel(0, 600);
    await expect.poll(() => steps.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
    expect(await overview.boundingBox()).toEqual(overviewBefore);
    expect(await steps.evaluate((el) => getComputedStyle(el, '::-webkit-scrollbar').width)).toBe(
      '10px',
    );
    await expect(process.getByRole('button', { name: '닫기', exact: true })).toBeInViewport();
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await process.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    await expect(overview).toBeInViewport();
    expect(await steps.evaluate((el) => el.clientHeight)).toBeGreaterThan(100);
    await page.screenshot({
      path: '/tmp/knoria-answer-process-mobile.png',
      animations: 'disabled',
    });
    await process.getByRole('button', { name: '닫기', exact: true }).click();
    await icon.click();
    await expect(history).toBeInViewport();
    expect(await history.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    await page.screenshot({ path: '/tmp/knoria-history-popup-mobile.png', animations: 'disabled' });
    await history.getByRole('button', { name: '닫기', exact: true }).click();
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});
