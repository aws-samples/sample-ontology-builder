import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';
import { showcase } from './showcase';

// The project's knowledge deck in a browser, over the made-up shop: pulled out a step at
// a time from the keyboard alone, the same with less motion, and read by axe.

const NAME = 'e2e deck';
let id = '';
test.beforeEach(async ({ page, request }) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  id = (await made.json()).id;
  await showcase(page, id);
});
test.afterEach(async ({ request }) => {
  const gone = await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
  expect(gone.ok()).toBe(true);
});

const knowledgeCard = (page: Page) => page.getByRole('button', { name: '지식', exact: true });

/** Tab until the focus is on `target`, as a keyboard user would. */
async function tabTo(page: Page, target: ReturnType<Page['getByRole']>) {
  for (let i = 0; i < 40; i++) {
    if (await target.evaluate((el) => el === document.activeElement)) return;
    await page.keyboard.press('Tab');
  }
  throw new Error('never reached by Tab');
}

test('the deck is drilled into from the keyboard alone, one step back at a time', async ({
  page,
}) => {
  await page.goto(`/projects/${id}`);
  await tabTo(page, knowledgeCard(page));
  await page.keyboard.press('Enter');

  const popover = page.getByRole('dialog', { name: '지식' });
  await expect(popover).toBeFocused();
  await tabTo(page, popover.getByRole('button', { name: /Customer/ }));
  await page.keyboard.press('Enter');

  const panel = page.getByRole('dialog', { name: 'Customer' });
  await expect(panel).toBeFocused();
  await expect(
    panel.getByRole('list', { name: '이 개념이 기록된 곳' }).getByRole('listitem'),
  ).toHaveCount(3);
  // Tab stays in the panel.
  for (let i = 0; i < 6; i++) await page.keyboard.press('Tab');
  await expect(panel.locator(':focus')).toHaveCount(1);

  await page.keyboard.press('Escape');
  await expect(panel).toHaveCount(0);
  await expect(popover.getByRole('button', { name: /Customer/ })).toBeFocused();

  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(knowledgeCard(page)).toBeFocused();
});

test('with less motion the steps are the same, nothing flows, and the backdrop is still', async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto(`/projects/${id}`);
  await knowledgeCard(page).click();
  await page
    .getByRole('dialog', { name: '지식' })
    .getByRole('button', { name: /Customer/ })
    .click();
  const panel = page.getByRole('dialog', { name: 'Customer' });
  await expect(panel).toBeVisible();
  await expect(panel.locator('.link-web-bead').first()).toBeHidden();
  // A still frame: the backdrop is not redrawn.
  const frames = await page.evaluate(
    () =>
      new Promise<number>((done) => {
        const canvas = document.querySelector<HTMLCanvasElement>('.aurora-field')!;
        const before = canvas.toDataURL();
        setTimeout(() => done(canvas.toDataURL() === before ? 0 : 1), 600);
      }),
  );
  expect(frames).toBe(0);
  await page.keyboard.press('Escape');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('axe finds nothing serious on the deck, its popover or its panel', async ({ page }) => {
  await page.goto(`/projects/${id}`);
  const scan = async () =>
    (await new AxeBuilder({ page }).include('.knowledge-deck, .drill-layer').analyze()).violations
      .filter((v) => v.impact === 'serious' || v.impact === 'critical')
      .map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`);
  await expect(knowledgeCard(page)).toBeVisible();
  expect(await scan()).toEqual([]);
  await knowledgeCard(page).click();
  await expect(page.getByRole('dialog', { name: '지식' })).toBeVisible();
  expect(await scan()).toEqual([]);
  await page
    .getByRole('dialog', { name: '지식' })
    .getByRole('button', { name: /Customer/ })
    .click();
  await expect(page.getByRole('dialog', { name: 'Customer' })).toBeVisible();
  await page.waitForTimeout(600);
  expect(await scan()).toEqual([]);
});

test('the open conversation and what is being written survive leaving the page and coming back', async ({
  page,
}) => {
  await page.goto(`/projects/${id}`);
  await page.getByRole('button', { name: /대화 이력/ }).click();
  await page.getByRole('menuitem').first().click();
  await expect(page).toHaveURL(/conversation=c1/);
  // Written once the conversation is open: a draft belongs to the conversation it is written in.
  await expect(page.getByRole('article', { name: /Revenue by channel/ })).toBeVisible();
  const box = page.getByLabel('질문', { exact: true });
  await box.fill('and by region?');
  // Kept once written (a sign-in begun again comes a while after, never mid-keystroke).
  await expect
    .poll(() => page.evaluate((key) => sessionStorage.getItem(key), `knoria-draft:${id}:c1`))
    .toBe('and by region?');
  // As a sign-in begun again does: away from the page, then back to its address.
  const address = page.url();
  await page.goto('about:blank');
  await page.goto(address);
  await expect(page.getByRole('article', { name: /Revenue by channel/ })).toBeVisible();
  await expect(page.getByLabel('질문', { exact: true })).toHaveValue('and by region?');
});
