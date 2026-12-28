import { expect, test } from '@playwright/test';
import { oneAnswer } from './one-answer';

// Where a conversation stands: at its end when it is opened, and where its reader is when
// they are up in it. The answer is this test's own.

const NAME = 'e2e conversation end';
const made: string[] = [];
test.afterEach(async ({ request }) => {
  for (const id of made.splice(0))
    await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
});

for (const reducedMotion of ['no-preference', 'reduce'] as const)
  test(`a conversation opens at its end, and what comes later moves no one reading above it (motion: ${reducedMotion})`, async ({
    page,
  }) => {
    await page.emulateMedia({ reducedMotion });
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
      rows: Array.from({ length: 10 }, (_, i) => [
        `매장 ${i + 1}`,
        String(184203100 - i * 9000000),
      ]),
    });

    const thread = page.locator('.question-thread');
    await expect(thread.getByRole('status')).toContainText('확인 완료');
    // Its words are read late and its card glides open: once the thread grows no more.
    const at = () =>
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
    const comes = (height: number) =>
      thread.evaluate((node, height) => {
        const block = document.createElement('div');
        block.style.height = `${height}px`;
        node.querySelector('.agent-exchange')!.append(block);
      }, height);

    const opened = await at();
    expect(opened.top).toBeGreaterThan(0);
    expect(opened.below).toBeLessThanOrEqual(1);
    // The thread fades over its last 40 px: its last row stands clear of that.
    expect(opened.edge).toBeGreaterThanOrEqual(40);

    const box = (await thread.boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.wheel(0, -120);
    const back = page.getByRole('button', { name: '맨 아래로' });
    await expect(back).toBeVisible();
    const up = await at();
    await comes(300);
    expect((await at()).top).toBe(up.top);

    await back.click();
    await expect(back).toHaveCount(0);
    expect((await at()).below).toBeLessThanOrEqual(1);
    await comes(200);
    expect((await at()).below).toBeLessThanOrEqual(1);
  });
