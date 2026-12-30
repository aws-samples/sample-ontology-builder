import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';
import { showcase } from './showcase';
import type { RegistrationDraft, RegistrationSession } from '../src/lib/evaluation-imports';
import { newCheck } from '../src/pages/evaluation/reference-form';
import type { ReferenceCase } from '../src/lib/evaluations';
import { wheelToEdge } from './wheel';

const NAME = 'e2e evaluation registration';
let project = '';
test.beforeEach(async ({ page, request }) => {
  project = (await (await request.post('/api/projects', { data: { name: NAME } })).json()).id;
  await showcase(page, project);
});
test.afterEach(async ({ request }) => {
  expect((await request.delete(`/api/projects/${project}`, { data: { confirm: NAME } })).ok()).toBe(
    true,
  );
});

test('drop a sheet, inspect provenance, refine in chat and register only current ready drafts', async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 1500, height: 1100 });
  const root = `/api/projects/${project}/evaluations/imports`;
  const session: RegistrationSession = {
    id: 'import-ui',
    revision: 1,
    status: 'idle',
    created_at: '2026-10-09T08:00:00Z',
    files: [],
    drafts: [],
    messages: [],
    total: 0,
    ready: 0,
    registered: 0,
    error: '',
    next: null,
    selectable: {},
    task_id: '',
  };
  const registered: ReferenceCase[] = [];
  const requests: Record<string, unknown>[] = [];
  let uploads = 0;
  const update = () => {
    session.total = session.drafts.length;
    session.ready = session.drafts.filter((d) => d.ready).length;
    session.registered = session.drafts.filter((d) => d.registered_case_id).length;
    session.selectable = Object.fromEntries(
      session.drafts.filter((d) => d.ready).map((d) => [d.id, d.revision]),
    );
    return session;
  };
  await page.route(`**/projects/${project}/evaluations/cases**`, (route) =>
    route.fulfill({ json: { cases: registered, total: registered.length, next: null } }),
  );
  await page.route('**/fixture-registration-upload', (route) => {
    uploads++;
    expect(route.request().headers().authorization).toBeUndefined();
    expect(route.request().postData()).toContain('매출');
    return route.fulfill({ status: 204 });
  });
  await page.route(`**/projects/${project}/evaluations/imports**`, async (route) => {
    const path = new URL(route.request().url()).pathname;
    const method = route.request().method();
    if (path === root)
      return route.fulfill({
        json:
          method === 'POST' ? update() : { sessions: [{ ...session, files: ['reference.csv'] }] },
      });
    if (path.endsWith('/files') && method === 'POST') {
      const body = route.request().postDataJSON();
      session.files = [{ id: 'f1', name: body.name, format: 'csv', size: body.size, ready: false }];
      session.revision++;
      return route.fulfill({
        json: {
          file: session.files[0],
          revision: session.revision,
          media_type: 'text/csv',
          url: '/fixture-registration-upload',
        },
      });
    }
    if (path.endsWith('/complete')) {
      session.files[0].ready = true;
      session.revision++;
      return route.fulfill({ json: update() });
    }
    if (path.endsWith('/view'))
      return route.fulfill({ json: { url: 'https://example.invalid/reference.csv' } });
    if (path.endsWith('/register')) {
      const body = route.request().postDataJSON();
      requests.push(body);
      for (const d of session.drafts)
        if (body.drafts[d.id]) {
          expect(body.drafts[d.id]).toBe(d.revision);
          expect(d.ready).toBe(true);
          d.ready = false;
          d.registered_case_id = `case-${d.id}`;
          registered.push({
            ...d.reference,
            id: d.registered_case_id,
            revision: 1,
            created_by: 'editor',
            updated_at: session.created_at,
          });
        }
      session.revision++;
      return route.fulfill({ json: update() });
    }
    return route.fulfill({ json: update() });
  });
  const turns: Record<string, unknown>[] = [];
  await page.route('**/evaluator/**', (route) => {
    const body = route.request().postDataJSON();
    turns.push(body);
    if (turns.length === 1) {
      session.drafts = [
        {
          id: 'good',
          revision: 1,
          source_file: 'f1',
          source_location: 'row 2',
          source_quote: '매출,매출은 얼마인가요?,확인한 기대값 12',
          questions: [],
          issues: [],
          ready: true,
          reference: {
            title: '매출 확인',
            question: '매출은 얼마인가요?',
            suite: 'Finance',
            category: '매출',
            reference_source: 'model_proposal',
            source_location: 'reference.csv · row 2',
            observed_outcome: 'correct',
            checks: [
              { kind: 'number', required: true, minimum: 12, maximum: 12 },
              { kind: 'latency', required: true, maximum: 5000 },
            ],
          },
        },
        {
          id: 'wrong',
          revision: 1,
          source_file: 'f1',
          source_location: 'row 3',
          source_quote: '유저,유저 수는?,X,SELECT 0 FROM shop.users',
          questions: [],
          issues: ['오답 실행 SQL을 정답 기준으로 사용할 수 없습니다.'],
          ready: false,
          reference: {
            title: '유저 확인',
            question: '유저 수는 몇 명인가요?',
            suite: 'People',
            category: '유저',
            reference_source: 'model_proposal',
            source_location: 'reference.csv · row 3',
            observed_outcome: 'incorrect',
            observed_sql: 'SELECT 0 FROM shop.users',
            checks: [{ kind: 'sql_result', required: true, value: 'SELECT 0 FROM shop.users' }],
          },
        },
      ];
    } else {
      session.drafts[0].revision++;
      session.drafts[0].reference.checks![1].maximum = 1000;
    }
    session.revision++;
    session.messages.push(
      { role: 'user', text: body.message, at: session.created_at },
      {
        role: 'assistant',
        text: '기준 초안을 준비했습니다. 오답 SQL이 있는 항목은 정답 기준을 확인해 주세요.',
        at: session.created_at,
      },
    );
    return route.fulfill({
      headers: { 'content-type': 'text/event-stream' },
      body: `data: ${JSON.stringify({ type: 'started' })}\n\ndata: ${JSON.stringify({ type: 'done', session_id: session.id })}\n\n`,
    });
  });
  await page.goto(`/projects/${project}`);
  await page.getByRole('button', { name: '지식 그래프 보기', exact: true }).click();
  await page
    .getByRole('dialog', { name: '지식 그래프', exact: true })
    .getByRole('button', { name: '지식 평가' })
    .click();
  const dialog = page.getByRole('dialog', { name: '지식 평가', exact: true });
  await dialog.getByRole('button', { name: '파일·대화로 등록', exact: true }).click();
  await expect(dialog.locator('.registration-drop')).toHaveCount(0);
  await expect(dialog.locator('.registration-footer')).toHaveCount(0);
  await page.screenshot({ path: info.outputPath('registration-empty.png') });
  await dialog.getByRole('button', { name: '파일 추가', exact: true }).click();
  const filesDialog = page.getByRole('dialog', {
    name: '파일에서 평가 문항 가져오기',
    exact: true,
  });
  await expect(filesDialog).toBeVisible();
  const data = await page.evaluateHandle(() => {
    const transfer = new DataTransfer();
    transfer.items.add(
      new File(['분류,질문,기준\n매출,매출은 얼마인가요?,12'], 'reference.csv', {
        type: 'text/csv',
      }),
    );
    return transfer;
  });
  await filesDialog.locator('.registration-drop').dispatchEvent('drop', { dataTransfer: data });
  expect(uploads).toBe(0);
  await expect(filesDialog.getByText('reference.csv', { exact: true })).toBeVisible();
  await page.screenshot({ path: info.outputPath('registration-file-dialog.png') });
  await filesDialog.getByRole('button', { name: '초안 만들기', exact: true }).click();
  await expect(filesDialog).toHaveCount(0);
  await expect(
    dialog.getByRole('checkbox', { name: '매출은 얼마인가요? 등록 대상으로 선택' }),
  ).toBeVisible();
  expect(uploads).toBe(1);
  expect(turns[0].files_only).toBe(true);
  expect(registered).toEqual([]);
  const good = dialog.getByRole('checkbox', { name: '매출은 얼마인가요? 등록 대상으로 선택' });
  await expect(
    dialog.getByRole('checkbox', { name: '유저 수는 몇 명인가요? 등록 대상으로 선택' }),
  ).toBeDisabled();
  await good.check();
  await page.screenshot({ path: info.outputPath('registration-drafts.png') });
  await dialog
    .getByRole('textbox', { name: '평가 기준을 알려 주세요' })
    .fill('매출 질문의 응답 시간 상한을 1초로 바꿔 주세요.');
  await dialog.getByRole('button', { name: '도우미에게 보내기' }).click();
  await expect.poll(() => turns.length).toBe(2);
  await expect(good).not.toBeChecked();
  await good.check();
  await dialog
    .locator('.registration-draft-list')
    .getByRole('button', { name: /매출은 얼마인가요/ })
    .click();
  await expect(dialog.getByText('reference.csv · row 2', { exact: true })).toBeVisible();
  await expect(dialog.getByText('최대 1,000 ms 안에 응답')).toBeVisible();
  await page.screenshot({ path: info.outputPath('registration-detail.png') });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await dialog.evaluate((e) => e.scrollWidth <= e.clientWidth + 2)).toBe(true);
  await dialog.getByRole('button', { name: '선택한 1개 등록' }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath('registration-mobile.png') });
  const serious = (
    await new AxeBuilder({ page }).include('.evaluation-dialog').analyze()
  ).violations
    .filter((v) => v.impact === 'critical' || v.impact === 'serious')
    .map((v) => v.id);
  expect(serious).toEqual([]);
  await dialog.getByRole('button', { name: '선택한 1개 등록' }).click();
  await expect.poll(() => registered.length).toBe(1);
  expect(requests[0]).toMatchObject({ drafts: { good: 2 }, reviewed: true });
  await dialog.getByRole('button', { name: '기준 질문', exact: true }).click();
  await expect(dialog.getByText('매출 확인', { exact: true })).toBeVisible();
});

test('save an incomplete draft twice on page two, then select its current revision', async ({
  page,
}, info) => {
  const root = `/api/projects/${project}/evaluations/imports`;
  const drafts: RegistrationDraft[] = Array.from({ length: 26 }, (_, i) => ({
    id: `d${i}`,
    revision: 1,
    reference: {
      title: `기준 ${i + 1}`,
      question: `결제 ${i + 1}의 수는?`,
      suite: 'default',
      checks: [newCheck('status')],
      knowledge_refs: [],
      tables: [],
      replies: [],
      origin_question: '',
      reference_source: 'model_proposal',
      purpose: 'regression',
      category: '',
      subcategory: '',
      difficulty: 'unspecified',
      observed_outcome: 'unknown',
      observed_sql: '',
      origin_document: '',
      source_location: '',
      notes: '',
      archived: false,
    },
    source_file: '',
    source_location: '',
    source_quote: '',
    questions: [],
    reviewed: false,
    sql_confirmed: false,
    registered_case_id: '',
    issues: ['기대 결과를 확인해 주세요.'],
    ready: false,
  }));
  let revision = 1;
  const savedVersions: number[] = [];
  const registered: Record<string, number>[] = [];
  const session = (offset = 0): RegistrationSession => ({
    id: 'paged-import',
    revision,
    status: 'idle',
    created_at: '2026-10-09T08:00:00Z',
    files: [],
    drafts: drafts.slice(offset, offset + 25),
    messages: [],
    total: drafts.length,
    ready: drafts.filter((d) => d.ready).length,
    registered: drafts.filter((d) => d.registered_case_id).length,
    error: '',
    next: offset === 0 ? 25 : null,
    selectable: Object.fromEntries(drafts.filter((d) => d.ready).map((d) => [d.id, d.revision])),
    task_id: '',
    warnings: [],
  });
  await page.route(`**/projects/${project}/evaluations/imports**`, async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === root)
      return route.fulfill({
        json: { sessions: [{ ...session(), files: ['reference.csv'] }] },
      });
    if (route.request().method() === 'PUT') {
      const body = route.request().postDataJSON();
      const draft = drafts[25];
      expect(url.pathname).toBe(`${root}/paged-import/drafts/d25`);
      expect(body.revision).toBe(revision);
      expect(body.draft_revision).toBe(draft.revision);
      savedVersions.push(body.draft_revision);
      draft.reference = body.reference;
      draft.revision++;
      revision++;
      draft.ready = body.reference.checks.some((c: { kind: string }) => c.kind === 'number');
      draft.issues = draft.ready ? [] : ['기대 결과를 확인해 주세요.'];
      return route.fulfill({ json: { revision, draft } });
    }
    if (url.pathname.endsWith('/register')) {
      const body = route.request().postDataJSON();
      expect(body.revision).toBe(revision);
      expect(body.drafts).toEqual({ d25: 3 });
      registered.push(body.drafts);
      drafts[25].registered_case_id = 'registered-26';
      drafts[25].ready = false;
      revision++;
      return route.fulfill({ json: session() });
    }
    return route.fulfill({ json: session(Number(url.searchParams.get('offset') || 0)) });
  });
  await page.setViewportSize({ width: 1440, height: 1050 });
  await page.goto(`/projects/${project}`);
  await page.getByRole('button', { name: '지식 그래프 보기', exact: true }).click();
  await page
    .getByRole('dialog', { name: '지식 그래프', exact: true })
    .getByRole('button', { name: '지식 평가' })
    .click();
  const dialog = page.getByRole('dialog', { name: '지식 평가', exact: true });
  await dialog.getByRole('button', { name: '파일·대화로 등록', exact: true }).click();
  await dialog.getByRole('button', { name: '등록 이력', exact: true }).click();
  await dialog
    .getByRole('region', { name: '등록 이력', exact: true })
    .getByRole('button', { name: /reference.csv/ })
    .click();
  await expect(dialog.locator('.registration-draft-list li')).toHaveCount(25);
  await dialog
    .getByRole('navigation', { name: '등록 초안 페이지' })
    .getByRole('button', { name: '다음' })
    .click();
  await expect(dialog.locator('.registration-draft-list li')).toHaveCount(1);
  await dialog.locator('.registration-draft-list').getByRole('button').click();
  await dialog.getByRole('button', { name: '기준 다듬기' }).click();
  await dialog.getByRole('button', { name: '검토 내용 저장' }).click();
  await expect.poll(() => savedVersions).toEqual([1]);
  await expect(dialog.getByRole('button', { name: '검토 내용 저장' })).toBeEnabled();
  await dialog.getByRole('button', { name: /^숫자 결과/ }).click();
  await dialog.getByLabel('기대하는 값', { exact: true }).fill('12');
  await dialog.getByRole('button', { name: '검토 내용 저장' }).click();
  await expect.poll(() => savedVersions).toEqual([1, 2]);
  await expect(dialog.getByText('기대하는 값 12', { exact: true })).toBeVisible();
  await page.screenshot({ path: info.outputPath('registration-resaved.png') });
  await dialog.getByRole('button', { name: '선택하고 목록으로' }).click();
  await dialog.getByRole('button', { name: '선택한 1개 등록' }).click();
  await expect.poll(() => registered).toEqual([{ d25: 3 }]);
});

test('long conversations keep the composer visible and preserve the place being read', async ({
  page,
}, info) => {
  const root = `/api/projects/${project}/evaluations/imports`;
  const longReply = Array.from(
    { length: 14 },
    (_, i) =>
      `**확인할 기준 ${i + 1}**\n\n질문과 기대하는 결과를 함께 정리합니다. 조회 기간, 중복 처리와 금액 단위를 확인하고 기준을 보완할 수 있습니다.`,
  ).join('\n\n');
  const session: RegistrationSession = {
    id: 'long-chat',
    revision: 1,
    status: 'idle',
    created_at: '2026-10-09T09:00:00Z',
    files: [],
    drafts: [],
    messages: [
      { role: 'user', text: '안녕', at: '2026-10-09T09:00:00Z' },
      { role: 'assistant', text: longReply, at: '2026-10-09T09:00:01Z' },
    ],
    total: 0,
    ready: 0,
    registered: 0,
    error: '',
    next: null,
    selectable: {},
    task_id: '',
    warnings: [],
  };
  await page.route(`**/projects/${project}/evaluations/imports**`, (route) =>
    route.fulfill({
      json:
        new URL(route.request().url()).pathname === root
          ? { sessions: [{ ...session, files: [] }] }
          : session,
    }),
  );
  let release = () => {};
  const reply = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route('**/evaluator/**', async (route) => {
    const request = route.request().postDataJSON();
    await reply;
    session.messages.push(
      { role: 'user', text: request.message, at: '2026-10-09T09:01:00Z' },
      {
        role: 'assistant',
        text: `새로 확인할 내용을 이어서 정리합니다.\n\n${longReply}`,
        at: '2026-10-09T09:01:01Z',
      },
    );
    session.revision++;
    return route.fulfill({
      contentType: 'text/event-stream',
      body: [
        { type: 'started' },
        { type: 'text', text: session.messages.at(-1)!.text },
        { type: 'done', session_id: session.id },
      ]
        .map((event) => `data: ${JSON.stringify(event)}\n\n`)
        .join(''),
    });
  });
  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto(`/projects/${project}`);
    await page.getByRole('button', { name: '지식 그래프 보기', exact: true }).click();
    await page
      .getByRole('dialog', { name: '지식 그래프', exact: true })
      .getByRole('button', { name: '지식 평가', exact: true })
      .click();
    const dialog = page.getByRole('dialog', { name: '지식 평가', exact: true });
    await dialog.getByRole('button', { name: '파일·대화로 등록', exact: true }).click();
    await dialog.getByRole('button', { name: '등록 이력', exact: true }).click();
    const history = dialog.getByRole('region', { name: '등록 이력', exact: true });
    await expect(history).toBeInViewport({ ratio: 1 });
    await expect(history).toHaveCSS('opacity', '1');
    await page.screenshot({ path: info.outputPath('registration-history-combo.png') });
    await page.keyboard.press('Escape');
    await expect(dialog).toBeVisible();
    await dialog.getByRole('button', { name: '등록 이력', exact: true }).click();
    await history.getByRole('button', { name: /^대화에서 작성/ }).click();
    const thread = dialog.getByRole('region', { name: '등록 대화 내용', exact: true });
    const input = dialog.getByRole('textbox', { name: '평가 기준을 알려 주세요', exact: true });
    const send = dialog.getByRole('button', { name: '도우미에게 보내기', exact: true });
    await expect(thread.getByText('안녕', { exact: true })).toBeAttached();
    await expect.poll(() => thread.evaluate((el) => el.scrollHeight > el.clientHeight)).toBe(true);
    for (const viewport of [
      { width: 1440, height: 1000 },
      { width: 1280, height: 720 },
      { width: 980, height: 600 },
      { width: 390, height: 844 },
      { width: 390, height: 520 },
    ]) {
      await page.setViewportSize(viewport);
      await input.fill('확인하고 싶은 질문과 기대 결과를 이어서 적습니다.\n'.repeat(10));
      await expect(send).toBeInViewport({ ratio: 1 });
      await expect(dialog.locator('.registration-footer')).toHaveCount(0);
      const layout = await dialog.locator('.registration-conversation').evaluate((pane) => {
        const bounds = pane.getBoundingClientRect();
        const composer = pane.querySelector('.registration-composer')!.getBoundingClientRect();
        const button = pane.querySelector<HTMLButtonElement>('.registration-send .button')!;
        const hit = button.getBoundingClientRect();
        return {
          contained: composer.top >= bounds.top && composer.bottom <= bounds.bottom,
          clickable: button.contains(
            document.elementFromPoint(hit.x + hit.width / 2, hit.y + hit.height / 2),
          ),
          noHorizontalScroll: pane.scrollWidth <= pane.clientWidth + 2,
        };
      });
      expect(layout).toEqual({ contained: true, clickable: true, noHorizontalScroll: true });
      if (viewport.width === 1280 || viewport.height === 520)
        await page.screenshot({
          path: info.outputPath(`registration-chat-${viewport.width}x${viewport.height}.png`),
        });
    }
    await input.fill('다음 기준도 함께 정리해 줘.');
    await send.click();
    await expect(thread.getByText('다음 기준도 함께 정리해 줘.', { exact: true })).toBeVisible();
    // Up as a reader goes, by the wheel: what was sent is still being laid out, and a jump
    // no one's hand made can be overtaken by the thread following its own end.
    await thread.hover();
    await wheelToEdge(page, thread, 'up');
    await expect(dialog.getByRole('button', { name: '맨 아래로', exact: true })).toBeVisible();
    release();
    await expect(
      thread.getByText('새로 확인할 내용을 이어서 정리합니다.', { exact: true }),
    ).toBeAttached();
    await expect.poll(() => thread.evaluate((el) => el.scrollTop)).toBeLessThan(5);
    await expect(dialog.getByRole('button', { name: '파일·대화', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await dialog.getByRole('button', { name: '맨 아래로', exact: true }).click();
    await expect
      .poll(() => thread.evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight))
      .toBeLessThan(3);
    await dialog.getByRole('button', { name: '파일 추가', exact: true }).click();
    const upload = page.getByRole('dialog', { name: '파일에서 평가 문항 가져오기', exact: true });
    await expect(upload).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(upload).toHaveCount(0);
    await expect(dialog).toBeVisible();
    await expect(input).toBeFocused();
    const violations = (
      await new AxeBuilder({ page }).include('.evaluation-dialog').analyze()
    ).violations
      .filter((v) => v.impact === 'serious' || v.impact === 'critical')
      .map((v) => v.id);
    expect(violations).toEqual([]);
  } finally {
    release();
  }
});
