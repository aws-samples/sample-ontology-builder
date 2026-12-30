import { expect, test, type Locator, type Page } from '@playwright/test';
import { bindings, review } from './context-binding.fixture';

// Reviewing description materials over 44 raw files: the review leads with what bound by
// itself, opens only what needs the person, and applies in one step. The in-memory API has
// the feature off: the routes below are the source and its review (context-binding.fixture).
// CONTEXT_SHOTS=dir keeps a picture of every step, wide (1440x900) and narrow (390x844).

const NAME = 'e2e context binding';
const shots = process.env.CONTEXT_SHOTS;

function warehouse(projectId: string) {
  return {
    id: 's1',
    project_id: projectId,
    kind: 'athena_glue',
    name: 'AI Ready 원본',
    config: {
      role_arn: 'arn:aws:iam::111122223333:role/SampleReader',
      region: 'ap-northeast-2',
      table_bucket: '',
      catalog: '',
      connection: 'glue',
      databases: ['aiready_files'],
      workgroup: 'primary',
      output_location: 's3://sample-results/athena/',
    },
    status: 'ready',
    created_at: '2026-01-02T03:04:00Z',
    updated_at: '2026-01-02T03:04:00Z',
    capture: { captured_at: '2026-01-02T03:04:00Z', table_count: 47, catalog_key: 'k' },
    last_error: '',
    created_by: 'sample-owner',
    analysis_budget_bytes: null,
    settings_changed_by: '',
    settings_changed_at: null,
    analysis_budget: {
      bytes: 1024 ** 4,
      is_default: true,
      default_bytes: 1024 ** 4,
      min_bytes: 10 * 1024 ** 3,
      max_bytes: 10 * 1024 ** 4,
    },
  };
}

type View = ReturnType<typeof review>;
type Choice = View['choices'][number] & { region?: string };

/** The source and its review; a person's choices and selections change the view as the
 * API would, the evidence's choices kept for every file the person did not choose. */
async function routes(page: Page, projectId: string, legacy = false) {
  const calls: { path: string; body: unknown }[] = [];
  const at = (path: string) => `**/api/projects/${projectId}${path}`;
  let view: View = review(legacy);
  let all = bindings(legacy);
  const json = (r: Parameters<Parameters<Page['route']>[1]>[0], body: unknown) =>
    r.fulfill({ json: body });
  function choose(choices: Choice[]) {
    const fresh = review(false);
    const byId = new Map(choices.map((c) => [c.dataset, c]));
    view = {
      ...view,
      choices,
      datasets: fresh.datasets.map((d) => {
        const c = byId.get(d.id);
        return c?.pin ? { ...d, collection_id: c.collection } : d;
      }),
      matches: fresh.matches.map((m) => {
        const c = byId.get(m.dataset);
        return c?.pin ? { ...m, basis: 'person' as const, collection: c.collection } : m;
      }),
    };
  }
  await page.route(at('/sources'), (r) => json(r, { sources: [warehouse(projectId)] }));
  await page.route(at('/sources/s1'), (r) => json(r, warehouse(projectId)));
  await page.route(at('/sources/s1/analyses'), (r) => json(r, { analyses: [] }));
  await page.route(at('/sources/s1/catalog'), (r) =>
    json(r, { captured_at: '2026-01-02T03:04:00Z', databases: [], tables: [] }),
  );
  await page.route(at('/sources/s1/context'), (r) =>
    json(r, { enabled: true, active_revision: '', configured_revision: '', drafts: [view.draft] }),
  );
  await page.route(at('/source-context/*'), (r) => {
    if (r.request().method() !== 'PATCH') return json(r, view);
    const body = r.request().postDataJSON() as {
      choices?: Choice[];
      resolved?: string[];
      accept_remove?: string[];
      terms?: View['terms'];
    };
    calls.push({ path: 'review', body });
    if (body.choices) choose(body.choices);
    if (body.terms) view = { ...view, terms: body.terms };
    if (body.resolved) {
      all = all.map((b) =>
        body.resolved!.includes(b.id)
          ? { ...b, status: 'exact' as const, resolved: true, accepted: true }
          : b,
      );
      view = { ...view, open_conflicts: 0 };
    }
    for (const id of body.accept_remove ?? [])
      all = all.map((b) => (b.id === id ? { ...b, accepted: false } : b));
    view = {
      ...view,
      accepted: all.filter((b) => b.accepted).length,
      draft: { ...view.draft, version: view.draft.version + 1 },
    };
    return json(r, view);
  });
  await page.route(at('/source-context/*/bindings*'), (r) => {
    const params = new URL(r.request().url()).searchParams;
    const start = Number(params.get('start') ?? 0);
    const query = (params.get('query') ?? '').toLowerCase();
    const found = all.filter(
      (b) =>
        (params.get('conflicting') !== 'true' || (b.conflicts.length && !b.resolved)) &&
        (!params.has('accepted') || String(b.accepted) === params.get('accepted')) &&
        (!params.get('status') || b.status === params.get('status')) &&
        `${b.claim.description} ${b.claim.path.join('.')}`.toLowerCase().includes(query),
    );
    const page = found.slice(start, start + 100);
    return json(r, {
      version: view.draft.version,
      bindings: page,
      total: found.length,
      next: start + 100 < found.length ? start + 100 : null,
    });
  });
  await page.route(at('/source-context/capabilities'), (r) =>
    json(r, { enabled: true, can_review: true }),
  );
  for (const name of ['confirm', 'analyze', 'rebind']) {
    await page.route(at(`/source-context/*/${name}`), (r) => {
      calls.push({ path: name, body: r.request().postDataJSON() });
      if (name === 'rebind') view = { ...review(false), draft: view.draft };
      else
        view = {
          ...view,
          draft: {
            ...view.draft,
            phase: name === 'confirm' ? 'confirmed' : 'analyzing',
            confirmed_revision: 'r'.repeat(64),
            version: view.draft.version + 1,
          },
        };
      return json(r, view);
    });
  }
  return calls;
}

test.afterEach(async ({ request }) => {
  for (const { type, description } of test.info().annotations) {
    if (type !== 'project') continue;
    const gone = await request.delete(`/api/projects/${description}`, { data: { confirm: NAME } });
    expect(gone.ok()).toBe(true);
  }
});

/** Read whole: the footer in view, nothing scrolling sideways, no name cut off. */
async function legible(dialog: Locator) {
  await expect(dialog.locator('footer').getByRole('button', { name: '닫기' })).toBeInViewport({
    ratio: 1,
  });
  expect(await dialog.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
  const cut = await dialog.evaluate((element) =>
    [
      ...element.querySelectorAll(
        '.context-file strong, .context-option-name, .context-line-target, [role="tab"], .context-stat dt, .context-chip, .context-evidence',
      ),
    ]
      .filter((node) => (node as HTMLElement).offsetParent !== null)
      .filter((node) => node.scrollWidth > node.clientWidth + 1)
      .map((node) => node.textContent),
  );
  expect(cut).toEqual([]);
}

/** Each size read whole, `focus` (what the step is about) scrolled into view. */
async function picture(page: Page, dialog: Locator, name: string, focus?: Locator) {
  for (const [width, height] of [
    [1440, 900],
    [390, 844],
  ]) {
    await page.setViewportSize({ width, height });
    await focus?.evaluate((node) => node.scrollIntoView({ block: 'start' }));
    await legible(dialog);
    // Past the tabs' and groups' own transitions.
    await page.waitForTimeout(300);
    if (shots) await page.screenshot({ path: `${shots}/after-${name}-${width}.png` });
  }
  await page.setViewportSize({ width: 1440, height: 900 });
}

async function open(page: Page, request: Page['request'], legacy = false) {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  const { id } = await made.json();
  test.info().annotations.push({ type: 'project', description: id });
  const calls = await routes(page, id, legacy);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`/projects/${id}?open=databases`);
  await page.getByRole('button', { name: '분석·지식 보기' }).click();
  await page.getByRole('button', { name: '검토하기' }).click();
  const dialog = page.getByRole('dialog', { name: '연결 설명 검토' });
  await expect(dialog.getByRole('region', { name: '검토 요약' })).toBeVisible();
  return { dialog, calls };
}

test('44 files: what bound by itself is folded with its reason, only the rest is asked', async ({
  page,
  request,
}) => {
  const { dialog, calls } = await open(page, request);
  const summary = dialog.getByRole('region', { name: '검토 요약' });
  await expect(summary.locator('.context-stat')).toHaveText([
    '자동 연결37',
    '확인 필요3',
    '연결할 명세 없음4',
  ]);
  await expect(dialog.getByRole('tab', { name: /데이터 연결/ })).toContainText('3');
  await expect(dialog.getByRole('tab', { name: /필드 설명/ })).toContainText('1');
  await expect(dialog.getByRole('tab', { name: /업무 용어/ })).toContainText('1');
  // Only the three a person can decide are open; no range is asked of any.
  await expect(dialog.locator('.context-card')).toHaveCount(3);
  await expect(dialog.getByLabel('범위·지역 (선택)')).toHaveCount(0);
  const bound = dialog.locator('details', { hasText: '자동으로 연결된 파일' });
  await expect(bound).not.toHaveAttribute('open');
  await expect(dialog.locator('footer')).toContainText('정하지 않은 항목 5개');
  await picture(page, dialog, '1-datasets');

  // The automatic ones, opened: by service, each with why.
  await bound.locator(':scope > summary').click();
  await expect(bound.getByRole('heading', { name: /JAI/ })).toBeVisible();
  const line = bound.getByRole('listitem').filter({ hasText: 'aiready_jai_agent_errors.jsonl' });
  await expect(line).toContainText('agent_errors');
  await expect(line).toContainText('이름·필드');
  await line.getByRole('button', { name: /연결 변경/ }).click();
  await expect(line.getByLabel('범위·지역 (선택)')).toBeVisible();
  await picture(page, dialog, '1b-datasets-bound', bound);
  await line.getByRole('button', { name: '취소' }).click();
  await bound.locator(':scope > summary').click();

  // A namesake chosen: the person's, the count down by one.
  const devices = dialog.getByRole('group', { name: 'aiready_devices.jsonl의 명세' });
  await devices.getByRole('button', { name: /JAI · devices/ }).click();
  await expect(dialog.locator('.context-card')).toHaveCount(2);
  await expect(summary.locator('.context-stat').first()).toHaveText('자동 연결37직접 선택 1');
  expect(calls.at(-1)).toEqual({
    path: 'review',
    body: {
      version: 4,
      choices: [
        { dataset: 'upload-aiready_devices', collection: 'jai-devices', service: 'JAI', pin: true },
      ],
    },
  });
});

test('44 files: a field and a word told two ways are asked once, and all is applied in one click', async ({
  page,
  request,
}) => {
  const { dialog, calls } = await open(page, request);
  // Fields: the one column two documents describe differently, the rest applied.
  await dialog.getByRole('tab', { name: /필드 설명/ }).click();
  const conflict = dialog.locator('.context-card', { hasText: 'severity' });
  await expect(conflict.getByRole('button')).toHaveCount(2);
  await picture(page, dialog, '2-fields');
  const applied = dialog.locator('details', { hasText: '적용할 설명' });
  await applied.locator(':scope > summary').click();
  await expect(applied.getByRole('checkbox').first()).toBeChecked();
  await picture(page, dialog, '2b-fields-applied', applied);
  await applied.locator(':scope > summary').click();
  await conflict.getByRole('button', { name: /운영 가이드의 장애 등급/ }).click();
  await expect(dialog.getByRole('tab', { name: /필드 설명/ })).toContainText('확인할 것 없음');

  // Terms: the one documents define differently open, the others one line each.
  await dialog.getByRole('tab', { name: /업무 용어/ }).click();
  await expect(dialog.getByLabel('뜻·판단 기준')).toHaveCount(1);
  await expect(dialog.getByRole('button', { name: '구매 확정 수정' })).toBeVisible();
  await picture(page, dialog, '3-terms');
  // Either document's definition in one click; the term is then settled.
  const definitions = dialog.getByRole('group', { name: '정의 고르기: 장애' });
  await definitions.getByRole('button', { name: /운영 가이드의 P1·P2 등급 사건/ }).click();
  await expect(dialog.getByLabel('뜻·판단 기준')).toHaveValue('운영 가이드의 P1·P2 등급 사건');
  await expect(dialog.getByRole('tab', { name: /업무 용어/ })).toContainText('확인할 것 없음');

  // Applying is one click: confirmed, then analysed.
  await dialog.getByRole('button', { name: '적용', exact: true }).click();
  await expect(dialog.getByRole('status')).toContainText('분석 진행 중');
  expect(calls.slice(-3).map((c) => c.path)).toEqual(['review', 'confirm', 'analyze']);
  const kept = (calls.at(-3)!.body as { terms: { term: string; meaning: string }[] }).terms;
  expect(kept.find((term) => term.term === '장애')?.meaning).toBe('운영 가이드의 P1·P2 등급 사건');
  await picture(page, dialog, '4-applied');
});

test('a review compared before files were matched offers to match them again', async ({
  page,
  request,
}) => {
  const { dialog, calls } = await open(page, request, true);
  await expect(dialog.getByRole('region', { name: '검토 요약' })).toContainText(
    '자동 연결 전에 대조한 검토입니다.',
  );
  await picture(page, dialog, '0-legacy');
  await dialog.getByRole('button', { name: '자동으로 다시 맞추기' }).click();
  await expect(dialog.locator('.context-stat').first()).toHaveText('자동 연결37');
  expect(calls.map((c) => c.path)).toEqual(['rebind']);
});
