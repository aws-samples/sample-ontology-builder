import { openKnowledgeReview } from './conversation-navigation';
import { expect, test } from '@playwright/test';
import { routeDecisions, showcase, type ShowcaseDecision } from './showcase';

const decisions: ShowcaseDecision[] = Array.from({ length: 45 }, (_, i) => ({
  id: `decision-${i + 1}`,
  title: `검토 ${i + 1} · 설치 성공률의 전체 단말 기준과 종료 단말 기준을 비교해 계산 범위를 결정합니다`,
  reason:
    '같은 지표를 계산하는 기준이 다릅니다. 원문과 적용 범위를 확인한 뒤 프로젝트에서 사용할 기준을 결정하세요.',
  members: Array.from({ length: 80 }, (_, n) => `적용 대상 ${n + 1}`),
  kind: 'pending',
  priority: i,
}));

test('decision list and detail scroll independently and keep controls reachable', async ({
  page,
  request,
}) => {
  const name = 'Decision workspace';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  try {
    await page.setViewportSize({ width: 1440, height: 900 });
    await showcase(page, id);
    await routeDecisions(page, id, decisions);
    await page.goto(`/projects/${id}`);
    // The decisions are the review workspace's first tab, opened from the deck.
    const dialog = await openKnowledgeReview(page);
    const list = dialog.getByRole('navigation', { name: '결정 목록', exact: true });
    const detail = dialog.getByRole('article', { name: '선택한 결정' });
    await expect(list.getByRole('button')).toHaveCount(20);
    const before = await list.evaluate((el) => ({
      client: el.clientHeight,
      content: el.scrollHeight,
    }));
    console.log('Decision list dimensions:', before);
    await page.screenshot({ path: '/tmp/knoria-decision-workspace.png' });
    await list.hover();
    await page.mouse.wheel(0, 900);
    await expect.poll(() => list.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
    await list.getByRole('button', { name: /^검토 20 ·/ }).click();
    await expect(detail.getByRole('heading').first()).toContainText('검토 20 ·');
    await expect(list.getByRole('button', { name: /^검토 20 ·/ })).toHaveAttribute(
      'aria-current',
      'true',
    );
    const listTop = await list.evaluate((el) => el.scrollTop);
    await detail.getByText('적용 대상 80개 보기', { exact: true }).click();
    const content = detail.locator('.decision-inbox-detail-scroll');
    await content.hover();
    await page.mouse.wheel(0, 700);
    await expect.poll(() => content.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
    expect(await list.evaluate((el) => el.scrollTop)).toBe(listTop);
    await expect(dialog.getByRole('button', { name: '변경 내용과 영향 검토' })).toBeInViewport();
    await expect(dialog.getByRole('button', { name: '다음 판단' })).toBeInViewport();
    await dialog.getByRole('button', { name: '다음 판단' }).click();
    await expect(list.getByRole('button').first()).toHaveAttribute('aria-label', /^검토 21 ·/);
    await expect.poll(() => list.evaluate((el) => el.scrollTop)).toBe(0);
    await dialog.getByRole('button', { name: '이전', exact: true }).click();
    await expect(list.getByRole('button').first()).toHaveAttribute('aria-label', /^검토 1 ·/);
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(dialog).toBeInViewport();
    expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    await expect(dialog.getByRole('button', { name: '변경 내용과 영향 검토' })).toBeInViewport();
    await expect(dialog.getByRole('button', { name: '다음 판단' })).toBeInViewport();
    await page.screenshot({ path: '/tmp/knoria-decision-mobile.png' });
    await dialog.getByRole('button', { name: '닫기', exact: true }).click();
    await expect(dialog).toHaveCount(0);
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});

test('inline groups keep the detail stable and remain usable on a small screen', async ({
  page,
  request,
}) => {
  const name = 'Grouped review workspace';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  try {
    await showcase(page, id);
    const rows = decisions.map((item) => ({
      ...item,
      impact: 'unknown',
      basis: 'a'.repeat(64),
      state: 'open',
      state_revision: 0,
      assignee: '',
    }));
    const groupRequests: string[] = [];
    await page.route(`**/api/projects/${id}/knowledge/decisions**`, (route) => {
      const params = new URL(route.request().url()).searchParams;
      const group = params.get('group');
      if (group) groupRequests.push(group);
      const search = params.get('search');
      const grouped = params.get('grouped') === 'true';
      const offset = Number(params.get('offset') ?? 0);
      const limit = Number(params.get('limit') ?? 3);
      const items = search
        ? [rows[44]]
        : grouped
          ? [
              {
                ...rows[0],
                group: {
                  id: 'table:shop',
                  kind: 'calculations',
                  count: 45,
                  preview: { items: rows.slice(0, 20), total: 45, next: 20 },
                  members: ['shop'],
                  titles: rows.map((r) => r.title),
                },
              },
            ]
          : group
            ? rows
            : rows;
      return route.fulfill({
        json: {
          items: items.slice(offset, offset + limit),
          total: items.length,
          next: offset + limit < items.length ? offset + limit : null,
          grouped,
          decision_total: search ? 1 : 45,
          budget_exceeded: true,
          counts: { all: 45, open: 45, deferred: 0, blocked: 0 },
        },
      });
    });
    await page.goto(`/projects/${id}`);
    // The decisions are the review workspace's first tab, opened from the deck.
    const dialog = await openKnowledgeReview(page);
    await expect(dialog.getByText('1개 묶음 · 결정 45건')).toBeVisible();
    const group = dialog.locator('.decision-group').first();
    const toggle = group.locator('.decision-group-toggle');
    await expect(toggle).toHaveAttribute('aria-expanded', 'true');
    const member = group.getByRole('button', { name: /^검토 2 ·/ });
    await member.click();
    expect(groupRequests).toHaveLength(0);
    const detail = dialog.getByRole('article');
    await expect(detail.getByRole('heading').first()).toContainText('검토 2 ·');
    const boxBefore = await detail.boundingBox();
    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await expect(detail.getByRole('heading').first()).toContainText('검토 2 ·');
    expect(await detail.boundingBox()).toEqual(boxBefore);
    await toggle.click();
    await expect(member).toHaveAttribute('aria-current', 'true');
    await group.getByRole('button', { name: '나머지 25건 더 보기' }).click();
    await expect(group.getByRole('button', { name: /^검토 40 ·/ })).toBeVisible();
    await page.screenshot({ path: '/tmp/knoria-inline-groups-test.png' });
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    await expect(dialog.getByRole('button', { name: '변경 내용과 영향 검토' })).toBeInViewport();
    await expect(dialog.getByRole('button', { name: '묶음 목록' })).toHaveCount(0);
    await page.screenshot({ path: '/tmp/knoria-inline-groups-mobile-test.png' });
    const query = dialog.getByRole('searchbox', { name: '지표 이름이나 검토 내용 검색' });
    await query.fill('검토 45');
    const list = dialog.getByRole('navigation', { name: '결정 목록', exact: true });
    await expect(list.getByRole('button')).toHaveCount(1);
    await expect(list.getByRole('button')).toHaveAttribute('aria-label', /^검토 45 ·/);
    await expect(query).toHaveValue('검토 45');
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});
