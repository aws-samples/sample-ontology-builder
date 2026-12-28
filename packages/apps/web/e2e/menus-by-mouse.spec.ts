import { expect, test } from '@playwright/test';
import { knowledgePage, showcase, showcaseSnapshot } from './showcase';

// Safari gives a pressed button no focus: it goes to whatever around the button takes it. A
// menu that closes as the focus leaves it must not close under that press. (Seen in WebKit.)
const NAME = 'e2e menus by mouse';
let id = '';

test.beforeEach(async ({ page, request }) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  id = (await made.json()).id;
  await showcase(page, id);
});
test.afterEach(async ({ request }) => {
  await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
});

test('a knowledge version is picked with the mouse as with the keys', async ({ page }) => {
  await page.route(
    (url) => url.pathname.endsWith('/knowledge/pages') && url.searchParams.has('version'),
    (route) => {
      const version = {
        version: Number(new URL(route.request().url()).searchParams.get('version')),
        status: 'published',
        created_at: '2026-09-26T02:00:00Z',
        valid_metrics: 5,
      };
      return route.fulfill(knowledgePage({ json: { version, snapshot: showcaseSnapshot } }));
    },
  );
  await page.goto(`/projects/${id}?open=knowledge`);
  const knowledge = page.getByRole('dialog', { name: '지식 그래프', exact: true });
  const trigger = knowledge.getByRole('button', { name: /^버전 고르기/ });
  const versions = knowledge.getByRole('region', { name: '버전 고르기', exact: true });
  const newest = await trigger.innerText();

  await trigger.click();
  await versions.getByRole('listitem').nth(1).getByRole('button').click();
  await expect(versions).toHaveCount(0);
  await expect(trigger).not.toHaveText(newest);

  // A second press on the control closes what the first opened.
  await trigger.click();
  await expect(versions).toBeVisible();
  await trigger.click();
  await expect(versions).toHaveCount(0);

  await trigger.press('Enter');
  await expect(versions.locator('[aria-current="true"]')).toBeFocused();
  await page.keyboard.press('Home');
  await page.keyboard.press('Enter');
  await expect(versions).toHaveCount(0);
  await expect(trigger).toHaveText(newest);

  // Pressed elsewhere in the window, it closes.
  await trigger.click();
  await knowledge.getByRole('heading', { name: '지식 그래프' }).click();
  await expect(versions).toHaveCount(0);
});

test('the list of versions keeps its edges on a phone', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/projects/${id}?open=knowledge`);
  const knowledge = page.getByRole('dialog', { name: '지식 그래프', exact: true });
  await knowledge.getByRole('button', { name: /^버전 고르기/ }).click();
  // Inside what scrolls around it, which would cut off its border and its rows' room.
  const list = (await knowledge.locator('.history-panel').boundingBox())!;
  const around = (await knowledge.locator('.knowledge-view').boundingBox())!;
  expect(list.x).toBeGreaterThanOrEqual(around.x);
  expect(list.x + list.width).toBeLessThanOrEqual(around.x + around.width);
  expect(list.y + list.height).toBeLessThanOrEqual(around.y + around.height);
});

test('the account menu stays while its choices are pressed, and closes when left', async ({
  page,
}) => {
  await page.goto('/');
  const avatar = page.getByRole('button', { name: /^계정:/ });
  const menu = page.locator('.account-popover');
  const light = menu.getByRole('button', { name: '라이트', exact: true });

  await avatar.click();
  // Opaque: it lies over the page's title, and nothing blurs that behind it.
  await expect(menu).toHaveCSS('background-color', /^rgb\(/);
  await light.click();
  await expect(light).toHaveAttribute('aria-pressed', 'true');
  await avatar.click();
  await expect(menu).toHaveCount(0);

  await avatar.click();
  await page.getByRole('heading', { level: 1 }).click();
  await expect(menu).toHaveCount(0);

  await avatar.click();
  await menu.getByRole('link').click();
  await expect(page).toHaveURL(/\/connections/);
});

for (const language of ['ko', 'en', 'ja'])
  test(`in ${language} the theme's words in the account menu are not broken`, async ({ page }) => {
    await page.addInitScript((value) => localStorage.setItem('knoria.language', value), language);
    await page.goto('/');
    await page.locator('.account-menu .avatar').click();
    const words = page.locator(
      '.account-popover .theme-choices :is(.theme-choices > span, button)',
    );
    await expect(words).toHaveCount(4);
    const lines = await words.evaluateAll((all) =>
      all.map((word) => {
        const range = document.createRange();
        range.selectNodeContents(word);
        return new Set([...range.getClientRects()].map((r) => Math.round(r.top))).size;
      }),
    );
    expect(lines).toEqual([1, 1, 1, 1]);
  });

test('the language is changed in the menu of the drawer on a phone', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/projects/${id}`);
  await page.getByRole('button', { name: '사이드바 열기' }).click();
  await page.getByRole('button', { name: /^계정:/ }).click();
  await page.getByRole('button', { name: '언어', exact: true }).click();
  await page.getByRole('button', { name: 'English', exact: true }).click();
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');
});
