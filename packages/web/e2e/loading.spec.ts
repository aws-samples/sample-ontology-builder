import { expect, test } from '@playwright/test';

// What the browser fetches for a screen: a page's code when the page is first visited,
// and the SQL formatter, highlighter and markdown parser only where they are shown.
// As the dev server names them too (highlight.js is "highlight__js_…" there).
const HEAVY = ['sql-formatter', 'highlight', 'react-markdown'];

test('the list of projects fetches neither the project page nor the SQL and markdown code', async ({
  page,
  request,
}) => {
  const fetched: string[] = [];
  page.on('request', (r) => fetched.push(r.url()));
  await page.goto('/');
  await expect(page.getByRole('button', { name: '첫 프로젝트 만들기' })).toBeVisible();
  const heavy = (urls: string[]) => urls.filter((u) => HEAVY.some((h) => u.includes(h)));
  expect(fetched.filter((u) => u.includes('pages/project/'))).toEqual([]);
  expect(heavy(fetched)).toEqual([]);

  // A project opened: its page comes, still without SQL or markdown until one is shown.
  const made = await request.post('/api/projects', {
    data: { name: 'e2e loading', description: '' },
  });
  const { id } = await made.json();
  await page.goto(`/projects/${id}`);
  await expect(page.getByLabel('질문', { exact: true })).toBeVisible();
  expect(fetched.some((u) => u.includes('pages/project/ProjectPage'))).toBe(true);
  expect(heavy(fetched)).toEqual([]);
  const gone = await request.delete(`/api/projects/${id}`, { data: { confirm: 'e2e loading' } });
  expect(gone.ok()).toBe(true);
});
