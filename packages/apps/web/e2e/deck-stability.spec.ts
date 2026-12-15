import { expectQuietDeck } from './conversation-navigation';
import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

test('an empty knowledge card stays settled through resize and returning to the window', async ({
  page,
  request,
}) => {
  const name = 'Empty knowledge card stability';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  let reads = 0;
  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.route(`**/api/projects/${id}/knowledge/pages*`, async (route) => {
      reads++;
      await new Promise((done) => setTimeout(done, 120));
      await route.fulfill({ status: 404, json: { detail: 'No knowledge yet' } });
    });
    await page.goto(`/projects/${id}`);
    const card = page.getByRole('button', { name: '지식 그래프 보기', exact: true });
    await expect(card).toContainText('분석이 끝나면 지식 그래프가 여기에 나타납니다.');
    await expect(card).not.toHaveAttribute('aria-busy', 'true');
    // StrictMode may abort its first mount. Resize/focus must add no reads after loading settles.
    const settledReads = reads;
    await page.evaluate(() => {
      const card = document.querySelector('.knowledge-deck .drill-card')!;
      document.documentElement.dataset.loadingFlashes = '0';
      new MutationObserver(() => {
        if (card.querySelector('.deck-loading')) {
          document.documentElement.dataset.loadingFlashes = String(
            Number(document.documentElement.dataset.loadingFlashes) + 1,
          );
        }
      }).observe(card, { childList: true, subtree: true, attributes: true });
    });
    for (const width of [1180, 1600, 1440]) {
      await page.setViewportSize({ width, height: 1000 });
      await page.evaluate(() => {
        Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'hidden' });
        document.dispatchEvent(new Event('visibilitychange'));
        Object.defineProperty(document, 'visibilityState', {
          configurable: true,
          value: 'visible',
        });
        document.dispatchEvent(new Event('visibilitychange'));
      });
      await page.waitForTimeout(180);
      await expect(card).not.toHaveAttribute('aria-busy', 'true');
    }
    expect(await page.evaluate(() => document.documentElement.dataset.loadingFlashes)).toBe('0');
    expect(reads).toBe(settledReads);
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});

test('initial loading reveals the settled empty deck once without pointer input', async ({
  page,
  request,
}) => {
  const name = 'Compact knowledge loading';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  let release!: () => void;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.route(`**/api/projects/${id}/knowledge/pages*`, async (route) => {
      await held;
      await route.fulfill({ status: 404, json: { detail: 'No knowledge yet' } });
    });
    await page.goto(`/projects/${id}`);
    await page.mouse.move(1430, 990);
    const card = page.getByRole('button', { name: '지식 그래프 보기', exact: true });
    await expectQuietDeck(page.locator('.knowledge-deck'));
    await expect(card).not.toContainText('분석이 끝나면');
    release();
    await expect(card).toContainText('분석이 끝나면 지식 그래프가 여기에 나타납니다.');
    for (const width of [1180, 1600, 1440]) {
      await page.setViewportSize({ width, height: 1000 });
      await page.mouse.move(width - 1, 990);
      await expect(card).not.toHaveAttribute('aria-busy', 'true');
      const height = (await card.boundingBox())!.height;
      await page.waitForTimeout(200);
      expect((await card.boundingBox())!.height).toBe(height);
    }
    await page.screenshot({ path: '/tmp/knoria-deck-stable.png' });
  } finally {
    release();
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});

test('background source refresh failure keeps settled figures without pointer input', async ({
  page,
  request,
}) => {
  const name = 'Background knowledge stability';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  let reads = 0;
  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.route(`**/api/projects/${id}/knowledge/source-graph?*`, (route) => {
      reads++;
      return reads === 1
        ? route.fulfill({
            json: {
              graph_revision: 'r1',
              canonical_version: null,
              has_usable_knowledge: true,
              indexed: { documents: 1, nodes: 2, edges: 1 },
              source_revisions: [],
              nodes: [],
              edges: [],
              next: null,
            },
          })
        : route.fulfill({ status: 503, json: { detail: 'Temporarily unavailable' } });
    });
    await page.goto(`/projects/${id}`);
    await page.mouse.move(1430, 990);
    const figures = page.locator('.knowledge-deck .deck-figure strong');
    await expect(figures).toHaveText(['2', '1', '1']);
    const before = await page.locator('.knowledge-deck').boundingBox();
    await expect.poll(() => reads, { timeout: 9000 }).toBeGreaterThan(1);
    await expect(figures).toHaveText(['2', '1', '1']);
    expect((await page.locator('.knowledge-deck').boundingBox())!.height).toBe(before!.height);
    await expect(page.locator('.deck-loading')).toHaveCount(0);
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});

test('refresh reveals the deck after realtime authority and keeps it during background reads', async ({
  page,
  request,
}) => {
  const name = 'Knowledge deck first authority';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  let acknowledge = () => {};
  let notify: (message: object) => void = () => {};
  let granted = false;
  let subscribed = false;
  let reads = 0;
  let releaseRead = () => {};
  let holdRead: Promise<void> | undefined;
  let releaseProject = () => {};
  let holdProject: Promise<void> | undefined;
  let checkingProject = false;
  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await showcase(page, id, { review: true });
    await page.route('**/config.json', (route) =>
      route.fulfill({ json: { auth: 'dev', realtime: true } }),
    );
    await page.route('**/api/realtime/ticket', (route) =>
      route.fulfill({
        json: {
          url: '/api/realtime/deck-test',
          ticket: 'ticket.deck-test',
          expires_at: Date.now() / 1000 + 3600,
        },
      }),
    );
    await page.routeWebSocket('**/api/realtime/deck-test', (socket) => {
      notify = (message) => socket.send(JSON.stringify(message));
      socket.onMessage((raw) => {
        const message = JSON.parse(String(raw));
        if (message.action === 'ping') notify({ type: 'pong' });
        if (message.action !== 'subscribe') return;
        subscribed = true;
        acknowledge = () => {
          granted = true;
          notify({
            type: 'subscribed',
            revision: message.revision,
            rejected: [],
            grants: { [id]: 'scope' },
          });
        };
        if (granted) acknowledge();
      });
    });
    await page.route(`**/api/projects/${id}/knowledge/pages`, async (route) => {
      reads++;
      if (holdRead) await holdRead;
      await route.fallback();
    });
    await page.route(`**/api/projects/${id}`, async (route) => {
      if (granted && holdProject) {
        checkingProject = true;
        await holdProject;
      }
      await route.fallback();
    });
    await page.goto(`/projects/${id}`);
    const title = page.locator('aside.conversation-sidebar .deck-card-title strong');
    const deck = page.locator('.knowledge-deck');
    const graph = deck.locator('canvas.graph-glance');
    // Wait for authority before starting work that would otherwise be discarded.
    await expect.poll(() => subscribed).toBe(true);
    expect(reads).toBe(0);
    await expect(page.locator('.question-loading-status')).toHaveText('프로젝트를 불러오는 중');
    await expect(page.locator('.question-loading-status')).toHaveCSS('opacity', '1');
    await expect(page.getByLabel('질문', { exact: true })).toBeDisabled();
    await expectQuietDeck(deck);
    // Before the project's access is confirmed the card says only what it is.
    await expect(title).toHaveText('지식');
    const before = reads;
    holdRead = new Promise<void>((resolve) => {
      releaseRead = resolve;
    });
    await expectQuietDeck(deck);
    holdProject = new Promise<void>((resolve) => {
      releaseProject = resolve;
    });
    acknowledge();
    await expect.poll(() => checkingProject).toBe(true);
    await expect(page.locator('.glass-workspace')).toHaveAttribute('data-arriving', 'true');
    // The one authoritative initial read leaves this space quiet until complete.
    await expectQuietDeck(deck);
    await expect(page.getByText('지식 요약을 불러오는 중', { exact: true })).toHaveCount(0);
    releaseProject();
    holdProject = undefined;
    await expect.poll(() => reads).toBeGreaterThan(before);
    await expect(deck).toHaveAttribute('aria-busy', 'true');
    await expect(graph).toHaveCount(0);
    releaseRead();
    holdRead = undefined;
    await expect(graph).toHaveAttribute('data-laid', '');
    await expect(deck.getByRole('button', { name: '지식 검토함', exact: true })).toBeVisible();
    await expect(deck).not.toHaveAttribute('aria-busy', 'true');
    await expect(title).toHaveText(name);
    const canvas = await graph.elementHandle();
    await expect(deck).toHaveCSS('opacity', '1');
    await expect(deck).toHaveCSS('translate', 'none');
    const shape = await deck.boundingBox();
    const settled = reads;
    expect(settled).toBe(1);
    holdRead = new Promise<void>((resolve) => {
      releaseRead = resolve;
    });
    notify({
      type: 'changed',
      id: 'deck-update',
      project_id: id,
      kind: 'knowledge',
      resource_id: '',
    });
    await expect.poll(() => reads).toBeGreaterThan(settled);
    await expect(deck).not.toHaveAttribute('aria-busy', 'true');
    expect(await canvas!.evaluate((node) => node.isConnected)).toBe(true);
    expect(await deck.boundingBox()).toEqual(shape);
    await expect(title).toHaveText(name);
    releaseRead();
    holdRead = undefined;
    // Losing access still clears the displayed knowledge.
    await page.route(`**/api/projects/${id}`, (route) =>
      route.fulfill({ status: 403, json: { detail: 'Access revoked' } }),
    );
    notify({ type: 'access_changed', project_id: id });
    await expect(graph).toHaveCount(0);
    // The card's title clears instead of naming a project the person can no longer read.
    await expect(page.locator('.deck-card-title', { hasText: name })).toHaveCount(0);
    await expect(page.getByText(name, { exact: true })).toHaveCount(0);
    expect(await canvas!.evaluate((node) => node.isConnected)).toBe(false);
  } finally {
    releaseProject();
    releaseRead();
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});
