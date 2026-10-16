import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

for (const width of [1440, 390]) {
  test(`a table sample runs edited SQL and keeps results inside its dialog at ${width}px`, async ({
    page,
    request,
  }) => {
    const name = 'e2e table sample';
    const made = await request.post('/api/projects', { data: { name } });
    const { id } = await made.json();
    const sent: { database: string; table: string; sql: string }[] = [];
    try {
      await showcase(page, id);
      await page.route(`**/api/projects/${id}/sources/s1/sample`, (route) => {
        const body = route.request().postDataJSON();
        sent.push(body);
        return route.fulfill({
          json: {
            sql: body.sql,
            columns: ['id', 'name', 'amount'],
            rows: Array.from({ length: 100 }, (_, i) => [
              String(i),
              `Sample ${i}`,
              i ? '123.50' : null,
            ]),
            types: ['bigint', 'varchar', 'decimal(18,2)'],
            scanned_bytes: 2048,
            billing_known: true,
            elapsed_ms: 180,
            truncated: true,
          },
        });
      });
      await page.setViewportSize({ width, height: 900 });
      await page.goto(`/projects/${id}?open=databases`);
      await page.getByRole('button', { name: '분석·지식 보기' }).click();
      await page.getByRole('tab', { name: '테이블', exact: true }).click();
      const sampleButton = page.getByRole('button', { name: '샘플 SQL 실행' });
      const askButton = page.getByRole('button', { name: '이 테이블로 물어보기' });
      await expect(askButton).toBeVisible();
      expect((await sampleButton.boundingBox())!.width).toBeLessThan(220);
      expect((await sampleButton.boundingBox())!.height).toBe(
        (await askButton.boundingBox())!.height,
      );
      await expect(page.getByRole('textbox', { name: '물어볼 질문' })).toHaveCount(0);
      await askButton.click();
      const askDialog = page.getByRole('dialog', { name: '이 테이블로 물어보기' });
      await expect(askDialog.getByRole('textbox', { name: '물어볼 질문' })).toBeVisible();
      expect(await askDialog.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
      await page.screenshot({ path: `../../../docs/local/ui-review/table-ask-${width}.png` });
      await page.keyboard.press('Escape');
      await expect(askDialog).not.toBeVisible();
      await expect(askButton).toBeFocused();
      await page.getByRole('button', { name: '샘플 SQL 실행' }).click();
      const dialog = page.getByRole('dialog', { name: /· 샘플 SQL$/ });
      expect(sent).toHaveLength(0);
      const editor = dialog.getByRole('textbox', { name: '샘플 SQL' });
      await expect(editor).toContainText('LIMIT 100');
      const sql = await editor.inputValue();
      await dialog.getByRole('button', { name: '실행', exact: true }).click();
      await expect(dialog.getByRole('table')).toBeVisible();
      await expect(dialog.getByText('앞 100행만 표시합니다.')).toBeVisible();
      expect(sent).toHaveLength(1);
      expect(sent[0].sql).toBe(sql);
      const grid = dialog.locator('.table-sample-grid');
      const before = await editor.boundingBox();
      await grid.hover();
      await page.mouse.wheel(0, 1000);
      await expect.poll(() => grid.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
      expect(await editor.boundingBox()).toEqual(before);
      expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
      await expect(dialog.getByRole('button', { name: '실행', exact: true })).toBeInViewport();
      await page.screenshot({ path: `../../../docs/local/ui-review/table-sample-${width}.png` });
    } finally {
      expect((await request.delete(`/api/projects/${id}`, { data: { confirm: name } })).ok()).toBe(
        true,
      );
    }
  });
}
