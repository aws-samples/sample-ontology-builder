import { expect, test, type Page } from '@playwright/test';
import { knowledgePage, showcase, showcaseSnapshot } from './showcase';

// A candidate an analysis made, reviewed and applied from the screen. Only the made-up
// shop: the app and API are local, the knowledge reads answered here.
const NAME = 'e2e candidate review';
const shots = process.env.CANDIDATE_SHOTS;
let projectId = '';

const version = (n: number, status: string, extra: object = {}) => ({
  version: n,
  created_at: `2026-10-${n === 13 ? '12' : '09'}T09:00:00Z`,
  origin: n === 13 ? 'run-13' : 'analysis',
  applied: 'automatic',
  tables: 5,
  joins: 4,
  metrics: n === 13 ? 6 : 5,
  valid_metrics: n === 13 ? 6 : 5,
  graph_loaded: true,
  status,
  base_version: n === 13 ? 12 : 11,
  decisions: [],
  ...extra,
});

const refunds = {
  ...showcaseSnapshot.metrics[0],
  id: 'shop.returns:refund_rate',
  name: 'refund_rate',
  label: 'Refund rate',
  table: 'shop.returns',
};

/** The knowledge as the API answers it, a candidate v13 waiting over v12 until applied. */
async function knowledge(page: Page) {
  const at = (path: string) => `**/api/projects/${projectId}${path}`;
  const posted: { url: string; body: unknown }[] = [];
  let applied = false;
  const candidate = () =>
    applied
      ? version(13, 'published', {
          decisions: [
            {
              action: 'promote',
              by: 'dev',
              at: '2026-10-12T10:00:00Z',
              reason: '검토 후 적용',
              replaced: 12,
            },
          ],
        })
      : version(13, 'candidate');
  const snapshot = (n: number) => ({
    ...showcaseSnapshot,
    project_id: projectId,
    version: n,
    metrics: n === 13 ? [...showcaseSnapshot.metrics, refunds] : showcaseSnapshot.metrics,
  });
  await page.route(at('/knowledge/versions'), (r) =>
    r.fulfill({
      json: { versions: [candidate(), version(12, 'published'), version(11, 'published')] },
    }),
  );
  await page.route(at('/knowledge/pages**'), (r) => {
    const asked = new URL(r.request().url()).searchParams.get('version');
    const n = asked ? Number(asked) : applied ? 13 : 12;
    return r.fulfill(
      knowledgePage({
        json: { version: n === 13 ? candidate() : version(n, 'published'), snapshot: snapshot(n) },
      }),
    );
  });
  await page.route(at('/knowledge/versions/13/changes'), (r) =>
    r.fulfill({
      json: {
        version: candidate(),
        previous: 12,
        sources: [],
        reached: [
          { kind: 'metric', id: refunds.id, label: 'Refund rate', how: 'added', through: '' },
          { kind: 'table', id: 'shop.returns', label: 'Returns', how: 'changed', through: '' },
        ],
      },
    }),
  );
  await page.route(at('/knowledge/versions/13/promote'), (r) => {
    posted.push({ url: r.request().url(), body: r.request().postDataJSON() });
    applied = true;
    return r.fulfill({ json: candidate() });
  });
  return posted;
}

test.beforeEach(async ({ page, request }) => {
  const made = await request.post('/api/projects', { data: { name: NAME } });
  projectId = (await made.json()).id;
  await showcase(page, projectId);
});
test.afterEach(async ({ request }) => {
  expect(
    (await request.delete(`/api/projects/${projectId}`, { data: { confirm: NAME } })).ok(),
  ).toBe(true);
});

async function picture(page: Page, name: string) {
  if (!shots) return;
  for (const [width, height] of [
    [1440, 900],
    [390, 844],
  ]) {
    await page.setViewportSize({ width, height });
    await page.waitForTimeout(300);
    await page.screenshot({ path: `${shots}/${name}-${width}.png` });
  }
  await page.setViewportSize({ width: 1440, height: 900 });
}

test('the source screen links to the candidate it made, which is reviewed and applied', async ({
  page,
}) => {
  const posted = await knowledge(page);
  const at = (path: string) => `**/api/projects/${projectId}${path}`;
  await page.route(at('/source-context/capabilities'), (r) =>
    r.fulfill({ json: { enabled: true, can_review: true } }),
  );
  await page.route(at('/sources/s1/context'), (r) =>
    r.fulfill({
      json: {
        enabled: true,
        active_revision: '',
        configured_revision: '',
        drafts: [
          {
            id: 'context',
            source_id: 's1',
            phase: 'analyzing',
            version: 3,
            created_at: '2026-10-12T08:00:00Z',
            updated_at: '2026-10-12T09:00:00Z',
            materials: [],
            material_refs: [],
            confirmed_revision: 'r'.repeat(64),
            analysis_id: 'run-13',
            base_version: 12,
            error: '',
            analysis_status: 'succeeded',
            knowledge_version: 13,
            candidate: true,
          },
        ],
      },
    }),
  );
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`/projects/${projectId}?open=databases&source=s1`);
  // The source opens on its table map; the materials are a step of its analysis.
  await page.getByRole('tab', { name: '분석' }).click();
  // The pending-candidate notice links the same version from the conversation too; this
  // test is about the source screen's own link.
  const review = page
    .getByRole('region', { name: '분석' })
    .getByRole('link', { name: '후보 v13 검토하기' });
  await expect(review).toBeVisible();
  await review.scrollIntoViewIfNeeded();
  await picture(page, '1-source-link');

  await review.click();
  await expect(page).toHaveURL(/open=knowledge&version=13/);
  const changes = page.getByRole('region', { name: '이 버전에서 바뀐 것' });
  await expect(changes.getByText('후보 · 검토 대기')).toBeVisible();
  await expect(changes.getByText('지금 지식 v12에 적용하면 바뀌는 것입니다')).toBeVisible();
  await expect(changes.getByText('Refund rate')).toBeVisible();
  await expect(page.getByText('후보 지식 v13을 보고 있습니다', { exact: false })).toBeVisible();
  await picture(page, '2-candidate');

  await changes.getByRole('button', { name: '적용', exact: true }).click();
  await expect(changes.getByRole('textbox', { name: '이유 (선택)' })).toHaveValue('검토 후 적용');
  await picture(page, '3-confirm');
  await changes.getByRole('button', { name: 'v13 적용' }).click();

  // Applied: the window is on the knowledge as it now is, and the picker says so.
  await expect(page.getByText('후보 지식 v13을 보고 있습니다', { exact: false })).toBeHidden();
  expect(posted).toEqual([
    {
      url: expect.stringContaining(`/projects/${projectId}/knowledge/versions/13/promote`),
      // On the impact reading it was shown (its base and token), as an apply goes.
      body: { reason: '검토 후 적용', base_version: 12, impact_token: 'showcase-impact' },
    },
  ]);
  await expect(page.getByRole('button', { name: /^버전 고르기: 지식 v13 · 지금/ })).toBeVisible();
  await page.getByRole('button', { name: '이 버전에서 바뀐 것' }).click();
  await expect(
    page.getByRole('region', { name: '이 버전에서 바뀐 것' }).getByText(/적용 · 검토 후 적용/),
  ).toBeVisible();
  await picture(page, '4-applied');
});
