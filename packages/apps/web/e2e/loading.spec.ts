import { expect, test } from '@playwright/test';
import { readFileSync } from 'node:fs';
import type { E2eBundleOwnership } from '../e2e-build';

// What the browser fetches for a screen: a page's code when the page is first visited,
// and the SQL formatter, highlighter and markdown parser only where they are shown.
// The build records actual module ownership, including code folded into the entry.
test('the list of projects fetches neither the project page nor the SQL and markdown code', async ({
  page,
  request,
}) => {
  const ownership = JSON.parse(
    readFileSync(new URL('../.e2e-dist/e2e-bundle-ownership.json', import.meta.url), 'utf8'),
  ) as E2eBundleOwnership;
  const projectChunks = new Set(ownership.chunks.projectPage);
  const projectAreaChunks = new Set(ownership.chunks.projectArea);
  const heavyChunks = new Set([
    ...ownership.chunks.sqlFormatter,
    ...ownership.chunks.highlighter,
    ...ownership.chunks.markdown,
  ]);
  const fetched: string[] = [];
  let projectId: string | undefined;
  page.on('request', (r) => fetched.push(new URL(r.url()).pathname.slice(1)));
  try {
    await page.goto('/');
    await expect(page.getByRole('button', { name: '첫 프로젝트 만들기' })).toBeVisible();
    expect(fetched.filter((file) => projectAreaChunks.has(file))).toEqual([]);
    expect(fetched.filter((file) => heavyChunks.has(file))).toEqual([]);

    // A project opened: its page comes, still without SQL or markdown until one is shown.
    const made = await request.post('/api/projects', {
      data: { name: 'e2e loading', description: '' },
    });
    projectId = (await made.json()).id;
    await page.goto(`/projects/${projectId}`);
    await expect(page.getByLabel('질문', { exact: true })).toBeVisible();
    expect(fetched.some((file) => projectChunks.has(file))).toBe(true);
    expect(fetched.filter((file) => heavyChunks.has(file))).toEqual([]);
  } finally {
    if (projectId) {
      const gone = await request.delete(`/api/projects/${projectId}`, {
        data: { confirm: 'e2e loading' },
      });
      expect(gone.ok()).toBe(true);
    }
  }
});

test('before the list of projects comes, its indicator is in the middle of the page below the header', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  // The list held back: the page waits on it.
  await page.route('**/api/projects', () => {});
  await page.goto('/');
  const loader = page.getByRole('status').filter({ hasText: '프로젝트를 불러오는 중' });
  await expect(loader).toBeVisible();
  const box = (await loader.boundingBox())!;
  const header = (await page.locator('.global-header').boundingBox())!;
  const middle = { x: 1440 / 2, y: (header.height + 900) / 2 };
  expect(Math.abs(box.x + box.width / 2 - middle.x)).toBeLessThan(4);
  expect(Math.abs(box.y + box.height / 2 - middle.y)).toBeLessThan(4);
});
