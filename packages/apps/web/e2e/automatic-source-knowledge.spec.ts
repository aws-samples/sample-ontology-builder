import { knowledgeDeck } from './conversation-navigation';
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
      // The deck counts the source graph; the map reads the one project graph (5a89e6a1),
      // whose node detail carries the original evidence.
      const proof = (quote: string) => ({
        kind: 'source',
        document_id: 'doc',
        source_unit: 'doc',
        analysis_version: 1,
        knowledge_version: null,
        segment: 0,
        quote,
      });
      const projectNodes = [
        { id: 'source:product', origin_id: 'product', label: '제품 A' },
        { id: 'source:feature', origin_id: 'feature', label: '기능 B' },
      ].map((node) => ({
        ...node,
        kind: 'concept',
        description: '',
        source_type: 'document',
        applied: false,
        properties: {},
        provenance: [proof('제품 A는 기능 B를 지원한다.')],
      }));
      const detailed = new Set<string>();
      await page.route(`**/api/projects/${id}/knowledge/project-graph?**`, (route) => {
        const selected = new URL(route.request().url()).searchParams.get('node');
        if (selected) {
          evidenceReads++;
          detailed.add(selected);
        }
        return route.fulfill({
          json: {
            basis: { manifest: 'fixed', knowledge_version: null, graph_revision: 'r1' },
            nodes: selected ? projectNodes.filter((n) => n.id === selected) : projectNodes,
            context: [],
            links: [
              {
                id: 'supports',
                subject: 'source:product',
                object: 'source:feature',
                kind: 'supports',
                label: '지원한다',
                judgment: 'confirmed',
              },
            ],
            counts: { concept: 2 },
            total: 2,
            next: null,
          },
        });
      });
      await page.goto(`/projects/${id}`);
      await expect(page.getByRole('textbox', { name: '질문', exact: true })).toBeEnabled();
      await expect(page.locator('.deck-check')).toHaveCount(0);
      expect(evidenceReads).toBe(0);
      // The deck lives in the conversation sidebar (its drawer on a narrow screen).
      await knowledgeDeck(page);
      await page.getByRole('button', { name: '지식 그래프 보기', exact: true }).click();
      const dialog = page.getByRole('dialog', { name: '지식 그래프' });
      await expect(dialog.getByRole('button', { name: /제품 A/ })).toBeVisible();
      await expect(dialog.getByRole('button', { name: /기능 B/ })).toBeVisible();
      expect(evidenceReads).toBe(0);
      await dialog.getByRole('button', { name: /제품 A/ }).click();
      const inspector = dialog.locator('.knowledge-inspector');
      await expect(inspector.getByRole('heading', { name: '제품 A' })).toBeVisible();
      await expect(inspector.getByText('제품 A는 기능 B를 지원한다.').first()).toBeVisible();
      // Evidence is read for the selection alone, never for the whole map up front.
      expect(evidenceReads).toBeGreaterThan(0);
      expect([...detailed]).toEqual(['source:product']);
      // Used as the source says, unapproved: no approval asked, nothing to edit into it.
      await expect(inspector.getByText(/자료 기준/)).toBeVisible();
      await expect(inspector.locator('.concept-edit')).toHaveCount(0);
      expect(approvals).toBe(0);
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
