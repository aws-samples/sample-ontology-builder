import { conversationHistory } from './conversation-navigation';
import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';
import { showcase } from './showcase';

// The project's knowledge deck in a browser, over the made-up shop: pulled out a step at
// a time from the keyboard alone, the same with less motion, and read by axe.

const NAME = 'e2e deck';
let id = '';
test.beforeEach(async ({ page, request }) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  id = (await made.json()).id;
  await showcase(page, id);
});
test.afterEach(async ({ request }) => {
  const gone = await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
  expect(gone.ok()).toBe(true);
});

const knowledgeCard = (page: Page) =>
  page.getByRole('button', { name: '지식 그래프 보기', exact: true });

/** Tab until the focus is on `target`, as a keyboard user would. */
async function tabTo(page: Page, target: ReturnType<Page['getByRole']>) {
  for (let i = 0; i < 40; i++) {
    if (await target.evaluate((el) => el === document.activeElement)) return;
    await page.keyboard.press('Tab');
  }
  throw new Error('never reached by Tab');
}

// The review inbox opens from the deck as one workspace: decisions, definitions, questions.
const reviewButton = (page: Page) =>
  page.locator('.knowledge-deck').getByRole('button', { name: '지식 검토함', exact: true });
const reviewWorkspace = (page: Page) =>
  page.getByRole('dialog', { name: '지식 검토함', exact: true });

test('the knowledge card opens the knowledge graph itself, with nothing on the way', async ({
  page,
}) => {
  await page.goto(`/projects/${id}`);
  await tabTo(page, knowledgeCard(page));
  await page.keyboard.press('Enter');
  await expect(page.getByRole('dialog', { name: '지식 그래프' })).toBeVisible();
  await expect(page).toHaveURL(/open=knowledge/);
});

test('what waits for a person is listed in the review workspace, each opened from there', async ({
  page,
}) => {
  await showcase(page, id, { review: true });
  await page.goto(`/projects/${id}`);
  const open = reviewButton(page);
  await tabTo(page, open);
  await page.keyboard.press('Enter');
  const review = reviewWorkspace(page);
  await expect(review.getByRole('tab', { name: '판단할 항목' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  await expect(review.getByText('독립 결정 10건')).toBeVisible();
  await expect(review.getByRole('heading', { name: 'Repeat buyer' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(review).toBeHidden();
  await expect(open).toBeFocused();
});

test('with less motion the backdrop is still', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto(`/projects/${id}`);
  await expect(knowledgeCard(page)).toBeVisible();
  const frames = await page.evaluate(
    () =>
      new Promise<number>((done) => {
        const canvas = document.querySelector<HTMLCanvasElement>('.aurora-field')!;
        const before = canvas.toDataURL();
        setTimeout(() => done(canvas.toDataURL() === before ? 0 : 1), 600);
      }),
  );
  expect(frames).toBe(0);
});

test('axe finds nothing serious on the deck', async ({ page }) => {
  await page.goto(`/projects/${id}`);
  await expect(knowledgeCard(page)).toBeVisible();
  const violations = (
    await new AxeBuilder({ page }).include('.knowledge-deck').analyze()
  ).violations
    .filter((v) => v.impact === 'serious' || v.impact === 'critical')
    .map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`);
  expect(violations).toEqual([]);
});

test('the open conversation and what is being written survive leaving the page and coming back', async ({
  page,
}) => {
  await page.goto(`/projects/${id}`);
  await conversationHistory(page);
  await (await conversationHistory(page)).getByRole('list').getByRole('button').first().click();
  await expect(page).toHaveURL(/conversation=c1/);
  // Written once the conversation is open: a draft belongs to the conversation it is written in.
  await expect(page.getByRole('article', { name: /Revenue by channel/ })).toBeVisible();
  const box = page.getByLabel('질문', { exact: true });
  await box.fill('and by region?');
  // Kept once written (a sign-in begun again comes a while after, never mid-keystroke).
  await expect
    .poll(() => page.evaluate((key) => sessionStorage.getItem(key), `knoria-draft:${id}:c1`))
    .toBe('and by region?');
  // As a sign-in begun again does: away from the page, then back to its address.
  const address = page.url();
  await page.goto('about:blank');
  await page.goto(address);
  await expect(page.getByRole('article', { name: /Revenue by channel/ })).toBeVisible();
  await expect(page.getByLabel('질문', { exact: true })).toHaveValue('and by region?');
});

test('an answer pointed at or focused lights what it was counted from in the knowledge', async ({
  page,
}) => {
  await page.goto(`/projects/${id}?conversation=c1`);
  const glance = page.locator('.graph-glance');
  await expect(glance).not.toHaveAttribute('data-traced');
  const card = page.getByRole('article', { name: /Daily visitors/ });
  await card.scrollIntoViewIfNeeded();
  await card.hover();
  // Its tables (from the spec and the SQL) and the concepts they record.
  await expect(glance).toHaveAttribute('data-traced', /^[1-9]\d*$/);
  await page.mouse.move(2, 2);
  await expect(glance).not.toHaveAttribute('data-traced');
  // From the keyboard too: focus inside the answer traces it.
  await card.getByRole('button', { name: '자세히 보기' }).focus();
  await expect(glance).toHaveAttribute('data-traced', /^[1-9]\d*$/);
});

const seriousIn = async (page: Page, selector: string) =>
  (await new AxeBuilder({ page }).include(selector).analyze()).violations
    .filter((v) => v.impact === 'serious' || v.impact === 'critical')
    .map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`);

test('the change sets waiting open in the review workspace, each opened there to read', async ({
  page,
}) => {
  await showcase(page, id, { review: true });
  await page.goto(`/projects/${id}`);
  const open = reviewButton(page);
  await tabTo(page, open);
  await page.keyboard.press('Enter');
  const review = reviewWorkspace(page);
  // A decision's review opens in the workspace itself, with a way back to the queue.
  await review.getByRole('button', { name: /^Revenue as the finance team counts it/ }).click();
  await review.getByRole('button', { name: '변경 내용과 영향 검토' }).click();
  const back = review.getByRole('button', { name: '판단 목록으로' });
  await expect(back).toBeFocused();
  await expect(
    review
      .getByRole('region', { name: '선택한 결정' })
      .getByRole('heading', { name: 'Revenue as the finance team counts it' }),
  ).toBeVisible();
  await back.click();
  await expect(review.getByRole('navigation', { name: '결정 목록', exact: true })).toBeVisible();
  // Every waiting set is read from the workspace's tools, one at a time in its own detail.
  await review.locator('summary').filter({ hasText: '검토 도구' }).click();
  await review.getByRole('button', { name: /^검토 대기 제안/ }).click();
  const pending = review.locator('.review-workspace-detail');
  await expect(pending.getByText('Revenue as the finance team counts it').first()).toBeVisible();
  await expect(pending.getByText('다른 제안과 겹침')).toHaveCount(4);
  await pending
    .getByRole('region', { name: '검토할 결정' })
    .getByRole('button', { name: /^Repeat buyer/ })
    .click();
  await expect(pending.locator('.decision-detail h3')).toHaveText(/^Repeat buyer/);
  expect(await seriousIn(page, '.project-review-dialog')).toEqual([]);
  await page.keyboard.press('Escape');
  await expect(review).toBeHidden();
  await expect(open).toBeFocused();
});

test('analysis proposals have a filtered decision list, explicit choices and contextual connections', async ({
  page,
}) => {
  await showcase(page, id, { review: true });
  await page.goto(`/projects/${id}`);
  await reviewButton(page).click();
  const inbox = reviewWorkspace(page);
  await expect(inbox.getByText('독립 결정 10건')).toBeVisible();
  // Whether a fraud mark leaves out the account's other rows changes what is counted: a
  // decision, opened in the analysis's review inside the workspace.
  await inbox.getByRole('button', { name: /^Reason: 제외할 범위/ }).click();
  await inbox
    .getByRole('article')
    .filter({ has: page.getByRole('heading', { name: 'Reason: 제외할 범위' }) })
    .getByRole('button', { name: '변경 내용과 영향 검토' })
    .click();
  await expect(inbox.getByRole('button', { name: '판단 목록으로' })).toBeFocused();
  await expect(inbox.getByRole('heading', { name: 'Reason', exact: true }).first()).toBeVisible();
  // All of the analysis's proposals, filtered, from the workspace's tools.
  await inbox.getByRole('button', { name: '판단 목록으로' }).click();
  await inbox.locator('summary').filter({ hasText: '검토 도구' }).click();
  await inbox.getByRole('button', { name: /^분석이 제안한 변경/ }).click();
  const dialog = inbox;
  // The five the API counts as decisions (showcaseReviewDecisions' proposals): the region's
  // UNKNOWN marker is an observation, listed under 전체, not one more to decide.
  await expect(dialog.getByRole('button', { name: /판단 필요.*5/ })).toBeVisible();
  await expect(dialog.getByRole('button', { name: /전체.*6/ })).toBeVisible();
  // The one decision about returns: chosen, it stays the one read.
  await dialog.getByRole('combobox', { name: '모든 테이블' }).selectOption('shop.returns');
  await dialog.getByRole('region', { name: '검토할 결정' }).getByRole('button').first().click();
  const detail = dialog.getByRole('region', { name: '선택한 결정' });
  await expect(detail.locator('li.proposal')).toHaveCount(1);
  await expect(detail.getByRole('heading', { name: 'Reason', exact: true })).toBeVisible();
  await detail.getByRole('button', { name: '확인', exact: true }).click();
  await expect(dialog.getByRole('button', { name: /선택한 변경.*1/ })).toBeVisible();
  await expect(dialog.getByRole('status')).toContainText('1건 선택');
  await expect(detail.locator('li.proposal')).toHaveAttribute('data-answer', 'accept');
  await expect(detail.getByRole('region', { name: '현재 지식과의 연결' })).toBeVisible();
  expect(await seriousIn(page, '.project-review-dialog')).toEqual([]);
});

test('what the QuerySpec passed on opens as where the questions went and what it should learn next', async ({
  page,
}) => {
  await showcase(page, id, { review: true });
  await page.goto(`/projects/${id}`);
  // Not a decision: the review workspace's own tab for improving answers.
  const item = reviewButton(page);
  await tabTo(page, item);
  await page.keyboard.press('Enter');
  const dialog = reviewWorkspace(page);
  await dialog.getByRole('tab', { name: '답변 개선' }).click();
  await expect(dialog.getByText('34%')).toBeVisible();
  const shapes = dialog.getByRole('button', { expanded: true });
  await expect(shapes).toHaveCount(1);
  await expect(shapes).toContainText('다음에 배울 것');
  const running = dialog.getByRole('button', { name: /running total over days/ });
  await running.focus();
  await page.keyboard.press('Enter');
  await expect(dialog.getByText('Cumulative orders through September')).toBeVisible();
  expect(await seriousIn(page, '.project-review-dialog')).toEqual([]);
  await page.keyboard.press('Escape');
  await expect(item).toBeFocused();
});

test('a window opened while Knoria AI is open does not bring it over the window, and closing it brings it back', async ({
  page,
}) => {
  await showcase(page, id, { review: true });
  await page.goto(`/projects/${id}?conversation=c1`);
  // Opened on the page, from an answer.
  await page.getByRole('button', { name: 'Knoria AI' }).first().click();
  const box = page.getByLabel('Knoria AI에게');
  await expect(box).toBeVisible();
  await box.fill('keep this');
  // Knowledge now sits on the right. Move the floating assistant aside before
  // opening a knowledge decision, using its normal drag handle.
  const handle = (await page.locator('.steward-head').boundingBox())!;
  await page.mouse.move(handle.x + 90, handle.y + 20);
  await page.mouse.down();
  await page.mouse.move(300, 140, { steps: 12 });
  await page.mouse.up();
  await reviewButton(page).click();
  const dialog = reviewWorkspace(page);
  await expect(dialog).toBeVisible();
  // Neither the steward nor its mark over the window, nothing of it to move out of the way.
  await expect(box).toBeHidden();
  await expect(page.getByRole('button', { name: 'Knoria AI 펼치기' })).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  // Back as it was, what was being written kept, and within the screen.
  await expect(box).toBeVisible();
  await expect(box).toHaveValue('keep this');
  const panel = await page.locator('.steward-dock').boundingBox();
  const view = page.viewportSize()!;
  expect(panel!.y + panel!.height).toBeLessThanOrEqual(view.height);
  expect(panel!.x + panel!.width).toBeLessThanOrEqual(view.width);
});

test('waiting proposals that speak of the same thing are laid side by side, and one can be withdrawn there', async ({
  page,
}) => {
  const withdrawn: string[] = [];
  await showcase(page, id, { review: true });
  await page.route(`**/api/projects/${id}/knowledge/changes/*/discard`, (r) => {
    withdrawn.push(r.request().url());
    return r.fulfill({ json: {} });
  });
  await page.goto(`/projects/${id}`);
  await reviewButton(page).click();
  const dialog = reviewWorkspace(page);
  await dialog.locator('summary').filter({ hasText: '검토 도구' }).click();
  await dialog.getByRole('button', { name: /^겹치는 검토 대기 제안/ }).click();
  const group = dialog.getByRole('listitem').filter({ hasText: '2건이 같은 내용' });
  await expect(group).toContainText('Orders · Channel');
  // Withdrawing a set that changes more says so first.
  await expect(group.getByText('이 제안의 다른 변경 2건도 함께 취소됩니다')).toBeVisible();
  // Where they say different things, it says so.
  await expect(dialog.getByRole('listitem').filter({ hasText: '2건이 서로 다름' })).toContainText(
    '용어 VIP',
  );
  expect(await seriousIn(page, '.project-review-dialog')).toEqual([]);
  await group.getByRole('button', { name: 'Leave test orders out 제안 취소' }).click();
  await expect
    .poll(() => withdrawn)
    .toEqual([expect.stringContaining('/knowledge/changes/cs3/discard')]);
});

test("a source's tables are explored and asked from, the question going to the conversation", async ({
  page,
}) => {
  await page.goto(`/projects/${id}?open=databases&source=s1`);
  await page.getByRole('tab', { name: '테이블', exact: true }).click();
  const orders = page.getByRole('region', { name: 'Orders', exact: true });
  await expect(orders.getByText('4,812,330')).toBeVisible();
  // The question is put together in a window of its own (4e6d1958), opened from the table.
  await orders.getByRole('button', { name: '이 테이블로 물어보기' }).click();
  const ask = page.getByRole('dialog', { name: '이 테이블로 물어보기' });
  await ask.getByRole('button', { name: 'Channel', exact: true }).click();
  await ask.getByRole('button', { name: '지난달', exact: true }).click();
  await expect(ask.getByLabel('물어볼 질문')).toHaveValue('지난달 Channel별 Revenue');
  expect(await seriousIn(page, '.sources-modal')).toEqual([]);
  // Asked through the first-party chatbot's MCP route, as every question is.
  const sent = page.waitForRequest(
    (r) => r.method() === 'POST' && r.url().endsWith(`/projects/${id}/chat/questions`),
  );
  await ask.getByRole('button', { name: '대화에서 묻기' }).click();
  expect((await sent).postDataJSON().question).toBe('지난달 Channel별 Revenue');
  await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('a document open beside the list has one close, its own, and the window gets its close back after', async ({
  page,
}) => {
  const doc = {
    id: 'd1',
    project_id: id,
    name: 'glossary.md',
    media_type: 'text/markdown',
    size: 141,
    uploaded_by: 'u1',
    uploaded_at: '2026-10-01T00:12:00Z',
    status: 'analyzed',
    stage: 'done',
    segments: 1,
    extracted: 1,
    analysis_version: 1,
    error: '',
    summary: 'A glossary',
    concepts: {},
  };
  const section = { index: 0, kind: 'section', page: null, start_s: null, end_s: null };
  const at = (path: string) => `**/api/projects/${id}/documents${path}`;
  // The window lists the project's own documents; a collection's are listed by it.
  await page.route(at('?standalone=true'), (r) => r.fulfill({ json: { documents: [doc] } }));
  await page.route(at('/d1'), (r) => r.fulfill({ json: doc }));
  await page.route(at('/d1/segments**'), (r) =>
    r.fulfill({
      json: {
        segments: [
          { ...section, title: 'Glossary', text: 'Order: a row.', blocks: [], image_key: null },
        ],
        total: 1,
      },
    }),
  );
  await page.route(at('/d1/outline'), (r) =>
    r.fulfill({
      json: {
        document_id: 'd1',
        analysis_version: 1,
        items: [{ ...section, title: 'Glossary', has_image: false, summary: '', evidence: 0 }],
      },
    }),
  );
  await page.route(at('/d1/analysis'), (r) =>
    r.fulfill({
      json: {
        document_id: 'd1',
        version: 1,
        created_at: '',
        model: 'claude',
        prompt_version: 'p',
        knowledge_version: 12,
        summary: 'A glossary',
        entities: [],
        relations: [],
        statements: [],
        class_proposals: [],
        relation_proposals: [],
        rejected: [],
      },
    }),
  );
  await page.goto(`/projects/${id}?open=documents`);
  const window = page.getByRole('dialog');
  await window.getByText('glossary.md').first().click();
  const closes = window.getByRole('button', { name: /닫기/ });
  await expect(closes).toHaveCount(1);
  await expect(closes).toHaveAccessibleName('문서 닫기');
  await closes.click();
  await expect(window.getByRole('button', { name: /닫기/ })).toHaveCount(1);
  await expect(window.getByRole('button', { name: /닫기/ })).not.toHaveAccessibleName('문서 닫기');
});
