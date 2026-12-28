import { expect, test } from '@playwright/test';

// A project's knowledge languages: chosen as it is made, changed in its edit dialog, the
// base language kept first.
const NAME = 'e2e 지식 언어';

test('a project made in English alone is widened to every language, English its base', async ({
  page,
  request,
}) => {
  await page.goto('/');
  await page
    .getByRole('button', { name: /프로젝트 만들기|새 프로젝트/ })
    .first()
    .click();
  const create = page.getByRole('dialog');
  const languages = create.getByRole('group', { name: '지식 언어' });
  await expect(languages.getByRole('checkbox', { name: /전부/ })).toBeChecked();
  await languages.getByRole('checkbox', { name: '한국어', exact: true }).uncheck();
  await languages.getByRole('checkbox', { name: '일본어', exact: true }).uncheck();
  await create.getByLabel('이름').fill(NAME);
  await create.getByRole('button', { name: '만들기', exact: true }).click();
  await expect(page).toHaveURL(/\/projects\/[^/?]+$/);
  const id = decodeURIComponent(page.url().split('/projects/')[1]);
  expect((await (await request.get(`/api/projects/${id}`)).json()).knowledge_languages).toEqual([
    'en',
  ]);

  await page.goto('/');
  await page.getByRole('button', { name: `${NAME} 수정` }).click();
  const edit = page.getByRole('dialog', { name: '프로젝트 수정' });
  await expect(edit.getByRole('checkbox', { name: '영어', exact: true })).toBeChecked();
  await edit.getByRole('checkbox', { name: /전부/ }).check();
  await edit.getByRole('button', { name: '저장' }).click();
  await expect(edit).toHaveCount(0);
  expect((await (await request.get(`/api/projects/${id}`)).json()).knowledge_languages).toEqual([
    'en',
    'ko',
    'ja',
  ]);
  const gone = await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
  expect(gone.ok()).toBe(true);
});

for (const selected of [
  ['ko', 'ja'],
  ['ko', 'en'],
  ['en', 'ja'],
  ['ko', 'en', 'ja'],
]) {
  test(`knowledge language checkboxes create ${selected.join('+')}`, async ({ page, request }) => {
    const name = `Languages ${selected.join('+')}`;
    const labels: Record<string, string> = { ko: '한국어', en: '영어', ja: '일본어' };
    let id: string | undefined;
    try {
      await page.goto('/');
      await page
        .getByRole('button', { name: /프로젝트 만들기|새 프로젝트/ })
        .first()
        .click();
      const dialog = page.getByRole('dialog', { name: '새 프로젝트' });
      await dialog.getByLabel('이름').fill(name);
      const all = dialog.getByRole('checkbox', { name: /전부/ });
      await all.uncheck();
      await expect(dialog.getByRole('button', { name: '만들기', exact: true })).toBeDisabled();
      await expect(dialog.getByText('언어를 하나 이상 선택하세요.')).toBeVisible();
      for (const language of selected)
        await dialog.getByRole('checkbox', { name: labels[language], exact: true }).check();
      expect(await all.evaluate((el) => (el as HTMLInputElement).indeterminate)).toBe(
        selected.length < 3,
      );
      await dialog.getByRole('button', { name: '만들기', exact: true }).click();
      await expect(page).toHaveURL(/\/projects\/[^/?]+$/);
      id = decodeURIComponent(page.url().split('/projects/')[1]);
      expect((await (await request.get(`/api/projects/${id}`)).json()).knowledge_languages).toEqual(
        selected,
      );
    } finally {
      if (id) await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
    }
  });
}

test('the languages of a project are asked in the size and on the left edge of its name', async ({
  page,
}) => {
  await page.goto('/');
  await page
    .getByRole('button', { name: /프로젝트 만들기|새 프로젝트/ })
    .first()
    .click();
  const create = page.getByRole('dialog');
  const asked = (words: RegExp) =>
    create
      .locator('.create-project-label')
      .filter({ hasText: words })
      .evaluate((element) => {
        const range = document.createRange();
        range.selectNodeContents(element);
        const { fontSize, color } = getComputedStyle(element);
        return { left: Math.round(range.getBoundingClientRect().left), fontSize, color };
      });
  const name = await asked(/^이름/);
  expect(await asked(/^지식 언어/)).toEqual(name);
  for (const choice of [/전부/, '한국어'])
    expect(
      Math.round((await create.getByRole('checkbox', { name: choice }).last().boundingBox())!.x),
    ).toBe(name.left);
});
