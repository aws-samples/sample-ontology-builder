import { conversationHistory, expectQuietDeck } from './conversation-navigation';
import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

for (const first of ['history', 'review'] as const) {
  test(`authorized workspace opens while knowledge and secondary reads wait, ${first} control read first`, async ({
    page,
    request,
  }) => {
    const name = `Coordinated header ${first}`;
    const { id } = await (await request.post('/api/projects', { data: { name } })).json();
    const gate = () => {
      let release = () => {};
      const pending = new Promise<void>((resolve) => {
        release = resolve;
      });
      return { pending, release };
    };
    const core = gate();
    const secondary = gate();
    const history = gate();
    const review = gate();
    try {
      await page.setViewportSize({ width: 1440, height: 1000 });
      await page.route('**/config.json', (route) =>
        route.fulfill({ json: { auth: 'dev', realtime: false } }),
      );
      await showcase(page, id, { review: true });
      await page.route(`**/api/projects/${id}/knowledge/pages`, async (route) => {
        await core.pending;
        await route.fallback();
      });
      await page.route(`**/api/projects/${id}/**`, async (route) => {
        const path = new URL(route.request().url()).pathname;
        if (
          /(knowledge\/(decisions|versions|changes|recent)|fallthroughs|documents|document-collections|web-sources)$/.test(
            path,
          )
        )
          await secondary.pending;
        await route.fallback();
      });
      await page.route(`**/api/projects/${id}/knowledge/review/settings`, async (route) => {
        await review.pending;
        await route.fulfill({ json: { enabled: true, mode: 'review', manual_review: true } });
      });
      await page.route(`**/api/projects/${id}/chat/conversations`, async (route) => {
        await history.pending;
        await route.fulfill({
          json: {
            conversations: [
              {
                id: 'c1',
                title: '처음부터 표시할 대화 제목',
                created_at: '2026-10-01T00:00:00Z',
                updated_at: '2026-10-01T00:00:00Z',
              },
            ],
          },
        });
      });
      await page.goto(`/projects/${id}?conversation=c1`);
      const deck = page.locator('.knowledge-deck');
      const slot = page.locator('.workspace-project-controls');
      await expectQuietDeck(deck);
      await expect(page.locator('.glass-workspace')).not.toHaveAttribute('data-arriving', 'true');
      await expect(page.locator('.question-composer')).toHaveCSS('opacity', '1');
      await expect(deck).toHaveAttribute('aria-busy', 'true');
      await expect(page.locator('.global-header')).toHaveCount(0);
      // The knowledge card can settle while its supplementary reads are still pending.
      core.release();
      await expect(page.locator('.glass-workspace')).not.toHaveAttribute('data-arriving', 'true');
      await expect(page.getByLabel('질문', { exact: true })).toBeEnabled();
      await expect(deck.locator('.deck-figures')).toBeVisible();
      await expect(deck.locator('.graph-glance')).toHaveAttribute('data-laid', '');
      await expect(page.getByText('지식 요약을 불러오는 중', { exact: true })).toHaveCount(0);
      const graph = await deck.locator('.graph-glance').elementHandle();
      secondary.release();
      (first === 'history' ? history : review).release();
      if (first === 'history') {
        await expect(page.locator('.sidebar-history-item')).toHaveCount(1);
      } else {
        await expect(slot.locator('[data-header-control="review"]')).toHaveAttribute('data-ready');
      }
      (first === 'history' ? review : history).release();
      // The review inbox opens from the knowledge deck it reviews.
      await expect(deck.getByRole('button', { name: '지식 검토함', exact: true })).toBeVisible();
      await page.locator('.sidebar-account-trigger:visible').click();
      await expect(
        page.locator('.sidebar-history-item').filter({ hasText: '처음부터 표시할 대화 제목' }),
      ).toHaveAttribute('aria-current', 'true');
      expect(await graph!.evaluate((node) => node.isConnected)).toBe(true);
      // The revealed controls remain usable, including the history popover.
      await expect(await conversationHistory(page)).toBeVisible();
      const composer = page.getByLabel('질문', { exact: true });
      const draft = '설정을 확인하는 동안 작성 중인 질문';
      await composer.fill(draft);
      const url = page.url();
      const settings = page.getByRole('button', { name: '프로젝트 설정', exact: true });
      const patches: string[] = [];
      page.on('request', (request) => {
        if (request.method() === 'PATCH') patches.push(request.url());
      });
      await page.locator('.sidebar-account-trigger:visible').click();
      await expect(settings).toBeInViewport();
      await settings.click();
      const dialog = page.getByRole('dialog', { name: '프로젝트 설정', exact: true });
      await expect(dialog).toBeVisible();
      // This route is opened directly; the editor's styles must not depend on visiting
      // the project list first.
      await expect(dialog.locator('.create-project-form')).toHaveCSS('display', 'grid');
      await expect(dialog.getByRole('textbox', { name: /^이름/ })).toHaveValue(name);
      await expect(dialog.getByRole('textbox', { name: /^설명/ })).toBeVisible();
      await expect(dialog.getByRole('group', { name: '지식 언어' })).toBeVisible();
      await expect(dialog.getByRole('button', { name: '저장', exact: true })).toBeDisabled();
      await dialog.getByRole('textbox', { name: /^이름/ }).fill('취소할 변경');
      await dialog.getByRole('button', { name: '취소', exact: true }).click();
      await expect(dialog).toHaveCount(0);
      await expect(settings).toBeFocused();
      await expect(composer).toHaveValue(draft);
      await expect(page).toHaveURL(url);
      await settings.click();
      await expect(dialog.getByRole('textbox', { name: /^이름/ })).toHaveValue(name);
      await page.keyboard.press('Escape');
      await expect(dialog).toHaveCount(0);
      await expect(composer).toHaveValue(draft);
      await expect(page).toHaveURL(url);
      expect(patches).toEqual([]);
      for (const width of [390, 320]) {
        await page.setViewportSize({ width, height: 844 });
        const drawer = await conversationHistory(page);
        await drawer.locator('.sidebar-account-trigger').click();
        await expect(settings).toBeInViewport();
        await expect(page.getByRole('button', { name: '언어', exact: true })).toBeInViewport();
        expect(await drawer.evaluate((node) => node.scrollWidth <= node.clientWidth + 1)).toBe(
          true,
        );
        await settings.click();
        await expect(dialog).toBeInViewport();
        await expect(dialog.getByRole('textbox', { name: /^이름/ })).toBeInViewport();
        await expect(dialog.getByRole('button', { name: '취소', exact: true })).toBeInViewport();
        await dialog.getByRole('button', { name: '취소', exact: true }).click();
        await expect(composer).toHaveValue(draft);
        await expect(page).toHaveURL(url);
        await drawer.getByRole('button', { name: '닫기', exact: true }).click();
      }
      expect(patches).toEqual([]);
    } finally {
      core.release();
      secondary.release();
      history.release();
      review.release();
      await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
    }
  });
}

test('project settings save from the conversation updates its header without losing the draft', async ({
  page,
  request,
}) => {
  const name = 'Conversation settings';
  let currentName = name;
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  try {
    await page.route('**/config.json', (route) =>
      route.fulfill({ json: { auth: 'dev', realtime: false } }),
    );
    await showcase(page, id, { review: true });
    await page.goto(`/projects/${id}?conversation=c1`);
    const composer = page.getByLabel('질문', { exact: true });
    const draft = '저장한 뒤 이어서 작성할 질문';
    await composer.fill(draft);
    const url = page.url();
    const settings = page.getByRole('button', { name: '프로젝트 설정', exact: true });
    await page.locator('.sidebar-account-trigger:visible').click();
    await settings.click();
    const dialog = page.getByRole('dialog', { name: '프로젝트 설정', exact: true });
    const renamed = 'Renamed from conversation';
    const description = '대화 화면에서 바꾼 프로젝트 설명';
    await dialog.getByRole('textbox', { name: /^이름/ }).fill(renamed);
    await dialog.getByRole('textbox', { name: /^설명/ }).fill(description);
    const saved = page.waitForResponse(
      (response) =>
        response.request().method() === 'PATCH' &&
        new URL(response.url()).pathname === `/api/projects/${id}`,
    );
    await dialog.getByRole('button', { name: '저장', exact: true }).click();
    expect((await saved).ok()).toBe(true);
    currentName = renamed;
    await expect(dialog).toHaveCount(0);
    await expect(page.locator('aside.conversation-sidebar .deck-card-title strong')).toHaveText(
      renamed,
    );
    await expect(composer).toHaveValue(draft);
    await expect(page).toHaveURL(url);
    if (!(await settings.isVisible()))
      await page.locator('.sidebar-account-trigger:visible').click();
    await settings.click();
    await expect(dialog.getByRole('textbox', { name: /^이름/ })).toHaveValue(renamed);
    await expect(dialog.getByRole('textbox', { name: /^설명/ })).toHaveValue(description);
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: currentName } });
  }
});
