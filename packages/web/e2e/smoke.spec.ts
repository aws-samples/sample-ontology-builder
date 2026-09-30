import { expect, test } from '@playwright/test';

// The first steps of a new person, end to end: an empty list, a project made, its data
// window opened from a link and kept across a reload, then closed.
test('a new project opens, and its window lives in the address', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: '첫 프로젝트 만들기' }).click();

  const create = page.getByRole('dialog');
  // Opening gives the focus to the first field, not to the close button.
  await expect(create.getByLabel('이름')).toBeFocused();
  await create.getByLabel('이름').fill('e2e 스모크');
  await create.getByRole('button', { name: '만들기', exact: true }).click();

  await expect(page).toHaveURL(/\/projects\/[^/?]+$/);
  const project = page.url();

  await page.goto(`${project}?open=databases`);
  const window = page.getByRole('dialog');
  await expect(window).toContainText('아직 연결된 데이터가 없습니다');

  await page.reload();
  await expect(page.getByRole('dialog')).toContainText('아직 연결된 데이터가 없습니다');

  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page).not.toHaveURL(/open=/);
});

test('a project that knows nothing yet shows the way to its first answer, its first step done from there', async ({
  page,
  request,
}) => {
  const made = await request.post('/api/projects', {
    data: { name: 'e2e start', description: '' },
  });
  const { id } = await made.json();
  await page.goto(`/projects/${id}`);
  const path = page.getByRole('region', { name: '먼저 데이터를 이어 주세요' });
  await expect(path).toBeVisible();
  await expect(path.locator('[aria-current="step"]')).toContainText('데이터 잇기');
  await path.getByRole('button', { name: '데이터베이스 연결' }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  const gone = await request.delete(`/api/projects/${id}`, { data: { confirm: 'e2e start' } });
  expect(gone.ok()).toBe(true);
});
