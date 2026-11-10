import { expect, test } from '@playwright/test';
import { showcase } from './showcase';
import { conversationHistory } from './conversation-navigation';

test('conversation sidebar and unified answer details work on desktop and mobile', async ({
  page,
  request,
}, info) => {
  const name = 'Conversation workspace and answer details';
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
    await page.setViewportSize({ width: 1600, height: 1000 });
    await page.goto(`/projects/${id}?conversation=c1`);
    const sidebar = await conversationHistory(page);
    await expect(
      sidebar.locator('.sidebar-history-item').filter({ hasText: '최근 매출 분석' }),
    ).toHaveAttribute('aria-current', 'true');
    await expect(page.locator('.global-header')).toHaveCount(0);
    // The rail's 288px column holds the aside with a 12px outer margin (border box 276).
    const left = (await sidebar.boundingBox())!;
    expect(left.width).toBe(276);
    const historyToggle = sidebar.getByRole('button', { name: '대화 이력', exact: true });
    await historyToggle.click();
    await expect(sidebar.locator('.sidebar-history-list')).toBeHidden();
    await expect(sidebar.getByRole('button', { name: '새 대화', exact: true })).toBeVisible();
    await historyToggle.click();
    await expect(sidebar.locator('.sidebar-history-list')).toBeVisible();
    const firstRow = sidebar.locator('.sidebar-history-item').first();
    const row = (await firstRow.boundingBox())!;
    expect(row.height).toBeLessThanOrEqual(42);
    const titleBox = (await firstRow.locator('strong').boundingBox())!;
    const dateBox = (await firstRow.locator('time').boundingBox())!;
    expect(dateBox.x).toBeGreaterThan(titleBox.x);
    expect(Math.abs(dateBox.y - titleBox.y)).toBeLessThan(8);
    await sidebar.getByRole('button', { name: '사이드바 접기', exact: true }).click();
    expect((await sidebar.boundingBox())!.width).toBe(60);
    await expect(sidebar.getByRole('link', { name: 'Knoria', exact: true })).toBeVisible();
    await sidebar.getByRole('button', { name: '사이드바 펼치기', exact: true }).click();
    expect((await sidebar.boundingBox())!.width).toBe(276);
    const middle = (await page.locator('.question-main').boundingBox())!;
    const right = (await page.locator('.knowledge-deck').boundingBox())!;
    expect(left.x + left.width).toBeLessThanOrEqual(middle.x);
    expect(middle.x + middle.width).toBeLessThanOrEqual(right.x + 10);
    await expect(page.locator('.question-composer')).toBeInViewport();
    await expect(page.locator('.answer-desk')).toHaveCount(0);
    const list = sidebar.locator('.sidebar-history-list');
    await list.hover();
    await page.mouse.wheel(0, 700);
    await expect.poll(() => list.evaluate((n) => n.scrollTop)).toBeGreaterThan(0);
    await sidebar.getByRole('searchbox').fill('최근');
    await expect(list.getByRole('listitem')).toHaveCount(1);
    await page.screenshot({
      path: info.outputPath('workspace-desktop.png'),
      animations: 'disabled',
    });

    const opener = page.locator('.answer-evidence > button').first();
    await expect(opener).toHaveText('자세히 보기');
    await expect(page.locator('.answer-actions .answer-open-desk')).toHaveCount(0);
    await opener.click();
    const details = page.getByRole('dialog', { name: '답변 자세히 보기', exact: true });
    await expect(details).toBeVisible();
    await expect(details.getByRole('tab')).toHaveText(['데이터', '이 답을 만든 과정', '근거 흐름']);
    const fixedBox = await details.boundingBox();
    await expect(details.getByRole('combobox')).toHaveCount(0);
    await expect(details.getByRole('button', { name: /CSV 받기/ })).toBeVisible();
    const downloadPromise = page.waitForEvent('download');
    await details.getByRole('button', { name: /CSV 받기/ }).click();
    expect((await downloadPromise).suggestedFilename()).toMatch(/\.csv$/);

    await details.getByRole('tab', { name: '이 답을 만든 과정', exact: true }).click();
    expect(await details.boundingBox()).toEqual(fixedBox);
    const stages = details.locator('.process-step');
    await expect(stages.first()).toHaveAttribute('open', '');
    await stages.nth(2).locator('summary').click();
    await expect(stages.nth(2).locator('pre')).toBeVisible();
    const tabsBefore = await details.locator('.answer-details-tabs').boundingBox();
    const body = details.locator('.answer-details-body');
    await body.hover();
    await page.mouse.wheel(0, 600);
    await expect.poll(() => body.evaluate((n) => n.scrollTop)).toBeGreaterThan(0);
    expect(await details.locator('.answer-details-tabs').boundingBox()).toEqual(tabsBefore);
    await expect(details.getByRole('button', { name: '닫기', exact: true })).toBeInViewport();

    await details.getByRole('tab', { name: '근거 흐름', exact: true }).click();
    await expect(details.locator('.basis-flow')).toBeVisible();
    expect(await details.boundingBox()).toEqual(fixedBox);
    await details
      .locator('.answer-details-tools')
      .getByRole('button', { name: 'SQL 보기', exact: true })
      .click();
    const sqlDialog = page.getByRole('dialog', { name: 'SQL', exact: true });
    await expect(sqlDialog.locator('.sql-view')).toContainText('SELECT');
    await expect(page.locator('dialog[open]')).toHaveCount(2);
    await page.evaluate(() =>
      Object.defineProperty(navigator, 'clipboard', {
        configurable: true,
        value: {
          writeText: async (text: string) => {
            (window as unknown as { copiedSql: string }).copiedSql = text;
          },
        },
      }),
    );
    await sqlDialog.getByRole('button', { name: 'SQL 복사', exact: true }).click();
    await expect(
      sqlDialog.getByRole('button', { name: '복사했습니다', exact: true }),
    ).toBeVisible();
    expect(
      await page.evaluate(() => (window as unknown as { copiedSql: string }).copiedSql),
    ).toContain('SELECT');
    await page.keyboard.press('Escape');
    await expect(sqlDialog).toBeHidden();
    await expect(
      details
        .locator('.answer-details-tools')
        .getByRole('button', { name: 'SQL 보기', exact: true }),
    ).toBeFocused();
    await expect(details).toBeVisible();
    await expect(details.getByRole('tab', { name: '근거 흐름', exact: true })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    expect(await details.boundingBox()).toEqual(fixedBox);
    // The flow's existing SQL entry opens the same window.
    await details.locator('.basis').getByRole('button', { name: 'SQL 보기', exact: true }).click();
    await expect(sqlDialog).toBeVisible();
    await sqlDialog.getByRole('button', { name: '닫기', exact: true }).click();
    await expect(sqlDialog).toBeHidden();

    await page.setViewportSize({ width: 390, height: 844 });
    expect(await details.evaluate((n) => n.scrollWidth <= n.clientWidth + 1)).toBe(true);
    await expect(details.getByRole('button', { name: '닫기', exact: true })).toBeInViewport();
    await page.screenshot({ path: info.outputPath('details-mobile.png'), animations: 'disabled' });
    await details.getByRole('button', { name: '닫기', exact: true }).click();
    const drawer = await conversationHistory(page);
    await expect(drawer).toBeInViewport();
    await expect(drawer.getByRole('searchbox')).toBeVisible();
    await page.screenshot({ path: info.outputPath('sidebar-mobile.png'), animations: 'disabled' });
    await page.keyboard.press('Escape');
    await expect(drawer).toBeHidden();
    await expect(page.locator('.conversation-menu-toggle')).toBeFocused();
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});
