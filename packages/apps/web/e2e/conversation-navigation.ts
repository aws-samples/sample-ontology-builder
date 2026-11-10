import { expect, type Page } from '@playwright/test';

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
