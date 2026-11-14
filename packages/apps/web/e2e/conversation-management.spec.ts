import { expect, test } from '@playwright/test';
import { conversationHistory } from './conversation-navigation';
import { agentChatOn, showcase } from './showcase';

for (const width of [1440, 390]) {
  test(`conversation names and clear history work at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const response = await page.request.post('/api/projects', {
      data: { name: 'History management' },
    });
    const { id } = await response.json();
    try {
      await showcase(page, id);
      await agentChatOn(page, id);
      let conversations = [
        { id: 'c1', title: '첫 대화', created_at: '', updated_at: '2026-09-28T10:04:00Z' },
        { id: 'c2', title: '둘째 대화', created_at: '', updated_at: '2026-09-28T10:00:00Z' },
      ];
      const deleted: string[] = [];
      let rejectSecond = true;
      await page.route(`**/api/projects/${id}/chat/conversations`, (route) =>
        route.fulfill({ json: { conversations } }),
      );
      await page.route(`**/api/projects/${id}/conversations/*`, async (route) => {
        const conversationId = route.request().url().split('/').at(-1)!;
        if (route.request().method() === 'PATCH') {
          const { title } = route.request().postDataJSON();
          conversations = conversations.map((item) =>
            item.id === conversationId ? { ...item, title } : item,
          );
          await route.fulfill({ json: conversations.find((item) => item.id === conversationId) });
        } else if (route.request().method() === 'DELETE') {
          if (conversationId === 'c2' && rejectSecond) {
            await route.fulfill({ status: 409, json: { detail: 'Still answering' } });
            return;
          }
          deleted.push(conversationId);
          conversations = conversations.filter((item) => item.id !== conversationId);
          await route.fulfill({
            json: {
              id: conversationId,
              questions_deleted: 1,
              turns_deleted: 0,
              kept: { questions: [], verified: [], references: [], knowledge_changes: [] },
            },
          });
        } else await route.fallback();
      });
      await page.goto(`/projects/${id}`);
      let sidebar = await conversationHistory(page);
      await sidebar.getByRole('button', { name: /^첫 대화(?! 더보기)/ }).click();
      sidebar = await conversationHistory(page);
      await expect(sidebar.locator('.sidebar-history-item[aria-current="true"]')).toContainText(
        '첫 대화',
      );
      await sidebar.getByRole('button', { name: '첫 대화 더보기', exact: true }).click();
      await page.screenshot({
        path: info.outputPath('history-actions.png'),
        animations: 'disabled',
      });
      await sidebar.getByRole('menuitem', { name: '첫 대화 이름 바꾸기', exact: true }).click();
      const rename = page.getByRole('dialog', { name: '이름 바꾸기', exact: true });
      await expect(rename.getByRole('textbox', { name: '대화 이름' })).toBeFocused();
      await rename.getByRole('textbox', { name: '대화 이름' }).fill('월별 매출 분석');
      await page.screenshot({
        path: info.outputPath('history-rename.png'),
        animations: 'disabled',
      });
      await rename.getByRole('button', { name: '저장', exact: true }).click();
      await expect(rename).not.toBeVisible();
      await expect(sidebar.locator('.sidebar-history-item[aria-current="true"]')).toContainText(
        '월별 매출 분석',
      );
      await page.reload();
      sidebar = await conversationHistory(page);
      await expect(sidebar.locator('.sidebar-history-item[aria-current="true"]')).toContainText(
        '월별 매출 분석',
      );
      await sidebar.getByRole('searchbox', { name: '대화 찾기' }).fill('월별');
      await sidebar.getByRole('button', { name: '대화 이력 전체 삭제' }).click();
      let clear = page.getByRole('dialog', { name: '대화 이력 전체 삭제', exact: true });
      await expect(clear).toContainText('대화 2개를 모두 삭제할까요?');
      await clear.getByRole('button', { name: '취소', exact: true }).click();
      expect(deleted).toEqual([]);
      await sidebar.getByRole('searchbox', { name: '대화 찾기' }).clear();
      await sidebar.getByRole('button', { name: '대화 이력 전체 삭제' }).click();
      clear = page.getByRole('dialog', { name: '대화 이력 전체 삭제', exact: true });
      await page.screenshot({ path: info.outputPath('history-clear.png'), animations: 'disabled' });
      await clear.getByRole('button', { name: '전체 삭제', exact: true }).click();
      await expect(clear.getByRole('alert')).toContainText('대화 1개를 삭제하지 못했습니다');
      expect(deleted).toEqual(['c1']);
      await expect(sidebar.locator('.sidebar-history-item[aria-current="true"]')).toHaveCount(0);
      rejectSecond = false;
      await clear.getByRole('button', { name: '남은 대화 다시 삭제' }).click();
      await expect(clear).not.toBeVisible();
      expect(deleted).toEqual(['c1', 'c2']);
      await expect(sidebar.getByText('질문하면 대화가 여기에 남습니다.')).toBeVisible();
      await expect(sidebar.getByRole('button', { name: '대화 이력 전체 삭제' })).toBeDisabled();
      if (width < 600) await page.keyboard.press('Escape');
      await expect(page.getByRole('textbox', { name: '질문', exact: true })).toBeEnabled();
    } finally {
      await page.request.delete(`/api/projects/${id}`, { data: { confirm: 'History management' } });
    }
  });
}
