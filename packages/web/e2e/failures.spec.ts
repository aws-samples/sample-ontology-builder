import { expect, test } from '@playwright/test';

// What failing looks like in a browser: an address with no page, and a project whose reads
// fail. Neither is shown as empty, and each gives the way on.

test('an address with no page says so inside the app, and leads back', async ({ page }) => {
  await page.goto('/no/such/page');
  await expect(page.getByRole('heading', { name: '찾는 화면이 없습니다' })).toBeVisible();
  await expect(page.getByRole('banner')).toBeVisible();
  await page.getByRole('link', { name: '모든 프로젝트로' }).click();
  await expect(page).toHaveURL(/\/$/);
});

test('a project whose data fails to load says it failed, and reads again on asking', async ({
  page,
  request,
}) => {
  const made = await request.post('/api/projects', {
    data: { name: 'e2e failing', description: '' },
  });
  const { id } = await made.json();
  // Deleted however the test ends: the smoke test expects no projects.
  test.info().annotations.push({ type: 'project', description: id });
  let failing = true;
  await page.route('**/api/projects/*/sources', (route) =>
    failing
      ? route.fulfill({ status: 503, json: { detail: 'the catalogue is unavailable' } })
      : route.fallback(),
  );
  await page.goto(`/projects/${id}`);
  const failed = page.getByRole('alert').filter({ hasText: '불러오지 못했습니다' });
  await expect(failed).toContainText('the catalogue is unavailable');

  failing = false;
  await failed.getByRole('button', { name: '다시 시도' }).focus();
  await page.keyboard.press('Enter');
  await expect(failed).toHaveCount(0);
});

test.afterEach(async ({ request }) => {
  for (const { type, description } of test.info().annotations) {
    if (type !== 'project') continue;
    const gone = await request.delete(`/api/projects/${description}`, {
      data: { confirm: 'e2e failing' },
    });
    expect(gone.ok()).toBe(true);
  }
});
