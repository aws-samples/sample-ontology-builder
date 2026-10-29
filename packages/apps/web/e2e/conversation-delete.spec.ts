import { expect, test, type Page } from '@playwright/test';
import { showcase, showcaseQuestions } from './showcase';

// A conversation is deleted from the conversation list in the top bar: asked first in a
// dialog that says what goes (the conversation and its answers) and what stays (what it
// taught the project). The open one deleted, a new empty conversation takes its place;
// one still answering is refused, said in the dialog. DELETE_SHOTS=dir keeps pictures of
// the list and the dialog in Korean and English.

const NAME = 'e2e conversation delete';
const shots = process.env.DELETE_SHOTS;
const made: string[] = [];
test.afterEach(async ({ request }) => {
  for (const id of made.splice(0)) {
    await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
  }
});

const second = {
  id: 'c2',
  title: '지난주 채널별 방문자',
  created_at: '',
  updated_at: '2026-09-27T09:00:00Z',
};

/** The project with two conversations, c1 open; DELETE answered by `answer` in turn. */
async function opened(page: Page, answers: { status: number; json: unknown }[]) {
  const created = await page.request.post('/api/projects', {
    data: { name: NAME, description: '' },
  });
  const { id } = await created.json();
  made.push(id);
  await showcase(page, id);
  let conversations = [
    {
      id: 'c1',
      title: showcaseQuestions[0].question,
      created_at: '',
      updated_at: '2026-09-28T10:04:00Z',
    },
    second,
  ];
  await page.route(`**/api/projects/${id}/chat/conversations`, (r) =>
    r.fulfill({ json: { conversations } }),
  );
  await page.route(`**/api/projects/${id}/chat/conversations/c2/questions`, (r) =>
    r.fulfill({ json: { questions: [] } }),
  );
  const deletes: string[] = [];
  await page.route(`**/api/projects/${id}/conversations/*`, (r) => {
    if (r.request().method() !== 'DELETE') return r.fallback();
    const conversation = r.request().url().split('/').at(-1) ?? '';
    deletes.push(conversation);
    const answer = answers.shift() ?? { status: 404, json: { detail: 'none' } };
    if (answer.status === 200) conversations = conversations.filter((c) => c.id !== conversation);
    return r.fulfill({ status: answer.status, json: answer.json });
  });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`/projects/${id}?conversation=c1`);
  await expect(page.locator('.question-thread')).toBeVisible();
  return { id, deletes };
}

const kept = { questions: [], verified: [], references: [], knowledge_changes: [] };

async function askToDelete(page: Page, list: string, title: string | RegExp) {
  await page
    .getByRole('button', { name: new RegExp(list) })
    .first()
    .click();
  const panel = page.getByRole('dialog', { name: list });
  const row = panel.getByRole('listitem').filter({ hasText: title });
  await row.hover();
  return { panel, row };
}

test('the open conversation deleted, a new empty one takes its place and the list is read again', async ({
  page,
}) => {
  const { deletes } = await opened(page, [
    { status: 200, json: { id: 'c1', questions_deleted: 3, turns_deleted: 0, kept } },
  ]);
  const { panel, row } = await askToDelete(page, '대화 이력', showcaseQuestions[0].question);
  if (shots) await page.screenshot({ path: `${shots}/after-picker-ko.png` });
  await row.getByRole('button', { name: `${showcaseQuestions[0].question} 삭제` }).click();
  await expect(panel).toBeVisible();
  const dialog = page.getByRole('dialog', { name: '대화 삭제' });
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText('질문·답변이 지워집니다');
  await expect(dialog).toContainText('기준으로 저장한 질문');
  if (shots) await page.screenshot({ path: `${shots}/after-dialog-ko.png` });
  await dialog.getByRole('button', { name: '삭제', exact: true }).click();

  await expect(dialog).toBeHidden();
  expect(deletes).toEqual(['c1']);
  await expect(page).not.toHaveURL(/conversation=/);
  await expect(page.locator('.question-welcome')).toBeVisible();
  await page
    .getByRole('button', { name: /대화 이력/ })
    .first()
    .click();
  const list = page.getByRole('dialog', { name: '대화 이력' });
  await expect(list.getByRole('listitem')).toHaveCount(1);
  await expect(list.getByRole('listitem')).toContainText(second.title);
});

test('a conversation still answering is not deleted, and the dialog says why', async ({ page }) => {
  await opened(page, [
    { status: 409, json: { detail: '답을 만드는 중인 대화는 삭제할 수 없습니다.' } },
  ]);
  const { row } = await askToDelete(page, '대화 이력', second.title);
  await row.getByRole('button', { name: `${second.title} 삭제` }).click();
  const dialog = page.getByRole('dialog', { name: '대화 삭제' });
  await dialog.getByRole('button', { name: '삭제', exact: true }).click();
  await expect(dialog.getByRole('alert')).toHaveText(
    '답을 만드는 중이라 지금은 삭제할 수 없습니다. 답이 끝나거나 중지한 뒤 다시 시도하세요.',
  );
  await expect(dialog).toBeVisible();
  await dialog.getByRole('button', { name: '취소' }).click();
  await expect(dialog).toBeHidden();
  // The open conversation is as it was.
  await expect(page).toHaveURL(/conversation=c1/);
});

test('in English the delete and its dialog say the same', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('knoria.language', 'en'));
  await opened(page, []);
  const { row } = await askToDelete(page, 'Conversations', second.title);
  if (shots) await page.screenshot({ path: `${shots}/after-picker-en.png` });
  await row.getByRole('button', { name: `Delete ${second.title}` }).click();
  const dialog = page.getByRole('dialog', { name: 'Delete conversation' });
  await expect(dialog).toContainText(`Delete the conversation “${second.title}”?`);
  await expect(dialog).toContainText('saved as references');
  if (shots) await page.screenshot({ path: `${shots}/after-dialog-en.png` });
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(dialog).toBeHidden();
});
