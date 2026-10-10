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
  await expect(languages.getByLabel('전부 (한국어·영어·일본어)')).toBeChecked();
  await languages.getByLabel('영어', { exact: true }).check();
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
  await expect(edit.getByLabel('영어', { exact: true })).toBeChecked();
  await edit.getByLabel('전부 (한국어·영어·일본어)').check();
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
