import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';
import { showcase } from './showcase';
import type { RegistrationSession } from '../src/lib/evaluation-imports';
import type { ReferenceCase } from '../src/lib/evaluations';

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
  await expect(dialog.locator('.registration-drop')).toBeVisible();
  await page.screenshot({ path: info.outputPath('registration-empty.png') });
  const data = await page.evaluateHandle(() => {
    const transfer = new DataTransfer();
    transfer.items.add(
      new File(['분류,질문,기준\n매출,매출은 얼마인가요?,12'], 'reference.csv', {
        type: 'text/csv',
      }),
    );
    return transfer;
  });
  await dialog.locator('.registration-drop').dispatchEvent('drop', { dataTransfer: data });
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
