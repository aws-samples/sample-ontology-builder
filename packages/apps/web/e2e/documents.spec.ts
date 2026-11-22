import { expect, test } from '@playwright/test';
import { showcaseSnapshot, knowledgePage } from './showcase';

// A document analysed again, in a real browser, over an API whose reads trail its writes
// (the answer to the start and the reads after it still say "analyzed" as before).

const NAME = 'e2e documents';

test('a document analysed again shows as running at once, without a reload', async ({
  page,
  request,
}) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  const { id } = await made.json();
  await page.route(`**/api/projects/${id}/knowledge/pages`, (r) =>
    r.fulfill(
      knowledgePage({
        json: {
          version: { version: 1, applied: 'approved' },
          snapshot: { ...showcaseSnapshot, project_id: id, version: 1 },
        },
      }),
    ),
  );
  await page.route(`**/api/projects/${id}/knowledge/changes?status=pending`, (r) =>
    r.fulfill({
      json: {
        changes: [
          {
            id: 'document-proposal',
            title: '문서 검토 제안',
            changes: [{ kind: 'concept.add', name: 'policy', label: '정책', synonyms: [] }],
            status: 'pending',
            author: 'u1',
            created_at: '2026-10-01T00:12:00Z',
            base_version: 1,
            applied_version: null,
            decided_by: null,
            origin: 'document:d1',
          },
        ],
      },
    }),
  );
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
  // The window lists the project's own documents; a collection's are listed by it.
  await page.route(at('?standalone=true'), (r) => r.fulfill({ json: { documents: [doc] } }));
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
  await expect(page.getByRole('heading', { name: 'policy.pdf' })).toBeVisible();
  // Nested dialogs must not inherit the document list header's slide or cover their X.
  await page.getByRole('button', { name: '문서 추가', exact: true }).click();
  const upload = page.getByRole('dialog', { name: '문서 추가', exact: true });
  await expect(upload).toBeVisible();
  await expect(upload.locator(':scope > .dialog-header')).toHaveCSS('animation-name', 'none');
  // Its X (the footer has a close of its own).
  await upload.locator(':scope > .dialog-close').click();
  await expect(upload).not.toBeVisible();

  await page.getByRole('tab', { name: /^제안/ }).click();
  await page.getByRole('button', { name: '제안 철회', exact: true }).click();
  const withdraw = page.getByRole('dialog', { name: '제안 철회', exact: true });
  await expect(withdraw).toBeVisible();
  await expect(withdraw.locator(':scope > .dialog-header')).toHaveCSS('animation-name', 'none');
  await withdraw.getByRole('button', { name: '닫기', exact: true }).click();
  await expect(withdraw).not.toBeVisible();
  await expect(page.getByRole('heading', { name: 'policy.pdf' })).toBeVisible();
  // Asked what to look for, then started: the button stays off while it runs.
  const again = page.getByRole('button', { name: '다시 분석', exact: true });
  await again.click();
  await page.getByRole('button', { name: '다시 분석 시작', exact: true }).click();
  await expect(again).toBeDisabled();
  await expect(page.getByRole('heading', { name: 'policy.pdf' }).locator('..')).toContainText(
    '원문 나누기',
  );
  const gone = await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
  expect(gone.ok()).toBe(true);
});
