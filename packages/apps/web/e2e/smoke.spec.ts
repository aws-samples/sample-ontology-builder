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

test('opening a project reveals the workspace while onboarding waits for the source list', async ({
  page,
  request,
}) => {
  const made = await request.post('/api/projects', {
    data: { name: 'e2e arrive', description: '' },
  });
  const { id } = await made.json();
  let release = () => {};
  const held = new Promise<void>((done) => (release = done));
  await page.route(`**/api/projects/${id}/sources`, async (route) => {
    await held;
    await route.fallback();
  });
  await page.goto('/');
  const card = page.getByRole('link', { name: 'e2e arrive 프로젝트 열기' });
  await expect(card).toContainText('업데이트');
  await card.click();

  await expect(page.locator('.question-composer')).toHaveCSS('opacity', '1');
  await expect(page.getByRole('heading', { name: '연결된 지식에서 답을 찾으세요.' })).toBeVisible();
  await expect(page.getByRole('region', { name: '먼저 데이터를 이어 주세요' })).toHaveCount(0);
  // Source discovery still controls setup and asking.
  await expect(page.getByLabel('질문', { exact: true })).toBeDisabled();
  release();
  await expect(page.getByRole('region', { name: '먼저 데이터를 이어 주세요' })).toBeVisible();
  await expect(page.getByText('프로젝트를 불러오는 중')).toHaveCount(0);
  const gone = await request.delete(`/api/projects/${id}`, { data: { confirm: 'e2e arrive' } });
  expect(gone.ok()).toBe(true);
});

test('with less motion asked for, the list and the arriving page are simply there: nothing draws, rises or fades', async ({
  page,
  request,
}) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const made = await request.post('/api/projects', {
    data: { name: 'e2e still', description: '' },
  });
  const { id } = await made.json();
  await page.goto('/');
  const card = page.locator('.project-card').filter({ hasText: 'e2e still' });
  await expect(card).toBeVisible();
  // At once, not after an entrance: whole, and its cover not drawing.
  expect(await card.evaluate((el) => getComputedStyle(el).opacity)).toBe('1');
  const drawing = await card
    .locator('.project-card-cover :is(path, rect, circle)')
    .evaluateAll((els) => els.map((el) => getComputedStyle(el).animationName));
  expect(drawing.length).toBeGreaterThan(0);
  expect(new Set(drawing)).toEqual(new Set(['none']));

  let release = () => {};
  const held = new Promise<void>((done) => (release = done));
  // The page draws its mark while the project itself is read, not while its sources are.
  await page.route(`**/api/projects/${id}`, async (route) => {
    await held;
    await route.fallback();
  });
  await page.goto(`/projects/${id}`);
  await expect(page.locator('.question-mark[data-drawing]')).toBeVisible();
  // The mark is still: drawn whole, the same at every look.
  const looks: string[] = [];
  for (let i = 0; i < 4; i++) {
    looks.push(
      (
        await page
          .locator('.question-mark line')
          .evaluateAll((els) => els.map((el) => getComputedStyle(el).opacity).join(','))
      ).toString(),
    );
    await page.waitForTimeout(150);
  }
  expect(new Set(looks).size).toBe(1);
  expect(looks[0].split(',').every((o) => o === '1')).toBe(true);
  release();
  const path = page.getByRole('region', { name: '먼저 데이터를 이어 주세요' });
  await expect(path).toBeVisible();
  expect(await path.evaluate((el) => getComputedStyle(el).animationName)).toBe('none');
  const gone = await request.delete(`/api/projects/${id}`, { data: { confirm: 'e2e still' } });
  expect(gone.ok()).toBe(true);
});
