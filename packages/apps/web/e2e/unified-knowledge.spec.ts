import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

test('document knowledge joins the existing DB map and inspector', async ({ page, request }) => {
  const name = 'Unified knowledge, existing design';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    // The layout worker is held until the loader is measured: a fixed delay elapsed
    // before the measuring on CI's slower runners, the loader gone and the test waiting
    // on it until its timeout.
    await page.addInitScript(() => {
      const Native = window.Worker;
      const held: (() => void)[] = [];
      let holding = true;
      (window as unknown as { releaseLayout: () => void }).releaseLayout = () => {
        holding = false;
        held.splice(0).forEach((send) => send());
      };
      window.Worker = class extends Native {
        postMessage(message: unknown, transfer: Transferable[] = []) {
          const send = () => super.postMessage(message, transfer);
          if (holding) held.push(send);
          else send();
        }
      };
    });
    await showcase(page, id);
    const proof = {
      kind: 'source',
      document_id: 'guide',
      source_unit: 'guide',
      analysis_version: 1,
      knowledge_version: null,
      segment: 0,
      quote: 'A loyalty member can earn rewards.',
    };
    const customer = {
      id: 'canonical-customer',
      origin_id: 'customer',
      kind: 'concept',
      label: 'Customer',
      description: '',
      source_type: 'database',
      applied: true,
      properties: {},
      provenance: [],
    };
    const source = {
      id: 'source:loyalty-member',
      origin_id: 'loyalty-member',
      kind: 'concept',
      label: 'Loyalty member',
      description: 'Members described in the guide.',
      source_type: 'document',
      applied: false,
      properties: {},
      provenance: [proof],
    };
    const document = {
      ...source,
      id: 'source:guide',
      origin_id: 'guide',
      kind: 'document',
      label: 'Membership guide',
      description: '',
    };
    const links = [
      {
        id: 'explains',
        subject: document.id,
        object: source.id,
        kind: 'explains',
        label: '',
        judgment: 'confirmed',
      },
      {
        id: 'mapping',
        subject: source.id,
        object: customer.id,
        kind: 'concept_correspondence',
        label: 'Applied correspondence',
        judgment: 'confirmed',
      },
    ];
    await page.route(`**/api/projects/${id}/knowledge/project-graph?**`, (route) => {
      const detail = new URL(route.request().url()).searchParams.has('node');
      return route.fulfill({
        json: {
          basis: { manifest: 'fixed', knowledge_version: 12, graph_revision: 'fixed' },
          nodes: detail ? [source, customer, document] : [source, customer],
          context: [document],
          links,
          counts: { concept: 4, document: 1, table: 5 },
          total: 2,
          next: null,
        },
      });
    });
    await page.goto(`/projects/${id}?open=knowledge`);
    const dialog = page.getByRole('dialog', { name: '지식 그래프' });
    const loading = dialog.locator('.graph-layout-loading');
    await expect(loading).toBeVisible();
    const canvasBox = (await dialog.locator('.knowledge-canvas').boundingBox())!;
    const loaderBox = (await loading.locator('.loader-mark').boundingBox())!;
    expect(
      Math.abs(loaderBox.x + loaderBox.width / 2 - canvasBox.x - canvasBox.width / 2),
    ).toBeLessThan(2);
    expect(
      Math.abs(loaderBox.y + loaderBox.height / 2 - canvasBox.y - canvasBox.height / 2),
    ).toBeLessThan(35);
    await page.evaluate(() => (window as unknown as { releaseLayout: () => void }).releaseLayout());
    const refresh = (await dialog.getByRole('button', { name: '지식 새로고침' }).boundingBox())!;
    const origin = dialog.getByRole('combobox', { name: '출처' });
    const filter = (await origin.locator('..').boundingBox())!;
    expect(Math.abs(refresh.height - filter.height)).toBeLessThan(1);
    await expect(origin).toHaveClass('combo-control');
    await expect(origin.locator('..')).toHaveClass(/select-control/);
    await expect(dialog.locator('.knowledge-summary')).toBeVisible();
    await expect(dialog.locator('.graph-ring').first()).toBeVisible();
    await expect(dialog.locator('.graph-table').first()).toBeVisible();
    await expect(dialog.getByRole('button', { name: /Membership guide/ })).toBeVisible();
    await dialog.getByRole('button', { name: /Loyalty member/ }).click();
    const inspector = dialog.locator('.knowledge-inspector');
    await expect(inspector.getByRole('heading', { name: 'Loyalty member' })).toBeVisible();
    await expect(inspector.getByText(/자료 기준/)).toBeVisible();
    await expect(inspector.getByText(proof.quote)).toBeVisible();
    await expect(inspector.locator('.concept-edit')).toHaveCount(0);
    await page.screenshot({ path: '/tmp/knoria-unified-existing-design.png' });
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});

test('a document-only project uses the same map and finds knowledge beyond its first page', async ({
  page,
  request,
}) => {
  const name = 'Document knowledge without a database';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  try {
    const nodes = ['Customer', 'Loyalty', 'Remote topic'].map((label, index) => ({
      id: `source:topic-${index}`,
      origin_id: `topic-${index}`,
      kind: 'concept',
      label,
      description: `${label} in the guide.`,
      source_type: 'document',
      applied: false,
      properties: {},
      provenance: [
        {
          kind: 'source',
          document_id: 'guide',
          source_unit: 'guide',
          analysis_version: 1,
          knowledge_version: null,
          segment: 0,
          quote: `${label} in the guide.`,
        },
      ],
    }));
    await page.route(`**/api/projects/${id}/knowledge/project-graph?**`, (route) => {
      const params = new URL(route.request().url()).searchParams;
      const selected = params.get('node');
      const query = params.get('query');
      const list = params.get('kind');
      const offset = Number(params.get('offset') || 0);
      return route.fulfill({
        json: {
          basis: { manifest: 'fixed', knowledge_version: null, graph_revision: 'fixed' },
          nodes: selected
            ? nodes.filter((n) => n.id === selected)
            : query
              ? nodes.filter((n) => n.label.toLowerCase().includes(query.toLowerCase()))
              : list
                ? nodes.slice(offset, offset + 2)
                : nodes.slice(0, 2),
          context: [],
          links: [],
          counts: { concept: 3, document: 1 },
          total: query || selected ? 1 : 3,
          next: list && offset === 0 ? 2 : null,
        },
      });
    });
    await page.goto(`/projects/${id}?open=knowledge`);
    const dialog = page.getByRole('dialog', { name: '지식 그래프' });
    await expect(dialog.locator('.graph-concept-body').first()).toBeVisible();
    await expect(dialog.locator('.graph-table')).toHaveCount(0);
    await dialog.getByRole('button', { name: '전체 지식 목록', exact: true }).click();
    const inspector = dialog.locator('.knowledge-inspector');
    await expect(inspector.getByRole('button', { name: /Customer/ })).toBeVisible();
    await inspector.getByRole('button', { name: '더 보기', exact: true }).click();
    await inspector.getByRole('button', { name: /Remote topic/ }).click();
    await expect(inspector.getByRole('heading', { name: 'Remote topic' })).toBeVisible();
    await expect(
      inspector.getByText('Remote topic in the guide.', { exact: true }).last(),
    ).toBeVisible();
    await page.setViewportSize({ width: 760, height: 900 });
    await expect(dialog.locator('.knowledge-inspector')).toBeVisible();
    await expect(dialog.locator('.graph-concept-body').first()).toBeVisible();
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});
