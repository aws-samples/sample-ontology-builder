import { conversationHistory, answerExplorer } from './conversation-navigation';
import { expect, test, type Locator, type Page } from '@playwright/test';
import { showcase, showcaseQuestions, showcaseSnapshot, knowledgePage } from './showcase';

// The user's four notes on the live site (2026-10-04), over the made-up shop: the
// exclusion picked from a column's values, the no-value proposals kept to one line, and
// the answer's model framed and centred, a tall table too. UIFB_SHOTS=dir keeps pictures.

const NAME = 'e2e ui feedback';
let id = '';
const shots = process.env.UIFB_SHOTS;

// The orders table, wide (60 columns) and with nine no-value markers the analysis measured.
const wide = structuredClone(showcaseSnapshot);
const orders = wide.tables.find((t) => t.id === 'shop.orders')!;
for (let n = 0; n < 54; n++) {
  orders.columns.push({
    ...orders.columns[4],
    name: `attr_${n}`,
    label: `Attribute ${n}`,
    role: n % 3 ? 'attribute' : 'code',
    values: n % 3 ? [] : ['A', 'B', '-'],
    ...(n < 9 ? { proposed_no_value_marker: '-', proposed_no_value_share: 0.05 + n / 100 } : {}),
  });
}

test.beforeEach(async ({ page, request }) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  id = (await made.json()).id;
  await showcase(page, id);
  await page.route(`**/api/projects/${id}/knowledge/pages`, (r) =>
    r.fulfill(
      knowledgePage({
        json: {
          version: {
            version: 12,
            created_at: wide.created_at,
            applied: 'automatic',
            status: 'active',
            tables: 5,
            valid_metrics: 5,
          },
          snapshot: wide,
        },
      }),
    ),
  );
  await page.setViewportSize({ width: 1600, height: 1000 });
});
test.afterEach(async ({ request }) => {
  await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
});

// The labels the diorama shows that fall under its caption card: none, when framed right.
async function underCaption(dialog: Locator) {
  return dialog.locator('.diorama-answer').evaluate((root) => {
    const c = root.querySelector('.diorama-caption')!.getBoundingClientRect();
    return [...root.querySelectorAll<HTMLElement>('[data-anchor]')]
      .filter((el) => getComputedStyle(el).opacity !== '0')
      .filter((el) => {
        const b = el.getBoundingClientRect();
        return b.left < c.right && c.left < b.right && b.top < c.bottom && c.top < b.bottom;
      })
      .map((el) => el.dataset.anchor);
  });
}

async function tableDetail(page: Page, name: string) {
  await page.goto(`/projects/${id}?open=databases&source=s1`);
  await page.getByText(name, { exact: true }).first().click();
  return page.getByRole('complementary', { name: '선택한 항목' });
}

test('a column left out of every count is picked from its values, never typed', async ({
  page,
}) => {
  const detail = await tableDetail(page, 'Customers');
  await detail.getByRole('tab', { name: /컬럼/ }).click();
  await detail.getByRole('button', { name: /Tier/ }).first().click();
  await detail.getByRole('button', { name: 'tier 편집' }).click();
  const dialog = page.getByRole('dialog').last();
  if (shots) await dialog.screenshot({ path: `${shots}/1-exclusion.png` });
  const leave = dialog.getByRole('switch', { name: '이 값인 행은 모든 집계에서 빼기' });
  await expect(leave).not.toBeChecked();
  await expect(dialog.getByRole('textbox', { name: '뺄 값' })).toHaveCount(0);
  await leave.check();
  // The column's own values, as the analysis saw them: never a box to type into.
  const values = dialog.getByRole('group', { name: '뺄 값' });
  await expect(values.getByRole('radio')).toHaveCount(3);
  await values.getByRole('radio', { name: 'gold' }).check();
  await expect(values).toContainText('"gold"인 행이 이 테이블의 모든 지표와 질문에서 빠집니다.');
  if (shots) await dialog.screenshot({ path: `${shots}/1-exclusion-on.png` });
  await dialog.getByRole('button', { name: '변경에 담기' }).click();
  // One change in the draft: the exclusion, with the value picked.
  await expect(page.getByRole('status').filter({ hasText: '변경 1개' })).toBeVisible();
});

test('a column of no values seen says why its value is written by hand', async ({ page }) => {
  const detail = await tableDetail(page, 'Products');
  await detail.getByRole('tab', { name: /컬럼/ }).click();
  await detail.getByRole('button', { name: /Brand/ }).first().click();
  await detail.getByRole('button', { name: 'brand 편집' }).click();
  const dialog = page.getByRole('dialog').last();
  await dialog.getByRole('switch', { name: '이 값인 행은 모든 집계에서 빼기' }).check();
  await expect(dialog).toContainText('분석이 이 컬럼에서 본 값이 없어');
  await expect(dialog.getByRole('textbox', { name: '뺄 값' })).toBeVisible();
  if (shots) await dialog.screenshot({ path: `${shots}/1-exclusion-typed.png` });
});

test('nine no-value proposals of a table are one line, opened to decide', async ({ page }) => {
  const detail = await tableDetail(page, 'Orders');
  if (shots) await detail.screenshot({ path: `${shots}/2-no-value.png` });
  const summary = detail.getByRole('button', { name: /9개 컬럼에서 반복 값 관측/ });
  await expect(detail.getByRole('button', { name: /값 없음 표시 확인/ })).toHaveCount(0);
  await summary.click();
  const boxes = detail.getByRole('checkbox');
  await expect(boxes).toHaveCount(9);
  await boxes.nth(8).uncheck();
  if (shots) await detail.screenshot({ path: `${shots}/2-no-value-open.png` });
  await detail.getByRole('button', { name: '선택한 8개 확인' }).click();
  await expect(detail.getByText('변경에 담김')).toHaveCount(8);
  await boxes.nth(8).check();
  await detail.getByRole('button', { name: '선택한 1개 거절' }).click();
  await expect(detail.getByText('변경에 담김')).toHaveCount(9);
});

test("an answer's model fits its frame and is centred, a tall table too", async ({ page }) => {
  test.setTimeout(90_000);
  const [first, ...rest] = showcaseQuestions;
  const read = first.answer.read;
  const joined = {
    ...first,
    answer: {
      ...first.answer,
      read: {
        ...read,
        tables: [...read.tables, { id: 'shop.customers', label: 'Customers' }],
        joins: [{ child: 'shop.orders.customer_id', parent: 'shop.customers.id', join: 'j1' }],
        filters: [
          {
            table: 'shop.orders',
            column: 'amount',
            column_label: 'Amount',
            op: '>',
            values: ['0'],
          },
        ],
        rules: [
          {
            how: 'excluded',
            table: 'shop.customers',
            table_label: 'Customers',
            column: 'tier',
            column_label: 'Tier',
            value: 'TEST',
          },
        ],
      },
    },
  };
  await page.route(`**/api/projects/${id}/chat/conversations/c1/questions`, (r) =>
    r.fulfill({ json: { questions: [joined, ...rest] } }),
  );
  await page.goto(`/projects/${id}`);
  await conversationHistory(page);
  await page
    .getByRole('button', { name: new RegExp(first.question) })
    .first()
    .click();
  await page.getByRole('button', { name: '자세히 보기' }).first().click();
  // The explorer shows the answer's model in its basis tab, beside the conversation.
  const desk = answerExplorer(page);
  await desk.getByRole('tab', { name: '근거 흐름' }).click();
  const dialog = desk;
  await dialog.getByRole('button', { name: '모형으로 보기' }).first().click();
  const steps = dialog.getByRole('navigation', { name: '답이 만들어진 단계' });
  await expect(steps).toBeVisible({ timeout: 20_000 });
  await page.waitForTimeout(2200);
  if (shots) await dialog.screenshot({ path: `${shots}/3-read.png` });
  // The tall table's name sits below the step tabs and inside the frame.
  const tabs = (await steps.boundingBox())!;
  const frame = (await dialog.locator('.diorama-answer').boundingBox())!;
  const tower = (await dialog.locator('[data-anchor="tower:shop.orders"]').boundingBox())!;
  expect(tower.y).toBeGreaterThan(tabs.y + tabs.height);
  expect(tower.y + tower.height).toBeLessThan(frame.y + frame.height);
  expect(await underCaption(dialog)).toEqual([]);
  await steps.getByRole('button', { name: /거르기/ }).click();
  await page.waitForTimeout(3200);
  if (shots) await dialog.screenshot({ path: `${shots}/4-filter.png` });
  // Nothing under the caption, and the whole step centred in what the caption leaves: from
  // the first table's name to the last sieve's, across.
  expect(await underCaption(dialog)).toEqual([]);
  const caption = (await dialog.locator('.diorama-caption').boundingBox())!;
  const left = (await dialog.locator('[data-anchor="tower:shop.orders"]').boundingBox())!;
  const sieves = dialog.locator('[data-anchor^="sieve:"]');
  const last = (await sieves.nth((await sieves.count()) - 1).boundingBox())!;
  const middle = (left.x + last.x + last.width) / 2;
  // Beside the model on a wide frame, the caption leaves what is right of it; under the
  // model (the answer explorer's narrow column), it leaves the model's whole width.
  const stage = (await dialog.locator('.diorama-answer canvas').first().boundingBox())!;
  const below = caption.y >= stage.y + stage.height - 1;
  const free = below ? stage.x : caption.x + caption.width;
  const end = below ? stage.x + stage.width : frame.x + frame.width;
  const centre = (free + end) / 2;
  expect(Math.abs(middle - centre)).toBeLessThan((end - free) * 0.12);
});
