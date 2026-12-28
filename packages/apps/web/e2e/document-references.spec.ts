import { expect, test } from '@playwright/test';
import { routeRuntime } from './runtime';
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
  const markdownExcerpt = [
    '## 구매 승인 기준',
    '',
    '**구매 전 승인**이 필요한 요청은 아래 기준으로 준비합니다. 요청 번호는 `REQ-101`처럼 기록합니다.',
    '',
    '| 요청 유형 | 사전 승인 담당자 | 필요한 증빙 자료 | 기록 및 보관 위치 |',
    '| --- | --- | --- | --- |',
    '| 일반 비품 | 팀 책임자 | 구매 목적과 견적서 | 팀 구매 요청함 |',
    '| 업무용 소프트웨어 | 팀 책임자와 시스템 담당자 | 사용 범위와 이용 기간 | 소프트웨어 관리 대장 |',
    '| 외부 서비스 | 팀 책임자와 계약 담당자 | 제안서와 계약 조건 | 계약 문서 보관함 |',
    '',
    '- 구매 목적과 수량을 확인합니다.',
    '- 필요한 증빙을 첨부한 뒤 승인을 요청합니다.',
    '',
    '```text',
    'request: REQ-101',
    'status: awaiting approval',
    '```',
  ].join('\n');
  const passage = (segment: number) => ({
    document_id: 'purchase-policy',
    document_name: 'Purchase policy',
    collection_id: '',
    path: 'team-guides/purchase-policy.md',
    section: ['구매 승인 기준', '증빙 자료 확인', '제출 절차'][segment],
    page: segment + 1,
    segment,
    last_modified: date,
    text:
      segment === 0
        ? markdownExcerpt
        : '구매 요청은 팀의 승인 기준을 따라야 합니다. 요청 금액과 증빙 자료를 확인한 뒤 담당자의 승인을 받으세요. '.repeat(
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
    narration: [
      {
        sequence: 1,
        source: 'agent',
        kind: 'preface',
        text: '구매 정책과 승인 절차를 확인하겠습니다.',
      },
    ],
    published_sections: [
      {
        id: 'document-answer:section:0',
        index: 0,
        text: '구매 금액에 맞는 승인 단계와 필요한 증빙을 확인하세요.',
        kinds: ['source'],
        references: [{ id: 'purchase-policy', kind: 'source' }],
      },
      {
        id: 'document-answer:section:1',
        index: 1,
        text: '승인 담당자는 구매 요청과 첨부 자료를 검토합니다.',
        kinds: ['source'],
        references: [{ id: 'approval-node', kind: 'source', document_id: 'approval-guide' }],
      },
    ],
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
  await routeRuntime(page, () => {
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

  const body = page.locator('.agent-prose');
  const bodyFirst = body.getByRole('button', { name: '[1] Purchase policy 인용한 구절 보기' });
  const bodySecond = body.getByRole('button', { name: '[2] Approval guide 인용한 구절 보기' });
  await expect(bodyFirst).toBeVisible();
  await expect(bodySecond).toBeVisible();
  await expect(body.locator('[data-answer-section="document-answer:section:0"] > p')).toHaveCSS(
    'display',
    'inline',
  );
  await expect(body.locator('p').first()).toHaveText('구매 정책과 승인 절차를 확인하겠습니다.');
  await expect(body.locator('p').first().getByRole('button')).toHaveCount(0);
  await body.screenshot({ path: testInfo.outputPath('document-references-body.png') });
  await bodyFirst.focus();
  await page.keyboard.press('Enter');
  const sharedPopup = page.getByRole('dialog', { name: '인용한 구절', exact: true });
  await expect(sharedPopup.getByRole('heading', { name: 'Purchase policy' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(bodyFirst).toBeFocused();
  await bodySecond.click();
  await expect(sharedPopup.getByRole('heading', { name: 'Approval guide' })).toBeVisible();
  await expect(sharedPopup.locator('blockquote')).toHaveCount(1);
  await page.keyboard.press('Escape');
  await expect(bodySecond).toBeFocused();

  const first = card.getByRole('button', { name: '[1] Purchase policy 인용한 구절 보기' });
  expect(await bodyFirst.getAttribute('aria-controls')).toBe(
    await first.getAttribute('aria-controls'),
  );
  await first.focus();
  await page.keyboard.press('Enter');
  const popup = page.getByRole('dialog', { name: '인용한 구절', exact: true });
  await expect(popup).toBeVisible();
  await expect(popup.getByText('인용 3곳', { exact: true })).toBeVisible();
  await expect(popup.getByText('Approval guide', { exact: true })).toHaveCount(0);
  const markdown = popup.locator('.document-reference-markdown').first();
  await expect(
    markdown.getByRole('heading', { name: '구매 승인 기준', exact: true }),
  ).toBeVisible();
  const table = markdown.getByRole('table');
  await expect(table.getByRole('columnheader')).toHaveCount(4);
  await expect(table.getByRole('row')).toHaveCount(4);
  await expect(
    table.getByRole('cell', { name: '소프트웨어 관리 대장', exact: true }),
  ).toBeVisible();
  await expect(markdown.locator('strong')).toHaveText('구매 전 승인');
  await expect(markdown.getByRole('listitem')).toHaveCount(2);
  await expect(markdown.locator('pre code')).toContainText('status: awaiting approval');
  await popup.screenshot({ path: testInfo.outputPath('document-references-markdown-desktop.png') });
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
  await expect(table).toBeVisible();
  const tableDimensions = await table.evaluate((node) => ({
    width: node.clientWidth,
    scrollWidth: node.scrollWidth,
  }));
  expect(tableDimensions.scrollWidth).toBeGreaterThan(tableDimensions.width);
  const popupDimensions = await popup.evaluate((node) => ({
    width: node.clientWidth,
    scrollWidth: node.scrollWidth,
  }));
  expect(popupDimensions.scrollWidth).toBeLessThanOrEqual(popupDimensions.width);
  await popup.screenshot({ path: testInfo.outputPath('document-references-markdown-mobile.png') });
  await table.evaluate((node) => {
    node.scrollLeft = node.scrollWidth;
  });
  await expect.poll(() => table.evaluate((node) => node.scrollLeft)).toBeGreaterThan(0);
  await popup.screenshot({ path: testInfo.outputPath('document-references-mobile.png') });
  await page.keyboard.press('Escape');
  await card.getByRole('button', { name: '[2] Approval guide 인용한 구절 보기' }).click();
  await expect(
    popup.getByText('승인 담당자는 구매 요청과 첨부한 증빙 자료를 확인합니다.', { exact: true }),
  ).toBeVisible();
  await expect(popup.locator('blockquote')).toHaveCount(1);
  expect(errors).toEqual([]);
});
