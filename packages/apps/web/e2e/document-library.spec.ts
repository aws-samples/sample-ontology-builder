import { expect, test } from '@playwright/test';

for (const viewport of [
  { width: 1440, height: 1000 },
  { width: 390, height: 844 },
]) {
  test(`files, folders and websites share a library at ${viewport.width}px`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize(viewport);
    const name = `Document library ${viewport.width}`;
    const created = await request.post('/api/projects', { data: { name } });
    const { id } = await created.json();
    try {
      const item = {
        id: 'site-import',
        collection_id: 'site-collection',
        version: 1,
        phase: 'review',
        total: 2854,
        completed: 2854,
        failed: 0,
        unchanged: 0,
        error: '',
        warnings: [],
        change_ids: [],
      };
      const collection = {
        id: item.collection_id,
        name: 'Website documentation',
        active_import: item.id,
        pending_import: '',
        documents: 2854,
        import: item,
      };
      const folder = { ...collection, id: 'folder', name: 'Team folder', documents: 1 };
      const file = {
        id: 'standalone',
        project_id: id,
        name: 'Notes.md',
        media_type: 'text/markdown',
        connection_material: false,
        status: 'analyzed',
        stage: 'done',
        size: 12,
        uploaded_at: '2026-10-01T00:00:00Z',
        segments: 1,
        extracted: 1,
        analysis_version: 1,
        error: '',
      };
      const pages = Array.from({ length: 2854 }, (_, i) => ({
        ...file,
        id: `page-${i}`,
        name: `page-${i}.md`,
        source: { collection_id: collection.id },
      }));
      let releaseList!: () => void;
      const listReady = new Promise<void>((resolve) => (releaseList = resolve));
      await page.route(`**/api/projects/${id}/web-sources`, async (route) => {
        await listReady;
        await route.fulfill({
          json: {
            sources: [
              {
                id: 'site',
                start_url: 'https://docs.example.com/',
                phase: 'imported',
                collection_id: collection.id,
                import_id: item.id,
              },
            ],
          },
        });
      });
      await page.route(`**/api/projects/${id}/document-collections`, (route) =>
        route.fulfill({ json: { collections: [collection, folder] } }),
      );
      await page.route(`**/api/projects/${id}/web-sources/site?*`, (route) =>
        route.fulfill({
          json: {
            source: {
              id: 'site',
              start_url: 'https://docs.example.com/',
              phase: 'imported',
              collection_id: collection.id,
              import_id: item.id,
              summary_key: 'saved',
            },
          },
        }),
      );
      const summaryRequests: string[] = [];
      await page.route(`**/api/projects/${id}/web-sources/site/summary?*`, (route) => {
        const params = new URL(route.request().url()).searchParams;
        const section = params.get('section') ?? '';
        const offset = Number(params.get('offset') ?? 0);
        summaryRequests.push(`${section}:${offset}`);
        return route.fulfill({
          json: {
            sections: [
              { id: '', name: '', total: 13 },
              ...Array.from({ length: 49 }, (_, index) => ({
                id: `admin/section-${index}`,
                name: `admin/section-${index}`,
                pages: 12,
                total: 1,
              })),
            ],
            section,
            offset,
            total: section ? 1 : 13,
            items: section
              ? [{ text: `Section ${section.split('-').at(-1)} finding.`, links: [] }]
              : Array.from({ length: Math.min(6, 13 - offset) }, (_, i) => ({
                  text: `Overview finding ${offset + i + 1}.`,
                  links: [`https://docs.example.com/guide-${offset + i}`],
                })),
          },
        });
      });
      await page.route(`**/api/projects/${id}/documents?*`, (route) =>
        route.fulfill({
          json: {
            documents: [
              file,
              ...pages,
              { ...file, id: 'folder-file', source: { collection_id: folder.id } },
            ],
          },
        }),
      );
      let releaseContents!: () => void;
      const detailRequests: string[] = [];
      const contentsReady = new Promise<void>((resolve) => (releaseContents = resolve));
      await page.route(
        `**/api/projects/${id}/document-collections/imports/${item.id}**`,
        async (route) => {
          await contentsReady;
          const url = new URL(route.request().url());
          if (url.pathname.endsWith('/records')) {
            detailRequests.push('records');
            return route.fulfill({
              json: {
                columns: [
                  'path',
                  'title',
                  'sourceUrl',
                  'lastmod',
                  'menuPath',
                  'breadcrumb',
                  'tier',
                ],
                rows: Array.from({ length: 50 }, (_, index) => ({
                  path: `admin/guide-${index}.md`,
                  title: `Guide ${index}`,
                  sourceUrl: `https://docs.example.com/admin/long-guide-path-${index}/`,
                  lastmod: '2026-10-01',
                  menuPath: 'Admin > Getting started',
                  breadcrumb: 'Home > Admin > Getting started',
                  tier: 'B',
                })),
                total: 100,
              },
            });
          }
          if (url.searchParams.get('part') === 'summary') {
            detailRequests.push('summary');
            return route.fulfill({
              json: {
                summary: { documents: 2854, conflicts: 0, types: { guide: 20 } },
                items: [
                  { document_id: 'page-0', title: 'Summary page', summary: 'A concise summary.' },
                ],
                total: 1,
              },
            });
          }
          if (url.searchParams.get('part') === 'proposals') {
            detailRequests.push('proposals');
            return route.fulfill({ json: { review_registry: true, items: [], total: 0 } });
          }
          await route.fulfill({
            json: {
              collection,
              import: item,
              items: [
                {
                  document_id: pages[0].id,
                  path: pages[0].name,
                  title: 'Getting started',
                  change: 'new',
                  metadata: {},
                  document: pages[0],
                },
              ],
              total: 2854,
              directories: [],
              tables: [{ path: 'index.csv', columns: ['path', 'title'], rows: 100 }],
              counts: { new: 2854, changed: 0, unchanged: 0 },
            },
          });
        },
      );
      const cases = Array.from({ length: 30 }, (_, index) => ({
        id: `case-${index}`,
        target: index === 0 ? 'Knox Manage 등록' : `문서에서 발견한 개념 ${index}`,
        question: index === 0 ? 'Knox Manage 등록에 어떤 정의를 사용할까요?' : `개념 ${index} 검토`,
        state: 'open',
        revision: 1,
        candidates: 2,
      }));
      const caseReads: string[] = [];
      let toolsReads = 0;
      let automationPreviewed = false;
      await page.route(`**/api/projects/${id}/knowledge/review/tools-context?*`, (route) => {
        toolsReads += 1;
        return route.fulfill({
          json: {
            definitions: {
              concepts: Array.from({ length: 20 }, (_, index) => ({
                name: `concept-${index}`,
                label: `검토한 개념 ${index + 1}`,
              })),
            },
            labels: [],
            next: null,
          },
        });
      });
      await page.route(`**/api/projects/${id}/knowledge/review/automation`, (route) =>
        route.fulfill({
          json: { revision: 1, policy: { enabled: true, evaluation_key: 'reviewed' } },
        }),
      );
      await page.route(`**/api/projects/${id}/knowledge/review/automation/run`, (route) => {
        automationPreviewed = route.request().postDataJSON().dry_run === true;
        return route.fulfill({ json: { applied: 0, items: [] } });
      });
      await page.route(`**/api/projects/${id}/knowledge/review/cases?*`, (route) =>
        route.fulfill({ json: { items: cases, next: null } }),
      );
      await page.route(`**/api/projects/${id}/knowledge/review/cases/case-*`, (route) => {
        const url = new URL(route.request().url());
        if (url.pathname.endsWith('/history'))
          return route.fulfill({ json: { items: [], next: null } });
        caseReads.push(url.pathname);
        return route.fulfill({
          json: {
            case: cases[0],
            candidates: [
              {
                id: 'candidate-1',
                label: '기기 등록',
                status: 'open',
                semantic_revision: 1,
                support_revision: 1,
                supports: 3,
                contradictions: 0,
                value: { description: '기기를 조직에 등록하고 관리 정책을 적용하는 과정입니다.' },
              },
            ],
            next: null,
          },
        });
      });
      await page.goto(`/projects/${id}?open=documents`);
      const library = page.getByRole('dialog', { name: '문서', exact: true });
      const loading = library.getByRole('status').filter({ hasText: '문서를 불러오는 중' });
      await expect(loading.locator('.loader-mark')).toBeVisible();
      await library.evaluate((el) =>
        Promise.all(el.getAnimations().map((animation) => animation.finished)),
      );
      const listBounds = (await library.boundingBox())!;
      const area = (await library.locator('.document-library-scroll').boundingBox())!;
      const mark = (await loading.boundingBox())!;
      expect(Math.abs(mark.y + mark.height / 2 - area.y - area.height / 2)).toBeLessThan(4);
      releaseList();
      await expect(library.locator('.document-list > li')).toHaveCount(3);
      await expect(library.locator('.documents-count')).toHaveText('문서 3');
      await expect(
        page.getByRole('button', { name: '소스 보기', includeHidden: true }),
      ).toContainText('문서3');
      expect(await library.boundingBox()).toEqual(listBounds);
      await expect(library.getByRole('button', { name: /Notes.md/ })).toBeVisible();
      await expect(library.getByRole('button', { name: /Team folder/ })).toBeVisible();
      const reviewButton = library
        .getByRole('button', { name: '분석 지식 보기', exact: true })
        .first();
      const reviewBounds = (await reviewButton.boundingBox())!;
      const rowBounds = (await reviewButton.locator('..').boundingBox())!;
      expect(
        rowBounds.x + rowBounds.width - reviewBounds.x - reviewBounds.width,
      ).toBeGreaterThanOrEqual(16);
      await library.getByRole('button', { name: /Website documentation/ }).hover();
      const rowButton = (await library
        .getByRole('button', { name: /Website documentation/ })
        .boundingBox())!;
      expect(reviewBounds.y - rowButton.y - rowButton.height).toBeGreaterThanOrEqual(10);
      await library.getByRole('button', { name: /Website documentation/ }).click();
      const detail = page.getByRole('dialog', { name: collection.name, exact: true });
      const detailLoading = detail.getByRole('status');
      await expect(detailLoading.locator('.loader-mark')).toBeVisible();
      await detail.evaluate((el) =>
        Promise.all(el.getAnimations().map((animation) => animation.finished)),
      );
      const before = (await detail.boundingBox())!;
      const toolbar = (await detail.locator('.library-document-toolbar').boundingBox())!;
      const indicator = (await detailLoading.boundingBox())!;
      expect(
        Math.abs(indicator.x + indicator.width / 2 - before.x - before.width / 2),
      ).toBeLessThan(4);
      expect(
        Math.abs(
          indicator.y +
            indicator.height / 2 -
            (toolbar.y + toolbar.height + before.y + before.height) / 2,
        ),
      ).toBeLessThan(4);
      releaseContents();
      await expect(detail.getByText('Getting started')).toBeVisible();
      expect(await detail.boundingBox()).toEqual(before);
      expect(before.y + before.height).toBeLessThanOrEqual(viewport.height);
      expect(await detail.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
      if (viewport.width > 700) {
        const actions = await detail.locator('.collection-actions > button').all();
        expect(actions).toHaveLength(2);
        const left = (await actions[0].boundingBox())!;
        const right = (await actions[1].boundingBox())!;
        expect(Math.abs(left.y - right.y)).toBeLessThan(2);
        expect(right.x).toBeGreaterThan(left.x + left.width);
      }
      await detail.getByRole('button', { name: '웹사이트 관리' }).click();
      await expect(detail.getByText('Overview finding 1.')).toBeVisible();
      await expect(detail.locator('.web-summary-findings > li')).toHaveCount(6);
      const footer = detail.locator('.web-summary-footer');
      await expect(footer).toBeVisible();
      const footerBefore = await footer.boundingBox();
      await detail.locator('.web-summary-content').evaluate((el) => {
        el.scrollTop = el.scrollHeight;
      });
      expect(await footer.boundingBox()).toEqual(footerBefore);
      expect(
        await detail.evaluate(
          (el) => el.scrollWidth <= el.clientWidth && el.scrollHeight <= el.clientHeight,
        ),
      ).toBe(true);
      await footer.getByRole('button', { name: '다음 쪽' }).click();
      await expect(detail.getByText('Overview finding 7.')).toBeVisible();
      await detail.getByRole('searchbox', { name: '섹션 찾기' }).fill('section-48');
      await detail
        .getByRole('navigation', { name: '섹션' })
        .getByRole('button', { name: /section-48/ })
        .click();
      await expect(detail.getByText('Section 48 finding.')).toBeVisible();
      expect(summaryRequests).toEqual([':0', ':6', 'admin/section-48:0']);
      await expect(footer.getByRole('button', { name: '이전 쪽' })).toBeDisabled();
      expect(await detail.boundingBox()).toEqual(before);
      await detail.getByRole('button', { name: '페이지 보기' }).click();
      await expect(detail.getByText('Getting started')).toBeVisible();
      expect(detailRequests).toEqual([]);
      await detail.getByRole('button', { name: '내용 검색', exact: true }).click();
      await expect(detail.locator('.collection-empty-state')).toBeVisible();
      await expect(detail.getByText(/올리지 않는 파일/)).toHaveCount(0);
      expect(detailRequests).toEqual([]);
      await detail.getByRole('button', { name: '묶음 요약', exact: true }).click();
      await expect(detail.getByText('A concise summary.')).toBeVisible();
      expect(detailRequests).toEqual(['summary']);
      await detail.getByRole('button', { name: '구조화 데이터', exact: true }).click();
      await expect(detail.getByRole('cell', { name: 'Guide 0', exact: true })).toBeVisible();
      expect(detailRequests).toEqual(['summary', 'records']);
      const grid = detail.locator('.collection-table');
      const header = grid.getByRole('columnheader', { name: 'path', exact: true });
      const headerTop = (await header.boundingBox())!.y;
      const pagerTop = (await detail.locator('.collection-pager').boundingBox())!.y;
      await grid.evaluate((el) => {
        el.scrollTop = 300;
      });
      expect(Math.abs((await header.boundingBox())!.y - headerTop)).toBeLessThan(2);
      expect((await detail.locator('.collection-pager').boundingBox())!.y).toBe(pagerTop);
      expect(await detail.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
      await detail.locator(':scope > .dialog-close').click();
      await library.getByRole('button', { name: '분석 지식 보기', exact: true }).first().click();
      await expect(detail.locator('.source-knowledge-view')).toBeVisible();
      await detail.getByRole('button', { name: '판단할 사항', exact: true }).click();
      await expect(detail.locator('.knowledge-review-inbox')).toBeVisible();
      const reviewCases = detail.getByRole('list', { name: '검토 항목' });
      await expect(reviewCases.locator('li')).toHaveCount(30);
      expect(caseReads).toHaveLength(0);
      expect(await reviewCases.evaluate((el) => el.scrollHeight > el.clientHeight)).toBe(true);
      await reviewCases.getByRole('button', { name: /Knox Manage 등록/ }).click();
      await expect(
        detail.getByText('기기를 조직에 등록하고 관리 정책을 적용하는 과정입니다.'),
      ).toBeVisible();
      expect(caseReads).toHaveLength(1);
      expect(await detail.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
      await detail.screenshot({
        path: `../../../docs/local/ui-review/review-inbox-${viewport.width}.png`,
      });
      await detail.getByLabel('판단 이유').fill('작성 중인 판단을 유지합니다.');
      const workspaceBefore = (await detail.locator('.knowledge-review-workspace').boundingBox())!;
      expect(toolsReads).toBe(0);
      await detail.getByRole('button', { name: '평가·자동화·에셋' }).click();
      const tools = page.getByRole('dialog', { name: '평가·자동화·에셋', exact: true });
      await expect(tools.getByText('검토한 개념 20', { exact: true })).toBeAttached();
      const dialogBounds = (await tools.boundingBox())!;
      expect(Math.abs(dialogBounds.x + dialogBounds.width / 2 - viewport.width / 2)).toBeLessThan(
        2,
      );
      expect(Math.abs(dialogBounds.y + dialogBounds.height / 2 - viewport.height / 2)).toBeLessThan(
        2,
      );
      const toolBody = tools.locator('.knowledge-review-tools-body');
      const toolBounds = (await toolBody.boundingBox())!;
      expect(await toolBody.evaluate((el) => el.scrollHeight > el.clientHeight)).toBe(true);
      if (viewport.width > 700) {
        expect((await detail.locator('.knowledge-review-workspace').boundingBox())!.height).toBe(
          workspaceBefore.height,
        );
      }
      // Wheel over the actual scroll area; do not rely on Playwright scrolling a button into view.
      await page.mouse.move(
        toolBounds.x + toolBounds.width / 2,
        toolBounds.y + toolBounds.height / 2,
      );
      for (let scroll = 0; scroll < 4; scroll++) await page.mouse.wheel(0, 1500);
      const preview = tools.getByRole('button', { name: '대상 수 확인', exact: true });
      await expect(preview).toBeInViewport({ ratio: 1 });
      await expect(tools.getByRole('button', { name: '검증된 근거 보강 실행' })).toBeInViewport({
        ratio: 1,
      });
      await preview.click();
      await expect.poll(() => automationPreviewed).toBe(true);
      await tools.screenshot({
        path: `../../../docs/local/ui-review/review-tools-${viewport.width}.png`,
      });
      await page.keyboard.press('Escape');
      await expect(tools).not.toBeVisible();
      await expect(detail.getByLabel('판단 이유')).toHaveValue('작성 중인 판단을 유지합니다.');
      await expect(detail).toBeVisible();
      await detail.getByRole('button', { name: '웹사이트 관리' }).click();
      await expect(
        detail.getByRole('button', { name: '분석 지식 보기', exact: true }),
      ).toBeVisible();
      await detail.getByRole('button', { name: '분석 지식 보기', exact: true }).click();
      await expect(detail.locator('.source-knowledge-view')).toBeVisible();
      await detail.locator(':scope > .dialog-close').click();
      await library.getByRole('button', { name: '문서 추가', exact: true }).click();
      const add = page.getByRole('dialog', { name: '문서 추가', exact: true });
      await expect(add.locator('.document-add-methods > button')).toHaveCount(3);
      await add.getByRole('button', { name: /^파일/ }).click();
      await expect(page.getByLabel('올릴 문서')).toBeAttached();
      await page
        .getByRole('dialog', { name: '문서 추가', exact: true })
        .locator(':scope > .dialog-close')
        .click();
      await library.getByRole('button', { name: '문서 추가', exact: true }).click();
      await add.getByRole('button', { name: /^웹사이트/ }).click();
      await expect(page.getByRole('textbox', { name: '시작 URL' })).toBeVisible();
    } finally {
      const gone = await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
      expect(gone.ok()).toBe(true);
    }
  });
}
