import { expect, test, type Page } from '@playwright/test';

async function documents(page: Page, id: string) {
  const doc = {
    id: 'd1',
    project_id: id,
    name: 'policy.md',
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
    summary: 'A source policy',
    concepts: {},
  };
  const root = `**/api/projects/${id}/documents`;
  await page.route(root + '?standalone=true', (r) => r.fulfill({ json: { documents: [doc] } }));
  await page.route(root + '/d1', (r) => r.fulfill({ json: doc }));
  const section = {
    index: 0,
    kind: 'section',
    title: 'Policy',
    page: null,
    start_s: null,
    end_s: null,
  };
  await page.route(root + '/d1/segments*', (r) =>
    r.fulfill({
      json: {
        segments: [
          { ...section, text: 'A policy from the original document.', blocks: [], image_key: null },
        ],
        total: 1,
      },
    }),
  );
  await page.route(root + '/d1/outline*', (r) =>
    r.fulfill({
      json: {
        document_id: 'd1',
        items: [{ ...section, has_image: false, summary: '', evidence: 0 }],
      },
    }),
  );
  await page.route(root + '/d1/analysis*', (r) =>
    r.fulfill({
      json: {
        document_id: 'd1',
        version: 1,
        created_at: '',
        model: 'test',
        prompt_version: 'test',
        summary: 'A source policy',
        entities: [],
        relations: [],
        statements: [],
        class_proposals: [],
        relation_proposals: [],
        rejected: [],
      },
    }),
  );
}

for (const width of [1440, 390]) {
  test(`document glass stays stable and closed dialogs never reenter layout at ${width}px`, async ({
    page,
    request,
  }) => {
    const name = `Dialog surfaces ${width}`;
    const { id } = await (await request.post('/api/projects', { data: { name } })).json();
    try {
      await page.setViewportSize({ width, height: 1000 });
      await documents(page, id);
      await page.goto(`/projects/${id}?open=documents`);
      await page
        .getByRole('button', { name: /policy\.md/ })
        .first()
        .click();
      await expect(page.getByRole('heading', { name: 'policy.md', exact: true })).toBeVisible();
      const stage = page.locator('dialog.sources-modal-stage');
      const panel = stage.locator('.documents-detail-panel');
      await expect(panel).toBeVisible();
      const frames = await stage.evaluate(async (dialog) => {
        const snapshots = [];
        for (let i = 0; i < 8; i++) {
          await new Promise(requestAnimationFrame);
          const glass = dialog.querySelector('.documents-detail-panel')!;
          snapshots.push(
            [dialog, glass].map((el) => {
              const style = getComputedStyle(el);
              return {
                opacity: style.opacity,
                animation: style.animationName,
                willChange: style.willChange,
              };
            }),
          );
        }
        return snapshots;
      });
      for (const frame of frames)
        for (const surface of frame) {
          expect(surface.opacity).toBe('1');
          expect(surface.animation).toBe('none');
          expect(surface.willChange).not.toContain('opacity');
        }
      // Native close removes [open] before React's queued close handler runs. Inspect
      // this exact boundary as well as the following painted frames.
      await stage.evaluate((dialog) => {
        document.documentElement.dataset.closedFlashes = '0';
        const inspect = () => {
          if (!(dialog as HTMLDialogElement).open && getComputedStyle(dialog).display !== 'none') {
            document.documentElement.dataset.closedFlashes = String(
              Number(document.documentElement.dataset.closedFlashes) + 1,
            );
          }
        };
        const observer = new MutationObserver(inspect);
        observer.observe(dialog, { attributes: true, attributeFilter: ['open', 'class'] });
        let count = 0;
        const frame = () => {
          inspect();
          if (++count < 20) requestAnimationFrame(frame);
          else observer.disconnect();
        };
        requestAnimationFrame(frame);
      });
      await page.keyboard.press('Escape');
      await expect(page.locator('dialog[open]')).toHaveCount(0);
      await page.waitForTimeout(400);
      expect(await page.evaluate(() => document.documentElement.dataset.closedFlashes)).toBe('0');
      await page.screenshot({ path: `/tmp/knoria-dialog-closed-${width}.png` });
    } finally {
      await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
    }
  });
}

for (const width of [768, 390]) {
  test(`a document opened at ${width}px takes the window, its close always in reach`, async ({
    page,
    request,
  }) => {
    const name = `Narrow document ${width}`;
    const { id } = await (await request.post('/api/projects', { data: { name } })).json();
    try {
      await page.setViewportSize({ width, height: 844 });
      await documents(page, id);
      await page.goto(`/projects/${id}?open=documents`);
      const row = page.getByRole('button', { name: /policy\.md/ }).first();
      await row.click();
      await expect(page.getByRole('heading', { name: 'policy.md', exact: true })).toBeVisible();
      const panel = page.locator('.documents-detail-panel');
      const close = panel.getByRole('button', { name: '문서 닫기', exact: true });
      await expect(row).toBeHidden();
      const inside = async () => {
        const [box, at] = [(await panel.boundingBox())!, (await close.boundingBox())!];
        expect(box.x).toBeGreaterThanOrEqual(0);
        expect(box.x + box.width).toBeLessThanOrEqual(width);
        expect(at.x + at.width).toBeLessThanOrEqual(box.x + box.width);
        expect(at.y).toBeGreaterThanOrEqual(box.y);
        expect(at.y + at.height).toBeLessThanOrEqual(box.y + 80);
      };
      await inside();
      // Nothing of it runs past the panel's right edge, and what was read is below the page.
      const detail = panel.locator('.document-detail');
      expect(await detail.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0);
      await expect(panel.getByText('A policy from the original document.')).toBeInViewport();
      await detail.evaluate((el) => el.scrollTo(0, el.scrollHeight));
      await expect(panel.getByRole('tab', { name: '연결', exact: true })).toBeInViewport();
      await inside();
      await close.click();
      await expect(row).toBeVisible();
    } finally {
      await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
    }
  });
}

test('the tabs of what was read from a document stand on one row, from the top of their panel', async ({
  page,
  request,
}) => {
  const name = 'Document tabs';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  try {
    await page.setViewportSize({ width: 1440, height: 900 });
    await documents(page, id);
    const evidence = { segment: 0, quote: 'policy', start: 0, end: 6, box: null };
    const link = { iri: null, by: 'none', reason: '', model_read: false, candidates: [] };
    const many = (count: number, item: (id: string) => object) =>
      Array.from({ length: count }, (_, i) => ({ id: `i${i}`, ...item(`i${i}`) }));
    await page.route(`**/api/projects/${id}/documents/d1/analysis*`, (route) =>
      route.fulfill({
        json: {
          document_id: 'd1',
          version: 1,
          created_at: '',
          model: 'test',
          prompt_version: 'test',
          summary: 'A source policy',
          entities: many(12, (own) => ({
            name: `Order ${own}`,
            aliases: [],
            concept: 'Order',
            proposed_concept: false,
            attributes: [],
            mentions: [evidence],
            link,
          })),
          relations: many(24, () => ({
            subject: 'i0',
            predicate: 'follows',
            proposed_predicate: false,
            label: 'follows',
            object: 'i1',
            evidence,
          })),
          statements: many(38, (own) => ({
            kind: 'rule',
            term: `Rule ${own}`,
            text: 'Only paid orders count.',
            entities: [],
            evidence,
          })),
          class_proposals: [],
          relation_proposals: [],
          rejected: [],
        },
      }),
    );
    await page.goto(`/projects/${id}?open=documents`);
    await page
      .getByRole('button', { name: /policy\.md/ })
      .first()
      .click();
    const panel = page.locator('.document-analysis');
    const tabs = panel.getByRole('tab');
    await expect(tabs).toHaveCount(7);
    await expect(tabs.filter({ hasText: '개체' })).toContainText('12');
    const tops = await tabs.evaluateAll((all) => all.map((tab) => tab.getBoundingClientRect().top));
    expect(new Set(tops).size).toBe(1);
    // No strip of another shade between the panel's edge and its tabs, at rest or scrolled.
    const gap = () =>
      panel.evaluate(
        (el) =>
          el.querySelector('[role=tablist]')!.getBoundingClientRect().top -
          el.getBoundingClientRect().top,
      );
    expect(Math.abs(await gap())).toBeLessThanOrEqual(1);
    await tabs.filter({ hasText: '정의' }).click();
    await panel.evaluate((el) => el.scrollTo(0, 500));
    await expect.poll(() => panel.evaluate((el) => el.scrollTop)).toBeGreaterThan(400);
    expect(Math.abs(await gap())).toBeLessThanOrEqual(1);
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});

test('at 1024px a document takes the place of its list, its pages as readable as what was read', async ({
  page,
  request,
}) => {
  const name = 'Tablet document';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  try {
    await page.setViewportSize({ width: 1024, height: 768 });
    await documents(page, id);
    await page.goto(`/projects/${id}?open=documents`);
    const row = page.getByRole('button', { name: /policy\.md/ }).first();
    await row.click();
    const panel = page.locator('.documents-detail-panel');
    await expect(panel.getByText('A policy from the original document.')).toBeVisible();
    await expect(row).toBeHidden();
    // Side by side, neither squeezed: beside the list, the pages were 50px wide here.
    const pages = (await panel.locator('.document-viewer').boundingBox())!;
    const read = (await panel.locator('.document-analysis').boundingBox())!;
    expect(pages.width).toBeGreaterThan(400);
    expect(read.width).toBeGreaterThanOrEqual(380);
    expect(read.x).toBeGreaterThan(pages.x + pages.width);
    expect(Math.abs(read.y - pages.y)).toBeLessThanOrEqual(1);
    const cut = await panel
      .locator('.viewer-tools button')
      .evaluateAll((all) => all.filter((button) => button.scrollWidth > button.clientWidth).length);
    expect(cut).toBe(0);
    await panel.getByRole('button', { name: '문서 닫기', exact: true }).click();
    await expect(row).toBeVisible();
    // With room for both (from 1241px), the list stays beside the document.
    await page.setViewportSize({ width: 1440, height: 900 });
    await row.click();
    await expect(panel).toBeVisible();
    await expect(row).toBeVisible();
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});

test('the list of documents stands on the left edge of its tools', async ({ page, request }) => {
  const name = 'Document list edge';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  try {
    await documents(page, id);
    await page.goto(`/projects/${id}?open=documents`);
    const list = (await page.locator('.document-list').first().boundingBox())!;
    const tools = (await page.locator('.documents-toolbar').boundingBox())!;
    expect(Math.abs(list.x - tools.x)).toBeLessThanOrEqual(1);
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});

for (const language of ['ko', 'en', 'ja'])
  test(`in ${language} the documents are searched beside an open one in words, not at a magnifier`, async ({
    page,
    request,
  }) => {
    const name = `Document search ${language}`;
    const { id } = await (await request.post('/api/projects', { data: { name } })).json();
    try {
      await page.setViewportSize({ width: 1440, height: 1000 });
      await page.addInitScript((value) => localStorage.setItem('knoria.language', value), language);
      await documents(page, id);
      await page.goto(`/projects/${id}?open=documents`);
      await page
        .getByRole('button', { name: /policy\.md/ })
        .first()
        .click();
      await expect(page.locator('.documents-detail-panel')).toBeVisible();
      const search = page.locator('.documents-toolbar').getByRole('searchbox');
      const room = await search.evaluate((input: HTMLInputElement) => {
        const pen = document.createElement('canvas').getContext('2d')!;
        pen.font = getComputedStyle(input).font;
        return input.clientWidth - pen.measureText(input.placeholder).width;
      });
      expect(room).toBeGreaterThan(0);
    } finally {
      await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
    }
  });

test('resizing under a modal keeps an opaque frozen backdrop and resumes on close', async ({
  page,
  request,
}) => {
  const name = 'Frozen backdrop resize';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto(`/projects/${id}`);
    const canvas = page.locator('canvas.aurora-field');
    const alpha = () =>
      canvas.evaluate(
        (el: HTMLCanvasElement) =>
          el
            .getContext('2d')!
            .getImageData(Math.floor(el.width / 2), Math.floor(el.height / 2), 1, 1).data[3],
      );
    await expect.poll(alpha).toBe(255);
    await page.getByRole('button', { name: '소스 보기', exact: true }).click();
    await expect(page.locator('dialog[open]')).toHaveCount(1);
    for (const width of [1180, 1600, 1440]) {
      const previousWidth = await canvas.evaluate((el: HTMLCanvasElement) => el.width);
      await page.setViewportSize({ width, height: 900 });
      await expect
        .poll(() => canvas.evaluate((el: HTMLCanvasElement) => el.width))
        .not.toBe(previousWidth);
      expect(await alpha()).toBe(255);
      const frozen = await canvas.evaluate((el: HTMLCanvasElement) => el.toDataURL());
      await page.waitForTimeout(180);
      expect(await canvas.evaluate((el: HTMLCanvasElement) => el.toDataURL())).toBe(frozen);
    }
    const before = await canvas.evaluate((el: HTMLCanvasElement) => el.toDataURL());
    await page.keyboard.press('Escape');
    await expect
      .poll(() => canvas.evaluate((el: HTMLCanvasElement) => el.toDataURL()))
      .not.toBe(before);
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});

test('the document panel actually blurs the page behind its fixed glass', async ({
  page,
  request,
  browserName,
}) => {
  test.skip(browserName === 'firefox', 'Without a screen it draws no blur behind anything.');
  const name = 'Document backdrop blur';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await documents(page, id);
    await page.goto(`/projects/${id}?open=documents`);
    await page
      .getByRole('button', { name: /policy\.md/ })
      .first()
      .click();
    const panel = page.locator('.documents-detail-panel');
    await expect(panel).toBeVisible();
    await page.evaluate(() => {
      const backdrop = document.createElement('div');
      backdrop.style.cssText =
        'position:fixed;inset:0;z-index:9999;pointer-events:none;background:repeating-linear-gradient(0deg,#fff 0 24px,#000 24px 48px)';
      document.body.append(backdrop);
    });
    const bounds = (await panel.boundingBox())!;
    const clip = {
      x: Math.floor(bounds.x + bounds.width - 18),
      y: Math.floor(bounds.y + bounds.height / 2),
      width: 8,
      height: 144,
    };
    async function variation(image: Buffer) {
      return page.evaluate(async (encoded) => {
        const image = new Image();
        image.src = `data:image/png;base64,${encoded}`;
        await image.decode();
        const canvas = document.createElement('canvas');
        canvas.width = image.width;
        canvas.height = image.height;
        const ctx = canvas.getContext('2d')!;
        ctx.drawImage(image, 0, 0);
        const data = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
        const values = [];
        for (let i = 0; i < data.length; i += 4)
          values.push((data[i] + data[i + 1] + data[i + 2]) / 3);
        const mean = values.reduce((a, b) => a + b, 0) / values.length;
        return Math.sqrt(values.reduce((a, b) => a + (b - mean) ** 2, 0) / values.length);
      }, image.toString('base64'));
    }
    const blurred = await variation(await page.screenshot({ clip }));
    await panel.evaluate((el: HTMLElement) => {
      el.style.backdropFilter = 'none';
    });
    const unblurred = await variation(await page.screenshot({ clip }));
    expect(unblurred).toBeGreaterThan(3);
    expect(blurred).toBeLessThan(unblurred * 0.5);
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});
