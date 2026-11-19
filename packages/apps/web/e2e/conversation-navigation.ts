import { expect, type Locator, type Page } from '@playwright/test';

/** The persistent sidebar on desktop, or its equivalent drawer on a narrow screen. */
export async function conversationHistory(page: Page) {
  const sidebar = page.locator('aside.conversation-sidebar');
  await sidebar.waitFor({ state: 'attached' });
  if (await sidebar.isVisible()) return sidebar;
  const drawer = page.locator('dialog.conversation-sidebar-dialog');
  if (!(await drawer.isVisible())) await page.locator('.conversation-menu-toggle').click();
  await expect(drawer).toBeVisible();
  return drawer;
}

/** The knowledge deck, which lives in the conversation sidebar (the drawer when narrow). */
export async function knowledgeDeck(page: Page): Promise<Locator> {
  const deck = (await conversationHistory(page)).locator('.knowledge-deck');
  await expect(deck).toBeVisible();
  return deck;
}

/** Opens the knowledge review workspace from the deck; it starts on the decisions to make. */
export async function openKnowledgeReview(page: Page): Promise<Locator> {
  const deck = await knowledgeDeck(page);
  await deck.getByRole('button', { name: '지식 검토함', exact: true }).click();
  const review = page.getByRole('dialog', { name: '지식 검토함', exact: true });
  await expect(review).toBeVisible();
  return review;
}

/** The answer explorer beside the conversation (a modal dialog on a narrow screen). */
export function answerExplorer(page: Page): Locator {
  return page.locator('.answer-explorer');
}

/**
 * The deck before its first authoritative read: drawn as a quiet frame, marked busy and
 * inert, with nothing read in it (no graph, no figures, no way into the knowledge yet).
 */
export async function expectQuietDeck(deck: Locator) {
  await expect(deck).toHaveAttribute('aria-busy', 'true');
  await expect(deck.locator('canvas')).toHaveCount(0);
  const figures = await deck.locator('.deck-figure strong').allTextContents();
  expect(figures.length).toBeGreaterThan(0);
  expect(figures.every((text) => text === '···')).toBe(true);
  await expect(deck.getByRole('button', { name: '지식 그래프 보기', exact: true })).toBeDisabled();
  expect(await deck.evaluate((node) => Boolean(node.closest('[inert]')))).toBe(true);
}

/**
 * The agent's work in progress, said as a status: the polite announcement of the answer's
 * persistent progress surface (its current stage). Gone once the turn has finished.
 */
export function agentWorking(scope: Page | Locator): Locator {
  return scope.locator('.agent-workspace[data-active] .current-stage [role="status"]');
}

/** The stage the agent is on now: the one stage the in-place view shows, with its mark. */
export function agentCurrentStep(scope: Page | Locator): Locator {
  return scope.locator('.agent-workspace[data-active] .current-stage-item[data-current]');
}
