import { expect, test, type Locator, type Page } from '@playwright/test';

// Adding description materials to a source, through each state of their preparation:
// waiting, analysing one by one, one document only partly analysed, and ready. The
// in-memory API has the feature off and analyses nothing: the routes below are the
// source, the documents and the draft, each in the state the test sets.
// CONTEXT_SHOTS=dir keeps a picture of every state, wide and narrow.

const NAME = 'e2e source context';
const shots = process.env.CONTEXT_SHOTS;
const PARTIAL = '일부만 분석한 문서는 설명 자료로 확정할 수 없습니다.';
const XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

type Doc = { status: string; stage?: string | null; extracted?: number; failed?: boolean };
type State = { phase: string; error?: string; docs: Record<string, Doc> };
type Preparing = { now: State; next?: State };

const FILES = [
  // Every attachment is sent as a guide; the analysis reads a workbook's schema by itself.
  { id: 'doc-schema', name: '회원 스키마.xlsx', media: XLSX, purpose: 'guide' },
  {
    id: 'doc-guide',
    name: '데이터 가이드 2026 개정판.pdf',
    media: 'application/pdf',
    purpose: 'guide',
  },
];

function warehouse(projectId: string) {
  return {
    id: 's1',
    project_id: projectId,
    kind: 'athena_glue',
    name: 'Sample warehouse',
    config: {
      role_arn: 'arn:aws:iam::111122223333:role/SampleReader',
      region: 'ap-northeast-2',
      table_bucket: '',
      catalog: '',
      connection: 'glue',
      databases: ['sample_sales'],
      workgroup: 'primary',
      output_location: 's3://sample-results/athena/',
    },
    status: 'ready',
    created_at: '2026-01-02T03:04:00Z',
    updated_at: '2026-01-02T03:04:00Z',
    capture: { captured_at: '2026-01-02T03:04:00Z', table_count: 2, catalog_key: 'k' },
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

function document(projectId: string, file: (typeof FILES)[number], doc: Doc) {
  return {
    id: file.id,
    project_id: projectId,
    name: file.name,
    media_type: file.media,
    size: 1024,
    uploaded_by: 'sample-owner',
    uploaded_at: '2026-10-11T00:00:00Z',
    status: doc.status,
    stage: doc.stage ?? null,
    started_at: null,
    segments: 10,
    extracted: doc.extracted ?? 0,
    analysis_version: doc.status === 'analyzed' ? 1 : null,
    error: '',
    failed_batches: doc.failed ? { '3': 'output cut' } : {},
  };
}

/** The routes of one source with materials being prepared; `state` is read at each call.
 * `state.next`: the state a draft made again (some documents left out) starts in, taken
 * up when it is made: until then a read of the draft before it, however late, still
 * says what that one said. */
async function preparation(page: Page, projectId: string, state: Preparing) {
  const calls: { path: string; body: unknown }[] = [];
  const at = (path: string) => `**/api/projects/${projectId}${path}`;
  const view = (id: string, kept = FILES) => ({
    draft: {
      id,
      source_id: 's1',
      phase: state.now.phase,
      version: 2,
      created_at: '2026-10-11T00:00:00Z',
      updated_at: '2026-10-11T00:00:00Z',
      materials: kept.map((file) => ({ document_id: file.id, purpose: file.purpose })),
      material_refs: [],
      confirmed_revision: '',
      analysis_id: '',
      base_version: null,
      error: state.now.error ?? '',
      analysis_status: '',
      knowledge_version: null,
      candidate: false,
    },
    datasets: [],
    matches: [],
    matched: false,
    choices: [],
    collections: [],
    terms: [],
    term_definitions: {},
    counts: {},
    accepted: 0,
    open_conflicts: 0,
    warnings: [],
    analysis: null,
  });
  let kept = FILES;
  let draftId = 'context-1';
  await page.route(at('/sources'), (r) => r.fulfill({ json: { sources: [warehouse(projectId)] } }));
  await page.route(at('/sources/s1'), (r) => r.fulfill({ json: warehouse(projectId) }));
  await page.route(at('/sources/s1/analyses'), (r) => r.fulfill({ json: { analyses: [] } }));
  await page.route(at('/sources/s1/catalog'), (r) =>
    r.fulfill({ json: { captured_at: '2026-01-02T03:04:00Z', databases: [], tables: [] } }),
  );
  await page.route(at('/sources/s1/context'), (r) =>
    r.fulfill({
      json: { enabled: true, active_revision: '', configured_revision: '', drafts: [] },
    }),
  );
  await page.route(at('/documents'), (r) => {
    if (r.request().method() !== 'POST') return r.fallback();
    return r.fulfill({
      status: 201,
      json: {
        uploads: FILES.map((file) => ({
          document: document(projectId, file, { status: 'uploaded' }),
          url: `/e2e-upload/${file.id}`,
        })),
      },
    });
  });
  await page.route('**/e2e-upload/**', (r) => r.fulfill({ status: 200 }));
  for (const file of FILES) {
    await page.route(at(`/documents/${file.id}`), (r) =>
      r.fulfill({ json: document(projectId, file, state.now.docs[file.id]) }),
    );
    await page.route(at(`/documents/${file.id}/complete`), (r) =>
      r.fulfill({ json: document(projectId, file, state.now.docs[file.id]) }),
    );
    await page.route(at(`/documents/${file.id}/reanalyze`), (r) => {
      calls.push({ path: `reanalyze:${file.id}`, body: null });
      state.now.docs[file.id] = { status: 'processing', stage: 'prepare' };
      return r.fulfill({ json: document(projectId, file, { status: 'processing' }) });
    });
  }
  await page.route(at('/source-context'), (r) => {
    const body = r.request().postDataJSON() as { materials: { document_id: string }[] };
    calls.push({ path: 'create', body });
    kept = FILES.filter((file) => body.materials.some((m) => m.document_id === file.id));
    if (calls.filter((call) => call.path === 'create').length > 1) {
      draftId = 'context-2';
      if (state.next) state.now = state.next;
    }
    return r.fulfill({ status: 201, json: view(draftId, kept) });
  });
  await page.route(at('/source-context/*'), (r) => r.fulfill({ json: view(draftId, kept) }));
  // After the draft's route: the later one is asked first.
  await page.route(at('/source-context/capabilities'), (r) =>
    r.fulfill({ json: { enabled: true, can_review: true } }),
  );
  await page.route(at('/source-context/*/retry'), (r) => {
    calls.push({ path: 'retry', body: r.request().postDataJSON() });
    state.now = { ...state.now, phase: 'waiting_documents', error: '' };
    return r.fulfill({ json: view(draftId, kept) });
  });
  await page.route(at('/source-context/*/cancel'), (r) => {
    calls.push({ path: `cancel:${r.request().url().split('/').at(-2)}`, body: null });
    return r.fulfill({ json: view(draftId, kept) });
  });
  return calls;
}

test.afterEach(async ({ request }) => {
  for (const { type, description } of test.info().annotations) {
    if (type !== 'project') continue;
    const gone = await request.delete(`/api/projects/${description}`, { data: { confirm: NAME } });
    expect(gone.ok()).toBe(true);
  }
});

/** Nothing of the dialog is cut off: its footer is in view, and nothing scrolls sideways. */
async function whole(dialog: Locator) {
  const footer = dialog.locator('footer');
  for (const name of ['닫기', '검토하기'])
    await expect(footer.getByRole('button', { name })).toBeInViewport({ ratio: 1 });
  expect(await dialog.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
  // The last button keeps the dialog's inner margin to its right edge.
  const box = (await dialog.boundingBox())!;
  const last = (await footer.getByRole('button', { name: '검토하기' }).boundingBox())!;
  expect(last.x + last.width).toBeLessThanOrEqual(box.x + box.width - 12);
}

async function picture(page: Page, dialog: Locator, name: string) {
  await whole(dialog);
  if (shots) await dialog.screenshot({ path: `${shots}/${name}-1440.png` });
  await page.setViewportSize({ width: 390, height: 844 });
  await whole(dialog);
  if (shots) await dialog.screenshot({ path: `${shots}/${name}-390.png` });
  await page.setViewportSize({ width: 1440, height: 900 });
}

async function open(page: Page, request: Page['request'], state: Preparing) {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  const { id } = await made.json();
  test.info().annotations.push({ type: 'project', description: id });
  const calls = await preparation(page, id, state);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`/projects/${id}?open=databases`);
  await page.getByRole('button', { name: '분석·지식 보기' }).click();
  await page.getByRole('button', { name: '설명 자료 추가' }).click();
  const dialog = page.getByRole('dialog', { name: '설명 자료 추가' });
  await expect(dialog.getByText('설명 자료 첨부')).toBeVisible();
  return { dialog, calls };
}

async function attach(dialog: Locator) {
  await dialog
    .getByLabel('설명 자료 첨부')
    .setInputFiles(
      FILES.map((file) => ({ name: file.name, mimeType: file.media, buffer: Buffer.from('x') })),
    );
  await dialog.getByRole('button', { name: '자료 올리기' }).click();
}

const row = (dialog: Locator, name: string) =>
  dialog.getByRole('listitem').filter({ hasText: name });

test('preparing materials shows each document, names the one that failed, and retries it', async ({
  page,
  request,
}) => {
  const state = {
    now: {
      phase: 'waiting_documents',
      docs: { 'doc-schema': { status: 'uploaded' }, 'doc-guide': { status: 'uploaded' } },
    } as State,
  };
  const { dialog, calls } = await open(page, request, state);
  // Not folded: the materials are all this dialog holds.
  await expect(dialog.locator('details')).toHaveCount(0);
  await picture(page, dialog, '0-choose');

  await attach(dialog);
  await expect(dialog.getByRole('status')).toContainText('2개 중 0개 분석 완료');
  await expect(row(dialog, '회원 스키마.xlsx')).toContainText('대기 중');
  await expect(dialog.getByRole('button', { name: '검토하기' })).toBeDisabled();
  await picture(page, dialog, '1-waiting');

  state.now = {
    phase: 'waiting_documents',
    docs: {
      'doc-schema': { status: 'analyzed', stage: 'done', extracted: 10 },
      'doc-guide': { status: 'processing', stage: 'extract', extracted: 3 },
    },
  };
  await expect(row(dialog, '데이터 가이드')).toContainText('분석 중');
  await expect(row(dialog, '데이터 가이드')).toContainText('내용 읽기 3/10');
  await expect(row(dialog, '회원 스키마.xlsx')).toContainText('분석 완료');
  await expect(dialog.getByRole('status')).toContainText('2개 중 1개 분석 완료');
  await picture(page, dialog, '2-preparing');

  state.now = {
    phase: 'failed',
    error: PARTIAL,
    docs: {
      'doc-schema': { status: 'analyzed', stage: 'done', extracted: 10 },
      'doc-guide': { status: 'analyzed', stage: 'done', extracted: 10, failed: true },
    },
  };
  const failure = dialog.getByRole('alert');
  await expect(failure).toContainText(
    '데이터 가이드 2026 개정판.pdf 문서를 다시 분석하거나, 빼고 나머지 1개로 계속하세요.',
  );
  await expect(row(dialog, '데이터 가이드')).toContainText('일부만 분석됨');
  await expect(row(dialog, '데이터 가이드')).toContainText('일부 내용을 읽지 못했습니다.');
  await expect(failure.getByRole('button', { name: '이 문서 빼고 계속' })).toBeVisible();
  await picture(page, dialog, '3-failed');

  // Retry analyses the partial document again (only it), then prepares again.
  await failure.getByRole('button', { name: '자료 준비 다시 시도' }).click();
  await expect(dialog.getByRole('status')).toContainText('자료 준비 중');
  await expect(row(dialog, '데이터 가이드')).toContainText('분석 중');
  await expect(row(dialog, '회원 스키마.xlsx')).toContainText('분석 완료');
  await picture(page, dialog, '3b-retrying');
  expect(calls.filter((call) => call.path.startsWith('reanalyze'))).toEqual([
    { path: 'reanalyze:doc-guide', body: null },
  ]);
  expect(calls.find((call) => call.path === 'retry')?.body).toEqual({ version: 2 });

  state.now = {
    phase: 'ready',
    docs: {
      'doc-schema': { status: 'analyzed', stage: 'done', extracted: 10 },
      'doc-guide': { status: 'analyzed', stage: 'done', extracted: 10 },
    },
  };
  await expect(dialog.getByRole('status')).toContainText('자료 준비 완료', { timeout: 10_000 });
  await expect(dialog.getByText('데이터와 맞춰볼 준비가 됐습니다.')).toBeVisible();
  await expect(dialog.getByRole('button', { name: '검토하기' })).toBeEnabled();
  await picture(page, dialog, '4-ready');
});

test('leaving the failed document out goes on with the others, nothing sent again', async ({
  page,
  request,
}) => {
  const failed: State = {
    phase: 'failed',
    error: PARTIAL,
    docs: {
      'doc-schema': { status: 'analyzed', stage: 'done', extracted: 10 },
      'doc-guide': { status: 'analyzed', stage: 'done', extracted: 10, failed: true },
    },
  };
  // The draft without the failed document is ready; the failed one stays failed until
  // it is made. Set beforehand, not after the alert shows: a read of the failed draft
  // still under way (on a slow runner) would say it is ready and take the button away.
  const state: Preparing = { now: failed, next: { ...failed, phase: 'ready', error: '' } };
  const { dialog, calls } = await open(page, request, state);
  await attach(dialog);
  const failure = dialog.getByRole('alert');
  await expect(failure).toContainText('데이터 가이드 2026 개정판.pdf');

  await failure.getByRole('button', { name: '이 문서 빼고 계속' }).click();
  await expect(dialog.getByRole('status')).toContainText('자료 준비 완료');
  await expect(row(dialog, '데이터 가이드')).toHaveCount(0);
  await expect(row(dialog, '회원 스키마.xlsx')).toContainText('분석 완료');
  const creates = calls.filter((call) => call.path === 'create');
  expect(creates).toHaveLength(2);
  expect((creates[1].body as { materials: unknown[] }).materials).toEqual([
    { document_id: 'doc-schema', purpose: 'guide' },
  ]);
  expect(calls.some((call) => call.path === 'cancel:context-1')).toBe(true);
  await expect(dialog.getByRole('button', { name: '검토하기' })).toBeEnabled();
  await picture(page, dialog, '5-without-failed');
});
