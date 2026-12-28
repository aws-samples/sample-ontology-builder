import { conversationHistory } from './conversation-navigation';
import { expect, test } from '@playwright/test';
import { routeRuntime } from './runtime';
import { agentChatOn, showcase, showcaseQuestions } from './showcase';

test('an agent turn shows its tool history and its markdown, with no starters and no data-query POST', async ({
  page,
}) => {
  const created = await page.request.post('/api/projects', { data: { name: 'agent UI test' } });
  const { id } = await created.json();
  try {
    await showcase(page, id);
    await agentChatOn(page, id);
    const question = {
      id: 'agent-turn-1',
      conversation_id: 'agent-conversation',
      question: '매출 정의를 알려줘',
      status: 'running',
      asked_at: new Date().toISOString(),
      finished_at: null,
      answer: null,
      error: '',
      term_answer: null,
      knowledge_added: null,
    };
    const turn = {
      id: question.id,
      conversation_id: question.conversation_id,
      status: 'running',
      cancel_requested: false,
      created_at: question.asked_at,
      finished_at: null,
      model_id: 'claude',
      calls: [],
      question_ids: [],
      model_calls: 0,
      input_tokens: 0,
      output_tokens: 0,
      model_usd: 0,
      withheld: '',
    };
    let currentQuestion: unknown = question;
    let currentTurn: unknown = turn;
    let dataPosts = 0;
    await page.route(`**/api/projects/${id}/chat/questions`, (route) => {
      if (route.request().method() === 'POST') dataPosts++;
      return route.fallback();
    });
    await page.route(`**/api/projects/${id}/chat/turns`, (route) =>
      route.fulfill({ status: 202, json: { turn, question } }),
    );
    await page.route(
      `**/api/projects/${id}/chat/conversations/agent-conversation/questions`,
      (route) => route.fulfill({ json: { questions: [currentQuestion] } }),
    );
    await page.route(`**/api/projects/${id}/chat/conversations/agent-conversation/turns`, (route) =>
      route.fulfill({ json: { turns: [currentTurn] } }),
    );
    const { wakes } = await routeRuntime(page, async (route) => {
      expect(route.request().postDataJSON()).toEqual({
        action: 'agent_run',
        project_id: id,
        turn_id: question.id,
      });
      currentTurn = {
        ...turn,
        status: 'completed',
        calls: [
          { id: 'call-1', name: 'list_metrics', status: 'completed', elapsed_ms: 30 },
          { id: 'call-2', name: 'list_metrics', status: 'completed', elapsed_ms: 30 },
          { id: 'call-3', name: 'get_metric', status: 'completed', elapsed_ms: 40 },
        ],
      };
      currentQuestion = {
        ...question,
        status: 'chat',
        answer: {
          question: question.question,
          status: 'chat',
          message:
            '**매출**은 결제 완료 거래의 금액 합계입니다.\n\n- 환불 거래는 제외합니다.\n- 결제일 기준으로 집계합니다.',
          columns: [],
          rows: [],
          sql: '',
          spec: null,
          notes: [],
          elapsed_ms: {},
          scanned_bytes: 0,
          knowledge_version: 1,
          clarification: null,
        },
      };
      await route.fulfill({
        contentType: 'text/event-stream',
        body: [
          { type: 'agent_turn', turn: currentTurn },
          { type: 'answer', question_id: question.id, question: currentQuestion, answer: null },
          { type: 'done', question_id: question.id },
        ]
          .map((event) => `data: ${JSON.stringify(event)}\n\n`)
          .join(''),
      });
    });
    await page.goto(`/projects/${id}`);
    const box = page.getByLabel('질문', { exact: true });
    await expect(box).toBeEnabled();
    await box.fill(question.question);
    await box.press('Enter');
    const reply = page.locator('.question-thread .answer-chat-text');
    await expect(reply).toContainText('결제 완료 거래의 금액 합계');
    await expect(reply.locator('strong')).toHaveText('매출');
    await expect(reply.getByRole('listitem')).toHaveText([
      '환불 거래는 제외합니다.',
      '결제일 기준으로 집계합니다.',
    ]);
    await expect(reply).not.toContainText('**');
    // The project's starters are about other metrics: not offered under an answer that read one.
    await expect(page.locator('.question-thread .answer-suggestions')).toHaveCount(0);
    // A definition reply has no answer details: its work settles to one plain line, with
    // no progress popup beside it.
    await expect(page.locator('.current-stage-settled')).toContainText('확인 완료');
    await expect(page.locator('button.current-stage-settled')).toHaveCount(0);
    await expect(page.getByRole('button', { name: /진행 기록/ })).toHaveCount(0);
    expect(dataPosts).toBe(0);
    expect(wakes()).toBe(1);
  } finally {
    await page.request.delete(`/api/projects/${id}`, { data: { confirm: 'agent UI test' } });
  }
});

test('off, a conversation opened reads no agent turns', async ({ page }) => {
  const created = await page.request.post('/api/projects', { data: { name: 'agent off test' } });
  const { id } = await created.json();
  try {
    await showcase(page, id);
    const turnReads: string[] = [];
    page.on('request', (request) => {
      if (/\/chat\/(turns|conversations\/[^/]+\/turns)/.test(request.url()))
        turnReads.push(request.url());
    });
    await page.goto(`/projects/${id}`);
    await conversationHistory(page);
    await page
      .getByRole('button', { name: new RegExp(showcaseQuestions[0].question) })
      .first()
      .click();
    await expect(page.locator('.question-thread').getByRole('table').first()).toBeVisible();
    expect(turnReads).toEqual([]);
  } finally {
    await page.request.delete(`/api/projects/${id}`, { data: { confirm: 'agent off test' } });
  }
});
