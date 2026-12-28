import { expect, test, type Locator, type Page } from '@playwright/test';
import { oneAnswer } from './one-answer';

// Where a conversation stands: at its end when it is opened, and where its reader is when
// they are up in it. The answer is this test's own.

const NAME = 'e2e conversation end';
const made: string[] = [];
test.afterEach(async ({ request }) => {
  for (const id of made.splice(0))
    await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
});

/** A conversation of one answer, a table under a few lines, opened. */
async function opened(page: Page) {
  const created = await page.request.post('/api/projects', {
    data: { name: NAME, description: '' },
  });
  const { id } = await created.json();
  made.push(id);
  await oneAnswer(page, id, {
    question: '8월 매장별 매출',
    message: [
      '**성수 본점**의 매출이 가장 높고 매장 10은 가장 낮습니다.',
      '- 반품은 뺐습니다.\n- 문을 닫은 매장은 표에 없습니다.\n- 8월에 문을 연 매장은 연 날부터 셉니다.',
      '매장마다 연 날이 달라 하루 평균으로 견주면 차례가 바뀔 수 있습니다.',
    ].join('\n\n'),
    columns: ['매장', '매출'],
    types: ['varchar', 'bigint'],
    readings: ['', 'number'],
    figures: 1,
    rows: Array.from({ length: 10 }, (_, i) => [`매장 ${i + 1}`, String(184203100 - i * 9000000)]),
  });
  const thread = page.locator('.question-thread');
  await expect(thread.getByRole('status')).toContainText('확인 완료');
  return thread;
}

/** Where it stands, once it grows no more: its words are read late and its card glides open. */
const stands = (thread: Locator) =>
  thread.evaluate(async (node) => {
    for (let still = 0, height = 0; still < 40; still += 1) {
      await new Promise(requestAnimationFrame);
      if (node.scrollHeight !== height) still = 0;
      height = node.scrollHeight;
    }
    const last = node.querySelector('[role="status"]')!;
    return {
      top: node.scrollTop,
      below: node.scrollHeight - node.clientHeight - node.scrollTop,
      edge: node.getBoundingClientRect().bottom - last.getBoundingClientRect().bottom,
    };
  });

/** The reader goes up or down in it by their wheel. */
async function wheel(page: Page, thread: Locator, by: number) {
  const box = (await thread.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.wheel(0, by);
}

for (const reducedMotion of ['no-preference', 'reduce'] as const)
  test(`a conversation opens at its end, and what comes later moves no one reading above it (motion: ${reducedMotion})`, async ({
    page,
  }) => {
    await page.emulateMedia({ reducedMotion });
    const thread = await opened(page);
    const comes = (height: number) =>
      thread.evaluate((node, height) => {
        const block = document.createElement('div');
        block.style.height = `${height}px`;
        node.querySelector('.agent-exchange')!.append(block);
      }, height);

    const first = await stands(thread);
    expect(first.top).toBeGreaterThan(0);
    expect(first.below).toBeLessThanOrEqual(1);
    // The thread fades over its last 40 px: its last row stands clear of that.
    expect(first.edge).toBeGreaterThanOrEqual(40);

    await wheel(page, thread, -120);
    const back = page.getByRole('button', { name: '맨 아래로' });
    await expect(back).toBeVisible();
    const up = await stands(thread);
    await comes(300);
    expect((await stands(thread)).top).toBe(up.top);

    await back.click();
    await expect(back).toHaveCount(0);
    expect((await stands(thread)).below).toBeLessThanOrEqual(1);
    await comes(200);
    expect((await stands(thread)).below).toBeLessThanOrEqual(1);
  });

for (const reducedMotion of ['no-preference', 'reduce'] as const)
  test(`the End key reaches the end that the button leads to (motion: ${reducedMotion})`, async ({
    page,
  }) => {
    await page.emulateMedia({ reducedMotion });
    const thread = await opened(page);
    const { top } = await stands(thread);
    await wheel(page, thread, -120);
    const back = page.getByRole('button', { name: '맨 아래로' });
    await expect(back).toBeVisible();
    // The button takes no room: what is scrolled is as long as it was without it.
    const up = await stands(thread);
    expect(Math.abs(up.top + up.below - top)).toBeLessThanOrEqual(1);
    await thread.evaluate((node) => {
      node.tabIndex = -1;
      node.focus({ preventScroll: true });
    });
    await page.keyboard.press('End');
    await expect(back).toHaveCount(0);
    expect((await stands(thread)).below).toBeLessThanOrEqual(1);
  });

for (const width of [1440, 390])
  test(`a longer message under a conversation leaves its last line in sight, and moves no one reading above it, at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 844 });
    const thread = await opened(page);
    await stands(thread);
    const box = page.locator('#question');
    const lines =
      '매장마다 연 날이 다르니\n하루 평균으로 다시 보여 줘.\n8월에 연 매장은 빼고\n높은 순서로.';
    const room = () => thread.evaluate((node) => node.clientHeight);
    // The reader has been at it since it came: nothing new is on its way.
    await wheel(page, thread, 40);
    const before = await room();
    await box.fill(lines);
    await expect.poll(room).toBeLessThan(before - 40);
    const written = await stands(thread);
    expect(written.below).toBeLessThanOrEqual(1);
    expect(written.edge).toBeGreaterThanOrEqual(40);
    await box.fill('');
    await expect.poll(room).toBe(before);
    expect((await stands(thread)).below).toBeLessThanOrEqual(1);

    await wheel(page, thread, -120);
    await expect(page.getByRole('button', { name: '맨 아래로' })).toBeVisible();
    const up = await stands(thread);
    await box.fill(lines);
    await expect.poll(room).toBeLessThan(before - 40);
    expect((await stands(thread)).top).toBe(up.top);
  });
