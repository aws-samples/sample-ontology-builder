import { expect, test } from '@playwright/test';

// A document analysed again, in a real browser, over an API whose reads trail its writes
// (the answer to the start and the reads after it still say "analyzed" as before).

const NAME = 'e2e documents';

test('a document analysed again shows as running at once, without a reload', async ({
  page,
  request,
}) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  const { id } = await made.json();
  const doc = {
    id: 'd1',
    project_id: id,
    name: 'policy.pdf',
    media_type: 'application/pdf',
    size: 2048,
    uploaded_by: 'u1',
    uploaded_at: '2026-10-01T00:12:00Z',
    status: 'analyzed',
    stage: 'done',
    segments: 2,
    extracted: 2,
    analysis_version: 1,
    error: '',
    summary: 'A policy',
    concepts: {},
  };
  const at = (path: string) => `**/api/projects/${id}/documents${path}`;
  const section = { kind: 'page', page: 1, start_s: null, end_s: null, title: 'Page 1' };
  await page.route(at(''), (r) => r.fulfill({ json: { documents: [doc] } }));
  await page.route(at('/d1'), (r) => r.fulfill({ json: doc }));
  await page.route(at('/d1/reanalyze'), (r) => r.fulfill({ json: doc }));
  await page.route(at('/d1/segments**'), (r) =>
    r.fulfill({
      json: {
        segments: [{ ...section, index: 0, text: 'p1', blocks: [], image_key: null }],
        total: 2,
      },
    }),
  );
  await page.route(at('/d1/outline'), (r) =>
    r.fulfill({
      json: {
        document_id: 'd1',
        analysis_version: 1,
        items: [{ ...section, index: 0, has_image: false, summary: '', evidence: 0 }],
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
        knowledge_version: 1,
        summary: 'A policy',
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
  await page
    .getByRole('button', { name: /policy\.pdf/ })
    .first()
    .click();
  const again = page.getByRole('button', { name: '다시 분석' });
  await again.click();
  await expect(again).toBeDisabled();
  await expect(page.getByRole('heading', { name: 'policy.pdf' }).locator('..')).toContainText(
    '원문 나누기',
  );
  const gone = await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
  expect(gone.ok()).toBe(true);
});
