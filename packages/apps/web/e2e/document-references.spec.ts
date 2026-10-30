import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

// This browser fixture serves every data request locally; no model or deployed data is read.
test('numbered document references open focused excerpts with stable scrolling on desktop and mobile', async ({
  page,
}, testInfo) => {
  const project = 'document-reference-preview';
  const date = '2026-10-30T09:00:00Z';
  const question = {
    id: 'document-answer',
    conversation_id: 'c1',
    question: '팀 구매 요청에는 어떤 승인 절차와 증빙 자료가 필요한가요?',
    asked_at: date,
    finished_at: date,
    status: 'chat',
    response_language: 'ko',
    error: '',
    term_answer: null,
    knowledge_added: null,
    parts: [],
    answer: {
      status: 'chat',
      question: '',
      message:
        '구매 금액에 맞는 승인 단계와 필요한 증빙을 확인하세요. 아래 자료에서 관련 내용을 볼 수 있습니다.',
      spec: null,
      sql: '',
      columns: [],
      rows: [],
      notes: [],
      clarification: null,
      knowledge_version: 12,
      elapsed_ms: {},
      scanned_bytes: 0,
    },
  };
  const passage = (segment: number) => ({
    document_id: 'purchase-policy',
    document_name: 'Purchase policy',
    collection_id: '',
    path: 'team-guides/purchase-policy.md',
    section: ['구매 승인 기준', '증빙 자료 확인', '제출 절차'][segment],
    page: segment + 1,
    segment,
    last_modified: date,
    text: '구매 요청은 팀의 승인 기준을 따라야 합니다. 요청 금액과 증빙 자료를 확인한 뒤 담당자의 승인을 받으세요. '.repeat(
      14,
    ),
    source_url: 'https://docs.example.com/purchase-policy',
    uri: '',
    via: 'get_document_evidence',
  });
  const turn = {
    id: question.id,
    conversation_id: 'c1',
    status: 'completed',
    cancel_requested: false,
    created_at: date,
    finished_at: date,
    model_id: 'synthetic',
    calls: [],
    question_ids: [],
    model_calls: 1,
    input_tokens: 0,
    output_tokens: 0,
    model_usd: 0,
    withheld: '',
    revision: 1,
    document_evidence: [
      passage(0),
      passage(1),
      passage(2),
      {
        ...passage(0),
        document_id: 'approval-guide',
        document_name: 'Approval guide',
        text: '승인 담당자는 구매 요청과 첨부한 증빙 자료를 확인합니다.',
        source_url: 'https://docs.example.com/approval-guide',
      },
    ],
  };
  await page.route('**/config.json', (route) =>
    route.fulfill({
      json: { auth: 'dev', realtime: false, agentChat: true, answererRuntimeArn: 'test-runtime' },
    }),
  );
  await page.route('**/api/**', (route) => {
    const path = new URL(route.request().url()).pathname;
    const root = `/api/projects/${project}`;
    if (path === root)
      return route.fulfill({
        json: {
          id: project,
          name: '문서 근거 미리보기',
          description: '',
          role: 'viewer',
          created_at: date,
          updated_at: date,
          knowledge_languages: ['ko'],
        },
      });
    if (path.endsWith('/documents')) return route.fulfill({ json: { documents: [] } });
    if (path.endsWith('/document-collections')) return route.fulfill({ json: { collections: [] } });
    if (path.endsWith('/web-sources')) return route.fulfill({ json: { sources: [] } });
    if (path.endsWith('/analyses')) return route.fulfill({ json: { analyses: [] } });
    if (path.endsWith('/knowledge/review/settings'))
      return route.fulfill({ json: { enabled: false } });
    return route.fulfill({ status: 404, json: { detail: 'Not needed in this fixture' } });
  });
  await showcase(page, project);
  await page.route(`**/api/projects/${project}/chat/question-options`, (route) =>
    route.fulfill({
      json: {
        agent_chat: true,
        models: [{ id: 'synthetic', label: 'Test model' }],
        default_model: 'synthetic',
        can_stop: true,
      },
    }),
  );
  await page.route(`**/api/projects/${project}/chat/conversations/c1/questions`, (route) =>
    route.fulfill({ json: { questions: [question] } }),
  );
  await page.route(`**/api/projects/${project}/chat/conversations/c1/turns`, (route) =>
    route.fulfill({ json: { turns: [turn] } }),
  );
  await page.route('**/answerer/**', () => {
    throw new Error('This fixture must not start a model');
  });
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.goto(`/projects/${project}?conversation=c1`);
  const card = page.getByRole('region', { name: '자료에서 찾은 답' });
  await expect(card).toBeVisible();
  await expect(card.locator('blockquote')).toHaveCount(0);
  await expect(card.getByRole('button', { name: /^\[1\]/ })).toHaveCount(1);
  await expect(card.getByRole('button', { name: /^\[2\]/ })).toHaveCount(1);
  const box = await card.boundingBox();
  expect(box!.height).toBeLessThan(180);
  await card.screenshot({ path: testInfo.outputPath('document-references-card.png') });

  const first = card.getByRole('button', { name: '[1] Purchase policy 인용한 구절 보기' });
  await first.focus();
  await page.keyboard.press('Enter');
  const popup = page.getByRole('dialog', { name: '인용한 구절', exact: true });
  await expect(popup).toBeVisible();
  await expect(popup.getByText('인용 3곳', { exact: true })).toBeVisible();
  await expect(popup.getByText('Approval guide', { exact: true })).toHaveCount(0);
  const header = popup.getByRole('heading', { name: '인용한 구절', exact: true });
  const before = await header.boundingBox();
  const scroll = popup.locator('.document-reference-scroll');
  await scroll.hover();
  await page.mouse.wheel(0, 600);
  await expect.poll(() => scroll.evaluate((node) => node.scrollTop)).toBeGreaterThan(0);
  expect((await header.boundingBox())!.y).toBe(before!.y);
  await popup.screenshot({ path: testInfo.outputPath('document-references-popup.png') });
  await page.keyboard.press('Escape');
  await expect(popup).not.toBeVisible();
  await expect(first).toBeFocused();

  await page.setViewportSize({ width: 390, height: 844 });
  await first.click();
  await expect(popup).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  const popupBox = await popup.boundingBox();
  expect(popupBox!.width).toBeLessThanOrEqual(390);
  expect(popupBox!.height).toBeLessThanOrEqual(844);
  await expect(popup.getByRole('button', { name: '닫기', exact: true })).toBeInViewport();
  await expect(popup.getByRole('link', { name: '원본 페이지 열기' })).toBeInViewport();
  await expect(popup.locator('.document-reference-quotes > li').first()).toHaveCSS('opacity', '1');
  await popup.screenshot({ path: testInfo.outputPath('document-references-mobile.png') });
  await page.keyboard.press('Escape');
  await card.getByRole('button', { name: '[2] Approval guide 인용한 구절 보기' }).click();
  await expect(
    popup.getByText('승인 담당자는 구매 요청과 첨부한 증빙 자료를 확인합니다.', { exact: true }),
  ).toBeVisible();
  await expect(popup.locator('blockquote')).toHaveCount(1);
  expect(errors).toEqual([]);
});
