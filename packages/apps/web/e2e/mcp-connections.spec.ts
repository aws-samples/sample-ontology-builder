import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

test('the way to the connections stands apart from the text above it', async ({ page }) => {
  const name = 'Connect dialog';
  const { id } = await (await page.request.post('/api/projects', { data: { name } })).json();
  try {
    await showcase(page, id);
    await page.goto(`/projects/${id}`);
    await page.getByRole('button', { name: /^계정:/ }).click();
    await page.getByRole('button', { name: '앱에 연결' }).click();
    const dialog = page.getByRole('dialog');
    const text = dialog.getByRole('tabpanel');
    const link = dialog.getByRole('link', { name: '내 앱 연결 관리' });
    const [above, below] = [(await text.boundingBox())!, (await link.boundingBox())!];
    expect(below.y - (above.y + above.height)).toBeGreaterThanOrEqual(12);
    const color = (at: typeof link) => at.evaluate((el) => getComputedStyle(el).color);
    expect(await color(link)).not.toBe(await color(text));
  } finally {
    await page.request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});

for (const width of [1440, 390]) {
  test(`connections are managed without an active project at ${width}px`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const at = new Date().toISOString(),
      expires = new Date(Date.now() + 86400000).toISOString();
    let rows = [
      {
        id: 'one',
        client_id: 'same-app',
        client_source: 'dcr',
        client_name: 'Claude',
        mode: 'selected',
        projects: [{ id: 'p1', name: 'Alpha' }],
        created_at: at,
        expires_at: expires,
        status: 'active',
      },
      {
        id: 'two',
        client_id: 'same-app',
        client_source: 'dcr',
        client_name: 'Claude · second device',
        mode: 'all',
        projects: [],
        created_at: at,
        expires_at: expires,
        status: 'active',
      },
    ];
    const removed: string[] = [];
    await page.route('**/api/me/mcp-connections**', (route) => {
      if (route.request().method() === 'DELETE') {
        const path = new URL(route.request().url()).pathname;
        removed.push(path);
        if (path.endsWith('/mcp-connections')) rows = [];
        else rows = rows.filter((row) => !path.endsWith(`/${row.id}`));
        return route.fulfill({ status: 204 });
      }
      return route.fulfill({ json: { connections: rows, count: rows.length, limit: 50 } });
    });
    await page.goto('/connections');
    await expect(page.getByRole('heading', { name: '내 앱 연결 관리' })).toBeVisible();
    // The card keeps its distance from both edges of the window.
    const card = (await page.locator('.mcp-connections-page').boundingBox())!;
    expect(card.x).toBeGreaterThanOrEqual(16);
    expect(card.x + card.width).toBeLessThanOrEqual(width - 16);
    await expect(page.getByText('2/50')).toBeVisible();
    await expect(page.getByText('확인되지 않은 앱', { exact: true })).toHaveCount(2);
    await expect(page.getByText('전체 프로젝트', { exact: true })).toBeVisible();
    await page.screenshot({ path: info.outputPath('connections.png'), animations: 'disabled' });
    await page.getByRole('button', { name: 'Alpha 연결 철회', exact: true }).click();
    expect(removed).toEqual([]);
    await page
      .getByRole('group', { name: 'Alpha 연결 철회 확인' })
      .getByRole('button', { name: '철회', exact: true })
      .click();
    await expect(page.getByText('1/50')).toBeVisible();
    expect(removed).toEqual(['/api/me/mcp-connections/one']);
    await expect(page.getByText('Claude · second device')).toBeVisible();
    await page.getByRole('button', { name: '모든 연결 철회', exact: true }).click();
    await page
      .getByRole('group', { name: '모든 연결 철회' })
      .getByRole('button', { name: '철회', exact: true })
      .click();
    await expect(page.getByText('아직 연결한 앱이 없습니다.')).toBeVisible();
    expect(removed.at(-1)).toBe('/api/me/mcp-connections');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
  });
}
