import { openKnowledgeReview } from './conversation-navigation';
import { expect, test } from '@playwright/test';
import { routeDecisions, showcase } from './showcase';

for (const count of [1, 6]) {
  test(`priority summary opens all ${count} decisions in a popup of one size that fits the window`, async ({
    page,
    request,
  }) => {
    const name = `Decision popup ${count}`;
    const { id } = await (await request.post('/api/projects', { data: { name } })).json();
    try {
      await page.setViewportSize({ width: 1440, height: 1000 });
      await showcase(page, id, { review: true });
      await routeDecisions(
        page,
        id,
        Array.from({ length: count }, (_, index) => ({
          id: `choice-${index}`,
          title: `Decision ${index + 1}`,
          reason: 'Compare the available source criteria.',
          members: [],
          kind: 'proposals',
          priority: 1,
        })),
      );
      await page.goto(`/projects/${id}`);
      // The deck names no decision itself: they are listed in the review workspace.
      await expect(
        page.locator('.knowledge-deck').getByText('Decision 1', { exact: true }),
      ).toHaveCount(0);
      const dialog = await openKnowledgeReview(page);
      await expect(dialog.getByText(`결정할 항목 ${count}건`)).toBeVisible();
      const list = dialog.getByRole('navigation', { name: '결정 목록' });
      await expect(list.getByRole('button')).toHaveCount(count);
      await list.getByRole('button').last().click();
      await expect(dialog.getByRole('article').getByRole('heading')).toHaveText(
        `Decision ${count}`,
      );
      // One size whatever the count (knowledge-review-workspace.css: 880px, less in a
      // shorter window): the list and the open decision scroll inside it, the dialog never
      // grows or jumps.
      expect((await dialog.boundingBox())!.height).toBe(880);
      await page.setViewportSize({ width: 1440, height: 700 });
      expect((await dialog.boundingBox())!.height).toBe(700 - 40);
      await page.setViewportSize({ width: 1440, height: 1000 });
      await page.screenshot({ path: `/tmp/knoria-decisions-${count}.png` });
      await page.setViewportSize({ width: 390, height: 844 });
      await expect(dialog.getByRole('button', { name: '변경 내용과 영향 검토' })).toBeVisible();
      expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
    } finally {
      await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
    }
  });
}

test('a short desktop window keeps the whole deck reachable and the conversation in place', async ({
  page,
  request,
}) => {
  const name = 'Page-scrolling deck';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  try {
    // A window too short for the sidebar's deck and history together.
    await page.setViewportSize({ width: 1440, height: 480 });
    await showcase(page, id, { review: true });
    await page.goto(`/projects/${id}`);
    // The deck sits in the conversation sidebar; its last card, the
    // sources, is reached by scrolling the sidebar, never the page.
    const deck = page.locator('.knowledge-deck');
    const last = deck.getByRole('button', { name: '소스 보기', exact: true });
    await expect(deck.getByRole('button', { name: '지식 검토함', exact: true })).toBeVisible();
    await last.scrollIntoViewIfNeeded();
    await expect(last).toBeInViewport();
    expect(await page.evaluate(() => scrollY)).toBe(0);
    expect(
      await page.evaluate(() => document.documentElement.scrollHeight - innerHeight),
    ).toBeLessThanOrEqual(1);
    await expect(page.getByRole('textbox', { name: '질문', exact: true })).toBeInViewport();
    await page.screenshot({ path: '/tmp/knoria-deck-page-scroll.png' });
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});

for (const [width, height] of [
  [768, 900],
  [390, 640],
])
  test(`at ${width}px the open decision has all the room the list leaves`, async ({
    page,
    request,
  }) => {
    const name = `Decision room ${width}`;
    const { id } = await (await request.post('/api/projects', { data: { name } })).json();
    try {
      await page.setViewportSize({ width, height });
      await showcase(page, id, { review: true });
      await page.goto(`/projects/${id}`);
      const dialog = await openKnowledgeReview(page);
      await dialog
        .getByRole('navigation', { name: '결정 목록' })
        .getByRole('button')
        .first()
        .click();
      const detail = (await dialog
        .locator('.decision-inbox-workspace > :last-child')
        .boundingBox())!;
      const whole = (await dialog.locator('.decision-inbox-workspace').boundingBox())!;
      expect(whole.x + whole.width - (detail.x + detail.width)).toBeLessThanOrEqual(2);
      expect(whole.y + whole.height - (detail.y + detail.height)).toBeLessThanOrEqual(2);
    } finally {
      await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
    }
  });

test('on a phone the button that puts a proposal off stands clear of the question below it', async ({
  page,
  request,
}) => {
  const name = 'Proposal head on a phone';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  try {
    await page.setViewportSize({ width: 390, height: 844 });
    await showcase(page, id, { review: true });
    await page.goto(`/projects/${id}`);
    const inbox = await openKnowledgeReview(page);
    await inbox.getByRole('button', { name: /^Reason: 제외할 범위/ }).click();
    await inbox.getByRole('article').getByRole('button', { name: '변경 내용과 영향 검토' }).click();
    const later = (await inbox.getByRole('button', { name: '나중에 검토' }).boundingBox())!;
    const question = (await inbox.locator('.decision-meaning').boundingBox())!;
    expect(question.y - (later.y + later.height)).toBeGreaterThanOrEqual(8);
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});
