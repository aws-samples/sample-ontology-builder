import { createServer } from 'node:http';
import type { AddressInfo } from 'node:net';
import { expect, test, type Page } from '@playwright/test';
import { oneAnswer } from './one-answer';

// An answer keeps its first 1,000 rows. One the screen cut so is downloaded whole: every row is
// read again into a file by the server, which the screen waits for, says how it goes, and saves.

const NAME = 'e2e answer download';
const SHOWN = 1000;
const ALL = 1500;
let id = '';
test.beforeEach(async ({ request }) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  id = (await made.json()).id;
});
test.afterEach(async ({ request }) => {
  await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
});

const rows = (count: number) =>
  Array.from({ length: count }, (_, i) => [`주문 ${i}, "가"`, String(9_007_199_254_740_993n)]);
const line = (row: string[]) => `"${row[0].replaceAll('"', '""')}",${row[1]}`;
const answered = { status: 'none', rows: null, size_bytes: null, url: '', filename: '', error: '' };
const refused =
  '[full_result.unproved] 이 답의 SQL로 모든 행을 빠짐없이 다시 조회할 수 있다고 확인하지 못해 전체 결과를 만들지 않습니다.';

/** A list of 1,500 orders the screen shows the first 1,000 of, its details open. */
async function cut(page: Page) {
  await oneAnswer(page, id, {
    question: '모든 주문의 번호',
    message: '주문은 모두 1,500건입니다.',
    columns: ['주문', '번호'],
    types: ['varchar', 'bigint'],
    figures: 0,
    rows: rows(SHOWN),
    more: {
      total_rows: ALL,
      notes: [
        { code: 'answer.truncated', params: { limit: SHOWN }, text: '' },
        { code: 'answer.rows_counted', params: { total: '1,500', limit: '1,000' }, text: '' },
      ],
    },
  });
  await page.locator('.answer-evidence > button').first().click();
  const desk = page.locator('.answer-explorer');
  await expect(desk.locator('.answer-explorer-tools')).toBeVisible();
  return desk;
}

/** Where the file is kept: another origin, which answers its address as an attachment. */
async function kept(filename: string, body: string) {
  const server = createServer((_, response) => {
    response.writeHead(200, {
      'content-type': 'text/csv; charset=utf-8',
      'content-disposition': `attachment; filename*=UTF-8''${encodeURIComponent(filename)}`,
    });
    response.end(body);
  });
  await new Promise<void>((listening) => server.listen(0, '127.0.0.1', listening));
  const url = `http://127.0.0.1:${(server.address() as AddressInfo).port}/rows.csv?signed=1`;
  return { url, close: () => server.close() };
}

test('every row of a cut answer is made, waited for and saved, from the keyboard', async ({
  page,
}) => {
  const filename = '모든 주문의 번호.csv';
  const file = await kept(filename, '\uFEFF주문,번호\n' + rows(ALL).map(line).join('\n'));
  const calls: string[] = [];
  let made = false;
  await page.route(`**/api/projects/${id}/questions/result-1/full-result`, async (route) => {
    const method = route.request().method();
    calls.push(method);
    if (method === 'POST') expect(route.request().postDataJSON().columns).toEqual(['주문', '번호']);
    await route.fulfill({
      status: method === 'POST' ? 202 : 200,
      json: made
        ? {
            ...answered,
            status: 'ready',
            rows: ALL,
            url: file.url,
            filename,
          }
        : { ...answered, status: 'running' },
    });
  });
  const desk = await cut(page);
  const address = page.url();
  const button = desk.getByRole('button', { name: '전체 1,500행 내려받기' });
  await expect(button).toBeInViewport();
  await expect(desk.getByRole('button', { name: /CSV 받기/ })).toHaveCount(0);

  await button.focus();
  await page.keyboard.press('Enter');
  const said = desk.locator('.answer-whole-said');
  await expect(said).toContainText('전체 결과를 만들고 있습니다');
  await expect(button).toBeFocused();
  await expect(button).toHaveAttribute('aria-disabled', 'true');
  const stop = said.getByRole('button', { name: '중지' });
  await expect(stop).toBeInViewport();

  const saving = page.waitForEvent('download');
  made = true;
  const download = await saving;
  // (WebKit names it as a Mac's disk would, its letters taken apart.)
  expect(download.suggestedFilename().normalize()).toBe(filename);
  const text = Buffer.concat(await (await download.createReadStream()).toArray()).toString('utf-8');
  expect(text.split('\n')).toHaveLength(ALL + 1);
  expect(text.split('\n').at(-1)).toBe('"주문 1499, ""가""",9007199254740993');
  await expect(said).toContainText('1,500행을 파일에 담았습니다');
  await expect(stop).toHaveCount(0);
  // The page the address was opened from is still there, and asks nothing more.
  expect(page.url()).toBe(address);
  await expect(desk).toBeVisible();
  const asked = calls.length;
  await page.waitForTimeout(2_500);
  expect(calls).toHaveLength(asked);
  file.close();
});

for (const language of ['ko', 'en', 'ja'] as const) {
  for (const width of [1440, 390]) {
    test(`with no whole result it says why and gives the rows shown: ${language}, ${width}px`, async ({
      page,
    }) => {
      const words = {
        ko: ['전체 1,500행 내려받기', '확인하지 못해', '보이는 1,000행만 받기'],
        en: ['Download all 1,500 rows', 'could not confirm', 'Download only the 1,000 rows shown'],
        ja: ['全 1,500 行をダウンロード', '確認できない', '表示中の 1,000 行だけをダウンロード'],
      }[language];
      await page.addInitScript((l) => localStorage.setItem('knoria.language', l), language);
      await page.setViewportSize({ width, height: 844 });
      await page.route(`**/api/projects/${id}/questions/result-1/full-result`, (route) =>
        route.fulfill({ status: 409, json: { detail: refused } }),
      );
      const desk = await cut(page);
      await desk.getByRole('button', { name: words[0] }).click();
      await expect(desk.getByRole('status').filter({ hasText: words[1] })).toBeVisible();
      const shown = desk.getByRole('button', { name: words[2] });
      await expect(shown).toBeInViewport();
      // Nothing of it reaches past the desk's edge, however long its words are.
      const past = await desk.locator('.answer-explorer-tools').evaluate((tools) => {
        const edge = tools.getBoundingClientRect().right;
        return [...tools.querySelectorAll('button, p')].map(
          (part) => part.getBoundingClientRect().right - edge,
        );
      });
      expect(Math.max(...past)).toBeLessThanOrEqual(0);
      const [download] = await Promise.all([page.waitForEvent('download'), shown.click()]);
      const bytes = await (await download.createReadStream()).toArray();
      expect(Buffer.concat(bytes).toString('utf-8').split('\n')).toHaveLength(SHOWN + 1);
    });
  }
}
