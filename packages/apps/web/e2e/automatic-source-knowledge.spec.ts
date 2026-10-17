import { expect, test } from '@playwright/test';
import { agentChatOn } from './showcase';

for (const width of [1440, 390]) {
  test(`source knowledge and questions need no approval at ${width}px`, async ({
    page,
    request,
  }) => {
    const name = `Automatic source knowledge ${width}`;
    const { id } = await (await request.post('/api/projects', { data: { name } })).json();
    try {
      await page.setViewportSize({ width, height: 1000 });
      await agentChatOn(page, id);
      let approvals = 0;
      let evidenceReads = 0;
      page.on('request', (request) => {
        if (
          request.method() === 'POST' &&
          /knowledge\/.*(?:changes|apply|decisions)/.test(request.url())
        )
          approvals++;
      });
      const source = {
        document_id: 'doc',
        analysis_version: 1,
        content_version: 1,
        source_version: 'original',
        name: '제품 A 안내',
        original_family: 'same-original',
        fingerprint: 'source-fingerprint',
        scope: { product: 'A', release: '1.0', document_id: 'doc' },
        coverage: {
          state: 'complete',
          segments_total: 1,
          grounded_segments: [0],
          failed_batches: 0,
        },
      };
      const nodes = [
        { id: 'product', label: '제품 A', kind: 'entity', concept: 'product' },
        { id: 'feature', label: '기능 B', kind: 'entity', concept: 'feature' },
      ].map((node) => ({
        ...node,
        description: '',
        canonical_iri: '',
        mapping_basis: '',
        evidence_count: 1,
        source,
        page: 0,
        basis: 'source',
      }));
      await page.route(`**/api/projects/${id}/knowledge/source-graph?*`, (route) =>
        route.fulfill({
          json: {
            graph_revision: 'r1',
            canonical_version: null,
            has_usable_knowledge: true,
            indexed: { documents: 1000, nodes: 2000, edges: 1000 },
            source_revisions: [source],
            nodes,
            edges: [
              {
                id: 'supports',
                subject: 'product',
                object: 'feature',
                label: '지원한다',
                predicate: 'supports',
                source,
                page: 0,
                evidence_count: 1,
              },
            ],
            next: null,
          },
        }),
      );
      await page.route(`**/api/projects/${id}/knowledge/source-graph/evidence?*`, (route) => {
        evidenceReads++;
        return route.fulfill({
          json: {
            document_id: 'doc',
            analysis_version: 1,
            content_version: 1,
            evidence: [{ segment: 0, quote: '제품 A는 기능 B를 지원한다.', start: 0, end: 18 }],
          },
        });
      });
      await page.goto(`/projects/${id}`);
      await expect(page.getByRole('textbox', { name: '질문', exact: true })).toBeEnabled();
      await expect(page.locator('.deck-check')).toHaveCount(0);
      expect(evidenceReads).toBe(0);
      if (width < 700) await page.locator('.deck-fold').click();
      await page.getByRole('button', { name: '지식 그래프 보기', exact: true }).click();
      await expect(page.getByRole('button', { name: '제품 A', exact: true })).toBeVisible();
      await expect(page.getByRole('button', { name: '기능 B', exact: true })).toBeVisible();
      await page.getByRole('button', { name: '제품 A', exact: true }).click();
      await expect(page.locator('.source-knowledge-inspector blockquote')).toContainText(
        '제품 A는 기능 B를 지원한다.',
      );
      expect(evidenceReads).toBe(1);
      expect(approvals).toBe(0);
      await expect(page.locator('.source-knowledge-view')).toContainText(
        '사전 승인 없이 사용 가능',
      );
      await page.screenshot({
        path: `../../../docs/local/ui-review/automatic-knowledge-${width}.png`,
      });
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
      ).toBe(true);
    } finally {
      expect((await request.delete(`/api/projects/${id}`, { data: { confirm: name } })).ok()).toBe(
        true,
      );
    }
  });
}
