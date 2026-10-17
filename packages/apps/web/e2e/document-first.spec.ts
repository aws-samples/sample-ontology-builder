import { expect, test } from '@playwright/test';

for (const width of [1440, 390]) {
  test(`document knowledge starts without database tables at ${width}px`, async ({
    page,
    request,
  }) => {
    const name = `Document knowledge ${width}`;
    const created = await request.post('/api/projects', { data: { name } });
    const { id } = await created.json();
    try {
      const proposed = await request.post(`/api/projects/${id}/knowledge/changes`, {
        data: {
          title: 'Document concepts and relationship',
          changes: [
            {
              kind: 'concept.add',
              name: 'customer',
              label: '고객',
              description: '자료에 정의된 고객',
            },
            {
              kind: 'concept.add',
              name: 'product',
              label: '상품',
              description: '자료에 정의된 상품',
            },
            {
              kind: 'relation_type.add',
              relation: {
                name: 'buys',
                label: '구매한다',
                description: '고객이 상품을 구매한다',
                domain: 'customer',
                range: 'product',
                source: 'reviewed material',
              },
            },
          ],
        },
      });
      expect(proposed.ok()).toBe(true);
      const change = await proposed.json();
      await page.setViewportSize({ width, height: 900 });
      await page.route(`**/api/projects/${id}/document-collections`, (route) =>
        route.fulfill({
          json: {
            collections: [
              {
                id: 'collection',
                name: 'Website',
                active_import: 'import',
                pending_import: '',
                documents: 2,
                import: { id: 'import', phase: 'review', total: 2, completed: 2, failed: 0 },
              },
            ],
          },
        }),
      );
      await page.goto(`/projects/${id}?open=knowledge`);
      await expect(
        page.getByRole('heading', { name: '문서와 웹사이트로 지식을 시작하세요' }),
      ).toBeVisible();
      await page.getByRole('button', { name: '검토할 지식 보기', exact: true }).click();
      await expect(page.getByRole('dialog', { name: '검토 대기 제안', exact: true })).toBeVisible();
      await expect(
        page
          .getByRole('dialog', { name: '검토 대기 제안', exact: true })
          .getByText('Document concepts and relationship')
          .first(),
      ).toBeVisible();
      const impact = await request.post(`/api/projects/${id}/knowledge/impact`, {
        data: { applies: [change.id], run: false },
      });
      expect(impact.ok()).toBe(true);
      const reading = await impact.json();
      expect(reading.base_version).toBe(0);
      const applied = await request.post(
        `/api/projects/${id}/knowledge/changes/${change.id}/apply`,
        {
          data: {
            base_version: 0,
            impact_token: reading.impact_token,
            acknowledge_unverified: true,
          },
        },
      );
      expect(applied.ok()).toBe(true);
      await page.reload();
      await expect(page.getByRole('button', { name: '개념 고객', exact: true })).toBeVisible();
      await expect(page.getByRole('button', { name: '개념 상품', exact: true })).toBeVisible();
      await page.getByRole('button', { name: '개념 고객', exact: true }).click();
      await expect(page.getByText(/자료에서 정의한 개념입니다/)).toBeVisible();
      await page.screenshot({ path: `../../../docs/local/ui-review/document-first-${width}.png` });
      await page.keyboard.press('Escape');
      await expect(page.getByRole('textbox', { name: '질문', exact: true })).toBeEnabled();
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
