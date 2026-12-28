import { expect, test, type Page } from '@playwright/test';
import { openKnowledgeReview } from './conversation-navigation';
import { showcase } from './showcase';

// Korean is read by its spaces: a line ends between words. What is longer than its line (an
// address, a table's name) still stays inside its frame, or its frame scrolls to it.
const NAME = '주문과 방문을 함께 보는 프로젝트';
const LINK = `https://docs.example.com/policy/2026/${'orders-and-returns/'.repeat(8)}end`;
const ABOUT = `주문과 방문과 반품을 이어서 어떤 상품이 다시 팔리는지 살펴봅니다. 기준은 ${LINK} 에 있습니다.`;
const TEXT = `## 매출을 세는 기준을 하나로 맞춘 안내서

결제가 끝난 주문만 매출로 세고 취소된 주문은 취소가 끝난 날에 뺍니다. 자세한 기준은 ${LINK} 에 있습니다.

| 구분 | 기준일 | 포함하는 주문과 빼는 주문 | 쓰는 컬럼 | 적용한 날부터의 변경 이력 |
|---|---|---|---|---|
| 결제완료주문 | 결제일 | 결제가 끝나고 취소되지 않은 주문만 더합니다 | sales_mart.daily_order_payment_summary.paid_amount | 부분취소금액제외기준변경 |
| 반품환불주문 | 환불일 | 접수일이 아니라 환불이 끝난 날에 뺍니다 | sales_mart.return_refund_history.refund_amount | 없음 |

\`\`\`sql
SELECT order_day, SUM(paid_amount) AS revenue FROM sales_mart.daily_order_payment_summary WHERE canceled = false GROUP BY order_day
\`\`\`
`;
let id = '';

test.beforeEach(async ({ page, request }) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: ABOUT } });
  id = (await made.json()).id;
  await showcase(page, id, { review: true });
});
test.afterEach(async ({ request }) => {
  await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
});

/** What is read badly on the page as it stands: Korean words a line end cuts in two, text
 *  that lies outside a frame which hides it, and a page that scrolls sideways. */
const misread = (page: Page) =>
  page.evaluate(() => {
    const out: string[] = [];
    const hangul = /[가-힣]/;
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text) {
      const said = node.data;
      const el = node.parentElement!;
      if (!said.trim() || !el.checkVisibility({ visibilityProperty: true })) continue;
      if (el.closest('.visually-hidden, svg, script, style, textarea')) continue;
      range.selectNodeContents(node);
      const lines = [...range.getClientRects()].filter((r) => r.width > 0);
      if (lines.length > 1 && hangul.test(said)) {
        let last: DOMRect | null = null;
        for (let i = 0; i < said.length; i++) {
          range.setStart(node, i);
          range.setEnd(node, i + 1);
          const at = range.getClientRects()[0];
          if (!at?.width) continue;
          const wrapped = last && at.top > last.top + at.height * 0.6;
          if (wrapped && hangul.test(said[i]) && hangul.test(said[i - 1] ?? ''))
            out.push(`broken: ${said.slice(Math.max(0, i - 6), i)}/${said.slice(i, i + 6)}`);
          last = at;
        }
      }
      const right = Math.max(...lines.map((r) => r.right));
      for (let box: HTMLElement | null = el; box; box = box.parentElement) {
        const { overflowX, textOverflow } = getComputedStyle(box);
        if (overflowX === 'auto' || overflowX === 'scroll') break;
        // Meant: one line that says it goes on ("…"), and a frame of no width, whose words
        // are for a screen reader.
        if (textOverflow === 'ellipsis') break;
        if (overflowX === 'visible') continue;
        if (box.clientWidth <= 1) break;
        if (right > box.getBoundingClientRect().right + 1) {
          out.push(`hidden: ${said.trim().slice(0, 40)}`);
          break;
        }
      }
    }
    const root = document.documentElement;
    if (root.scrollWidth > root.clientWidth + 1) out.push('the page scrolls sideways');
    return out;
  });

for (const width of [1440, 1024, 390]) {
  test(`at ${width}px lines end between Korean words, and long names stay in their frames`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/');
    await expect(page.getByText('어떤 상품이 다시 팔리는지').first()).toBeVisible();
    expect(await misread(page), 'the list of projects').toEqual([]);

    await page.goto(`/projects/${id}`);
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    expect(await misread(page), 'the project').toEqual([]);

    await page.goto(`/projects/${id}?open=knowledge`);
    await expect(page.locator('.graph-concept-body').first()).toBeVisible();
    expect(await misread(page), 'the knowledge').toEqual([]);

    await page.goto(`/projects/${id}`);
    const review = await openKnowledgeReview(page);
    await expect(review.locator('.decision-inbox-list button').first()).toBeVisible();
    expect(await misread(page), 'the review inbox').toEqual([]);
  });

  test(`at ${width}px a document's table, code and address can be read to their ends`, async ({
    page,
  }) => {
    const root = `**/api/projects/${id}/documents`;
    const doc = {
      id: 'd1',
      project_id: id,
      name: '매출 집계 기준 안내서.md',
      media_type: 'text/markdown',
      size: 80,
      uploaded_by: 'u1',
      uploaded_at: '2026-10-01T00:00:00Z',
      status: 'analyzed',
      stage: 'done',
      segments: 1,
      extracted: 1,
      analysis_version: 1,
      error: '',
      summary: '',
      concepts: {},
    };
    const part = { index: 0, kind: 'section', title: '', page: null, start_s: null, end_s: null };
    await page.route(`${root}?standalone=true`, (r) => r.fulfill({ json: { documents: [doc] } }));
    await page.route(`${root}/d1`, (r) => r.fulfill({ json: doc }));
    await page.route(`${root}/d1/segments*`, (r) =>
      r.fulfill({
        json: { segments: [{ ...part, text: TEXT, blocks: [], image_key: null }], total: 1 },
      }),
    );
    await page.route(`${root}/d1/outline*`, (r) =>
      r.fulfill({
        json: {
          document_id: 'd1',
          items: [{ ...part, has_image: false, summary: '', evidence: 0 }],
        },
      }),
    );
    await page.route(`${root}/d1/analysis*`, (r) =>
      r.fulfill({
        json: {
          document_id: 'd1',
          version: 1,
          created_at: '',
          model: 'test',
          prompt_version: 'test',
          summary: '매출을 세는 기준을 하나로 맞춥니다.',
          entities: [],
          relations: [],
          statements: [],
          class_proposals: [],
          relation_proposals: [],
          rejected: [],
        },
      }),
    );
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`/projects/${id}?open=documents`);
    await page
      .getByRole('button', { name: /매출 집계 기준 안내서/ })
      .first()
      .click();
    const text = page.locator('.source-text');
    await expect(text.locator('table')).toBeVisible();
    await expect(text.locator('pre')).toBeVisible();
    expect(await misread(page)).toEqual([]);
  });
}
