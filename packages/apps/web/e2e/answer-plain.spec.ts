import { conversationHistory } from './conversation-navigation';
import { expect, test, type Page } from '@playwright/test';
import { showcase, showcaseQuestions } from './showcase';

// A reply in words alone (a greeting's, a chat's, a question asked back, a refusal) is said
// in the conversation as prose, with no card; an answer that carries data keeps its card.
// A reply arriving now comes in group by group; one already in the
// conversation is simply there. PLAIN_SHOTS=dir keeps pictures of both, and of the reveal.

const NAME = 'e2e answer plain';
const ARN = 'arn:aws:bedrock-agentcore:ap-northeast-2:123456789012:runtime/knoria_answerer-x';
const shots = process.env.PLAIN_SHOTS;
const made: string[] = [];
test.afterEach(async ({ request }) => {
  for (const id of made.splice(0)) {
    await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
  }
});

const GREETING =
  '안녕하세요! 이 프로젝트의 데이터에 대해 답해 드리는 Knoria입니다. 매출이나 주문, 방문자처럼 지식에 있는 것을 물어보시면 표와 그래프로 보여 드릴게요.';

const said = (
  id: string,
  question: string,
  status: string,
  more: Record<string, unknown> = {},
  error = '',
) => ({
  id,
  conversation_id: 'c1',
  question,
  asked_at: '2026-10-07T10:00:00Z',
  finished_at: '2026-10-07T10:00:02Z',
  status,
  error,
  term_answer: null,
  knowledge_added: null,
  answer: {
    question,
    status,
    engine: 'queryspec',
    fallthrough: [],
    spec: null,
    sql: '',
    columns: [],
    rows: [],
    notes: [],
    message: '',
    clarification: null,
    knowledge_version: 12,
    elapsed_ms: {},
    scanned_bytes: 0,
    ...more,
  },
});

const greeting = said('g1', '안녕', 'chat', { message: GREETING });
const chat = said('g2', '고마워요, 오늘 하루도 힘내요', 'chat', {
  message: '고맙습니다. 궁금한 숫자가 생기면 언제든 물어봐 주세요.',
});
const askedBack = said('g3', '활성 회원은 몇 명이야?', 'needs_clarification', {
  clarification: {
    kind: 'term',
    term: '활성 회원',
    question: '‘활성 회원’은 어떤 회원을 말씀하시는 건가요?',
    options: [
      { label: '최근 30일 안에 로그인한 회원', description: '', meaning: 'login', refers: [] },
      { label: '최근 30일 안에 구매한 회원', description: '', meaning: 'bought', refers: [] },
    ],
  },
});
const refused = {
  ...said('g4', '경쟁사 매출도 알려줘', 'not_answerable'),
  error: '이 프로젝트의 데이터에는 경쟁사 매출이 없어 답할 수 없습니다.',
};
// A breakdown with a table, from the showcase, as the data answer beside them.
const data = { ...showcaseQuestions[1], id: 'g5' };
const history = [greeting, chat, askedBack, refused, data];

async function opened(page: Page, questions: unknown[], config?: Record<string, unknown>) {
  const created = await page.request.post('/api/projects', {
    data: { name: NAME, description: '' },
  });
  const { id } = await created.json();
  made.push(id);
  if (config) await page.route('**/config.json', (r) => r.fulfill({ json: config }));
  await showcase(page, id);
  await page.route(`**/api/projects/${id}/chat/conversations/c1/questions`, (r) =>
    r.fulfill({ json: { questions } }),
  );
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto(`/projects/${id}`);
  return id;
}

async function openConversation(page: Page) {
  await conversationHistory(page);
  await page
    .getByRole('button', { name: new RegExp(showcaseQuestions[0].question) })
    .first()
    .click();
}

test('words alone are said as prose, a data answer keeps its card, and history is not replayed', async ({
  page,
}) => {
  await opened(page, history);
  await openConversation(page);
  const thread = page.locator('.question-thread');
  await expect(thread.getByRole('table').first()).toBeVisible();
  await page.waitForTimeout(1200);
  if (shots) {
    await thread.evaluate((el) => (el.scrollTop = 0));
    await page.screenshot({ path: `${shots}/history-top.png` });
    await thread.evaluate((el) => (el.scrollTop = el.scrollHeight));
    await page.screenshot({ path: `${shots}/history-bottom.png` });
  }
  const reply = (status: string) => thread.locator(`.qa-answer[data-status='${status}']`);
  for (const status of ['chat', 'needs_clarification', 'not_answerable']) {
    await expect(reply(status).first()).not.toHaveClass(/\bqa-card\b/);
  }
  await expect(reply('answered')).toHaveClass(/\bqa-card\b/);
  // The user's own words keep their bubble: a fill of its own (the theme's tint), never none.
  await expect(thread.locator('.qa-question').first()).not.toHaveCSS(
    'background-color',
    'rgba(0, 0, 0, 0)',
  );
  // The greeting's suggestions are still under it.
  await expect(reply('chat').first().locator('.answer-suggestions button').first()).toBeVisible();
  // Read from the history, nothing comes in again.
  await expect(thread.locator('.qa-answer[data-arrived]')).toHaveCount(0);
  await expect(thread.locator('.reveal-word')).toHaveCount(0);
  await expect(reply('chat').first()).toContainText(GREETING);
});

/** Says hello now, through the answerer's stream: the reply arrives while the page is open. */
async function greetedLive(page: Page) {
  let stored: unknown[] = [];
  await opened(page, [], { auth: 'dev', answererRuntimeArn: ARN, answerStream: true });
  // The conversation holds the greeting once it is answered.
  await page.route('**/api/projects/*/chat/conversations/c1/questions', (r) =>
    r.fulfill({ json: { questions: stored } }),
  );
  const running = { ...greeting, status: 'running', finished_at: null, answer: null };
  await page.route('**/answerer/**', async (route) => {
    // Long enough on its way for the reading to be seen, as it is.
    await new Promise((done) => setTimeout(done, 900));
    stored = [greeting];
    const events = [
      { type: 'accepted', question_id: 'g1', question: running },
      { type: 'stage', stage: 'queryspec', step: 'interpret', tried: [] },
      { type: 'text', text: GREETING },
      { type: 'answer', question_id: 'g1', answer: greeting.answer, question: greeting },
      { type: 'done', question_id: 'g1' },
    ];
    await route.fulfill({
      headers: { 'content-type': 'text/event-stream' },
      body: events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join(''),
    });
  });
  const box = page.getByLabel('질문', { exact: true });
  await expect(box).toBeEnabled();
  await box.fill('안녕');
  await box.press('Enter');
  // Pending work has one request-level indicator and no empty answer card.
  const onItsWay = page.locator('.request-work');
  await expect(onItsWay).toBeVisible();
  await expect(page.locator('.qa-card')).toHaveCount(0);
  await expect(onItsWay.locator('.thinking-indicator')).toBeVisible();
  await expect(page.locator('.thinking-indicator')).toHaveCount(1);
  const reply = page.locator('.qa-answer[data-arrived]');
  await expect(reply).toHaveCount(1, { timeout: 10_000 });
  return reply;
}

/** The reply's own animations, held at their start the moment it arrives (for pictures). */
function holdTheReveal() {
  const held = (el: Element) => el.closest('.qa-answer[data-arrived]') !== null;
  new MutationObserver(() => {
    // Asked for, the animations are made from the styles as they now are.
    for (const a of document.getAnimations()) {
      const target = (a.effect as KeyframeEffect | null)?.target;
      if (target && held(target) && a.playState === 'running') {
        a.pause();
        a.currentTime = 0;
      }
    }
  }).observe(document, { subtree: true, childList: true, attributes: true });
}

/** Every animation of the reply as it is `at` ms after it arrived. */
function revealAt(at: number) {
  for (const a of document.getAnimations()) {
    const target = (a.effect as KeyframeEffect | null)?.target;
    if (target?.closest('.qa-answer[data-arrived]')) a.currentTime = at;
  }
}

test('a reply arriving now comes in group by group, all of it in the page at once', async ({
  page,
}) => {
  if (shots) await page.addInitScript(holdTheReveal);
  const reply = await greetedLive(page);
  // Every word is in the page the moment it comes, for a screen reader; only how it is
  // drawn is staggered.
  await expect(reply).toContainText(GREETING);
  await expect(reply).not.toHaveClass(/\bqa-card\b/);
  const words = reply.locator('.reveal-word');
  expect(await words.count()).toBeGreaterThan(8);
  const delays = await words.evaluateAll((all) =>
    all.map((w) => parseFloat(getComputedStyle(w).animationDelay)),
  );
  expect(delays[0]).toBe(0);
  expect(delays.at(-1)).toBeGreaterThan(0);
  expect(delays).toEqual([...delays].sort((a, b) => a - b));
  await expect(words.first()).toHaveCSS('animation-name', 'reveal-word-in');
  // Where no spaces are written a whole sentence is one word: a box of its own would begin
  // it on a new line, and the lines would change once it is only text.
  await expect(words.first()).toHaveCSS('display', 'inline');
  if (shots) {
    // The reveal frame by frame: every animation held at the same moment.
    const area = page.locator('.question-thread');
    for (let frame = 0; frame < 16; frame += 1) {
      await page.evaluate(revealAt, frame * 60);
      await area.screenshot({ path: `${shots}/reveal-${String(frame).padStart(2, '0')}.png` });
    }
  }
});

test('with reduced motion a reply arriving now is simply there', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const reply = await greetedLive(page);
  await expect(reply).toContainText(GREETING);
  await expect(reply.locator('.reveal-word').first()).toHaveCSS('animation-name', 'none');
  await expect(reply.locator('.answer-suggestions')).toHaveCSS('animation-name', 'none');
  const glass = await reply.evaluate((el) => getComputedStyle(el, '::before').transitionDuration);
  // The glass a card lets go goes at once (base.css holds every transition to 1ms).
  expect(glass.split(',').every((d) => parseFloat(d) <= 0.001)).toBe(true);
});

test('the reveal as it plays, recorded', async ({ browser }, info) => {
  test.skip(!shots, 'PLAIN_SHOTS names where the recording goes');
  const context = await browser.newContext({
    baseURL: info.project.use.baseURL,
    locale: 'ko-KR',
    viewport: { width: 1440, height: 1000 },
    recordVideo: { dir: `${shots}/video`, size: { width: 1440, height: 1000 } },
  });
  const page = await context.newPage();
  await greetedLive(page);
  await page.waitForTimeout(2500);
  await context.close();
});
