import { expect, test, type Page } from '@playwright/test';
import { writeFileSync } from 'node:fs';
import { showcase } from './showcase';
import { expectChoiceThreadScroll } from './choice-scroll';

const sizes = [
  { name: 'desktop', width: 1024, height: 768 },
  { name: 'mobile', width: 320, height: 568 },
  { name: 'landscape', width: 844, height: 390 },
];
const date = '2026-11-01T09:00:00Z';
const detail =
  '시리얼 해시 B2taPjWC로 시작하는 기기의 공통 원장과 서비스 기록을 확인하고, 유럽 및 미국 리전에서 해당 고객사에 등록된 단말의 현재 상태와 세부 상태, 등록 요청 및 최종 업로드 승인 이력을 함께 비교해 주세요. 취소된 기록과 재등록된 기록을 서로 구분하며, 연결된 업로드 이력이 없는 기기 원장 항목도 포함하여 각 기록의 존재 여부를 정확히 설명해 주세요.';
const parts = Array.from({ length: 16 }, (_, index) => ({
  index,
  question: `${String(index + 1).padStart(2, '0')}번 서비스 조회: ${detail}`,
}));
const base = {
  conversation_id: 'c1',
  asked_at: date,
  finished_at: date,
  error: '',
  term_answer: null,
  knowledge_added: null,
  response_language: 'ko',
  remembered: [],
};
const blank = {
  question: '',
  status: 'chat',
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
};

async function install(page: Page, kind: 'scope' | 'group') {
  const project = `max16-${kind}`;
  const children = parts.map((part) => ({
    ...base,
    id: `item-${part.index + 1}`,
    agent_turn_id: 'parent',
    question: part.question,
    status: 'needs_clarification',
    answer: {
      ...blank,
      status: 'needs_clarification',
      clarification: {
        kind: 'choice',
        term: `회사 범위 ${part.index + 1}`,
        question: `${part.index + 1}번 서비스에서 조회할 회사와 연결 기록의 포함 범위를 선택하세요. 원장과 연결 이력을 함께 확인하는 조건이며 다른 질문의 선택을 자동으로 대신하지 않습니다.`,
        options: [
          {
            label: `${part.index + 1}번: 우리 회사(company-0001)의 모든 기기 원장 항목을 포함하며 업로드 이력이 없는 기기도 유지`,
            description:
              '현재 사용자의 회사에 속한 기록을 기준으로 조회합니다. 실제 승인 이력이나 서비스 등록 이력이 없는 경우에는 그 사실을 별도로 표시하고 기기 원장 자체의 기록과 혼동하지 않습니다.',
            meaning: '',
            refers: [],
          },
          {
            label: `${part.index + 1}번: 접근 가능한 전체 고객사의 기기 원장 항목과 연결된 업로드 이력을 함께 확인`,
            description:
              '조회 권한이 있는 고객사의 기록만 포함하고 서비스별 현재 상태와 과거 승인 이력을 서로 구분합니다.',
            meaning: '',
            refers: [],
          },
        ],
      },
    },
  }));
  const root = {
    ...base,
    id: 'parent',
    question: '원장 및 16개 서비스의 기기 기록을 비교해 주세요.',
    status: kind === 'scope' ? 'needs_clarification' : 'chat',
    parts: kind === 'scope' ? [] : children.map((q) => q.id),
    answer:
      kind === 'scope'
        ? {
            ...blank,
            status: 'needs_clarification',
            clarification: {
              kind: 'choice',
              term: '조회할 항목',
              question: '조회할 질문을 선택하세요.',
              options: [],
            },
            scope_selection: { id: 'f'.repeat(64), max_selected: 16, parts },
          }
        : { ...blank, message: '각 서비스에서 조회할 회사 범위를 확인합니다.' },
  };
  const questions = kind === 'scope' ? [root] : [root, ...children.toReversed()];
  const writes: string[] = [];
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.route('**/config.json', (route) =>
    route.fulfill({
      json: {
        auth: 'dev',
        realtime: false,
        agentChat: kind === 'group',
        answerStream: false,
      },
    }),
  );
  await page.route('**/api/**', (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === `/api/projects/${project}`)
      return route.fulfill({
        json: {
          id: project,
          name: '16개 항목 화면 검증',
          description: '',
          role: 'viewer',
          knowledge_languages: ['ko'],
        },
      });
    if (path.endsWith('/documents')) return route.fulfill({ json: { documents: [] } });
    if (path.endsWith('/document-collections')) return route.fulfill({ json: { collections: [] } });
    if (path.endsWith('/web-sources')) return route.fulfill({ json: { sources: [] } });
    if (path.endsWith('/analyses')) return route.fulfill({ json: { analyses: [] } });
    if (path.endsWith('/knowledge/review/settings'))
      return route.fulfill({ json: { enabled: false } });
    return route.fulfill({
      status: 404,
      json: { detail: 'Not used by this fixture' },
    });
  });
  await showcase(page, project);
  await page.route(`**/api/projects/${project}/chat/question-options`, (route) =>
    route.fulfill({
      json: {
        agent_chat: kind === 'group',
        models: [
          { id: 'synthetic', label: 'Claude Sonnet 5.5', kind: 'balanced' },
          { id: 'synthetic-fast', label: '빠른 테스트 모델', kind: 'fast' },
        ],
        default_model: 'synthetic',
        stop: false,
      },
    }),
  );
  await page.route(`**/api/projects/${project}/chat/conversations`, (route) =>
    route.fulfill({
      json: {
        conversations: [
          {
            id: 'c1',
            title: root.question,
            created_at: date,
            updated_at: date,
          },
        ],
      },
    }),
  );
  await page.route(`**/api/projects/${project}/chat/conversations/c1/questions`, (route) =>
    route.fulfill({ json: { questions } }),
  );
  await page.route(`**/api/projects/${project}/chat/availability`, (route) =>
    route.fulfill({ json: { busy: false } }),
  );
  await page.route(`**/api/projects/${project}/chat/conversations/c1/turns`, (route) =>
    route.fulfill({
      json: {
        turns:
          kind === 'group'
            ? [
                {
                  id: 'parent',
                  conversation_id: 'c1',
                  status: 'completed',
                  cancel_requested: false,
                  created_at: date,
                  finished_at: date,
                  model_id: 'synthetic',
                  calls: [],
                  question_ids: children.map((child) => child.id),
                  model_calls: 1,
                  input_tokens: 0,
                  output_tokens: 0,
                  model_usd: 0,
                  withheld: '',
                  revision: 1,
                },
              ]
            : [],
      },
    }),
  );
  await page.route('**/*', (route) => {
    const req = route.request();
    if (!['GET', 'HEAD', 'OPTIONS'].includes(req.method())) {
      writes.push(`${req.method()} ${new URL(req.url()).pathname}`);
      return route.fulfill({
        status: 418,
        json: { detail: 'Synthetic test forbids writes' },
      });
    }
    return route.fallback();
  });
  return { project, writes, errors, questions };
}

for (const kind of ['scope', 'group'] as const)
  for (const size of sizes) {
    test(`${kind} 16 items at ${size.name} ${size.width}x${size.height}`, async ({
      page,
    }, info) => {
      const fixture = await install(page, kind);
      await page.setViewportSize({ width: size.width, height: size.height });
      await page.goto(`/projects/${fixture.project}?conversation=c1`);
      const card = page.locator('.scope-selection').filter({ has: page.getByRole('tablist') });
      const tabs = card.getByRole('tab');
      const metrics: object[] = [];
      const measure = async (phase: string) =>
        metrics.push(
          await card.evaluate((node, phase) => {
            const rect = (el: Element | null) => {
              const r = el?.getBoundingClientRect();
              return r ? { x: r.x, y: r.y, w: r.width, h: r.height, bottom: r.bottom } : null;
            };
            const thread = node.closest('.question-thread')!;
            const panel = node.querySelector('.scope-selection-panel')!;
            const footer = node.querySelector('.scope-selection-footer')!;
            return {
              phase,
              pageScroll: {
                x: scrollX,
                y: scrollY,
                width: document.documentElement.scrollWidth,
                height: document.documentElement.scrollHeight,
              },
              overflow: [...document.querySelectorAll('body *')]
                .map((el) => ({ el, r: el.getBoundingClientRect() }))
                .filter(({ r }) => r.right > innerWidth + 1)
                .slice(0, 40)
                .map(({ el, r }) => ({
                  tag: el.tagName,
                  cls: el.className,
                  right: r.right,
                  width: r.width,
                  position: getComputedStyle(el).position,
                  overflow: getComputedStyle(el).overflow,
                })),
              viewport: { width: innerWidth, height: innerHeight },
              card: rect(node),
              thread: rect(thread),
              tabs: rect(node.querySelector('[role=tablist]')),
              panel: rect(panel),
              footer: rect(footer),
              outerScroll: thread.scrollTop,
              innerScroll: panel.scrollTop,
              innerHeight: panel.scrollHeight,
              active: node.querySelector('[aria-selected=true]')?.textContent,
              controls: [...footer.querySelectorAll('button')].map((button) => {
                const r = button.getBoundingClientRect();
                const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
                return {
                  text: button.textContent,
                  box: rect(button),
                  hit: hit === button || button.contains(hit),
                };
              }),
            };
          }, phase),
        );
      try {
        await expect(tabs).toHaveCount(17);
        await expect(tabs.first()).toHaveAttribute('aria-selected', 'true');
        await expect(card.getByRole('tabpanel').locator('h4')).toHaveText(parts[0].question);
        await expect(tabs.first()).toHaveAttribute('tabindex', '0');
        await tabs.first().focus();
        await expect(tabs.first()).toBeFocused();
        await page.keyboard.press('ArrowRight');
        await expect(tabs.nth(1)).toHaveAttribute('aria-selected', 'true');
        await expect(card.getByRole('tabpanel').locator('h4')).toHaveText(parts[1].question);
        await page.keyboard.press('Home');
        await expect(tabs.first()).toBeFocused();
        await expect(tabs.first()).toHaveAttribute('aria-selected', 'true');
        await expect(card.getByRole('tabpanel')).toHaveCSS('opacity', '1');
        await expect(page.locator('.question-composer')).toHaveCSS('opacity', '1');
        await measure('keyboard-first');
        await page.screenshot({
          path: info.outputPath('first-item.png'),
          fullPage: true,
        });
        if (kind === 'group') {
          for (let i = 0; i < 16; i++) {
            await tabs.nth(i).click();
            await expect(card.getByRole('tabpanel').locator('h4')).toHaveText(parts[i].question);
            await card.getByRole('tabpanel').getByRole('radio').first().check();
          }
        }
        await measure('before-review');
        await expectChoiceThreadScroll(page, card, size);
        await expect(
          card
            .getByRole('tabpanel')
            .locator(
              kind === 'group'
                ? '.clarification-group-review > li'
                : '.scope-selection-summary > li',
            ),
        ).toHaveCount(16);
        await measure('review-bottom');
        expect(await page.evaluate(() => ({ x: scrollX, y: scrollY }))).toEqual({ x: 0, y: 0 });
        expect(
          await page.evaluate(() => document.documentElement.scrollHeight),
        ).toBeLessThanOrEqual(size.height);
        const composer = page.getByRole('textbox', {
          name: '질문',
          exact: true,
        });
        await composer.fill('선택한 결과를 확인한 뒤 다음 조회 조건을 비교해 주세요. '.repeat(8));
        await expect(composer).toBeFocused();
        expect((await composer.boundingBox())!.width).toBeGreaterThan(100);
        await expectChoiceThreadScroll(page, card, size);
        await measure('with-composer-draft');
        await page.screenshot({
          path: info.outputPath('review-bottom.png'),
          fullPage: true,
        });
        expect(fixture.writes).toEqual([]);
        expect(fixture.errors).toEqual([]);
      } finally {
        if ((await card.count()) === 1) await measure('final');
        writeFileSync(
          info.outputPath('layout.json'),
          JSON.stringify({ metrics, writes: fixture.writes, errors: fixture.errors }, null, 2),
        );
        await page.screenshot({
          path: info.outputPath('final.png'),
          fullPage: true,
        });
      }
    });
  }

for (const kind of ['scope', 'group'] as const) {
  test(`${kind} footer-only navigation keeps the selected step visible at 320px`, async ({
    page,
  }, info) => {
    const fixture = await install(page, kind);
    await page.setViewportSize({ width: 320, height: 568 });
    await page.goto(`/projects/${fixture.project}?conversation=c1`);
    const card = page.locator('.scope-selection').filter({ has: page.getByRole('tablist') });
    const tabs = card.getByRole('tab');
    const footer = card.locator('.scope-selection-footer');
    const outside: object[] = [];
    const measurements: object[] = [];
    const record = async (phase: string, index: number) => {
      const geometry = await tabs.nth(index).evaluate((node) => {
        const strip = node.closest<HTMLElement>('[role=tablist]')!;
        const selected = node.getBoundingClientRect();
        const visible = strip.getBoundingClientRect();
        return {
          left: selected.left,
          right: selected.right,
          stripLeft: visible.left,
          stripRight: visible.right,
          scrollLeft: strip.scrollLeft,
          pageX: window.scrollX,
          pageY: window.scrollY,
          inside: selected.left >= visible.left - 1 && selected.right <= visible.right + 1,
        };
      });
      measurements.push({ phase, index, ...geometry });
      if (!geometry.inside) outside.push({ phase, index, ...geometry });
      expect(geometry.pageX).toBe(0);
      expect(geometry.pageY).toBe(0);
    };
    const nativeClick = async (name: string, becomesDisabled = false) => {
      const button = footer.getByRole('button', { name, exact: true });
      await expect(button).toBeInViewport({ ratio: 1 });
      const box = (await button.boundingBox())!;
      await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
      if (becomesDisabled) await expect(button).toBeDisabled();
      else await expect(footer.locator(':focus')).toHaveCount(1);
    };
    try {
      await expect(tabs).toHaveCount(17);
      await expect(tabs.first()).toHaveAttribute('aria-selected', 'true');
      for (let index = 0; index < 16; index++) {
        await expect(card.getByRole('tabpanel').locator('h4')).toHaveText(parts[index].question);
        if (kind === 'group') await card.getByRole('radio').first().check();
        await nativeClick(index === 15 ? '검토' : '다음');
        await expect(tabs.nth(index + 1)).toHaveAttribute('aria-selected', 'true');
        await record('forward', index + 1);
      }
      await page.screenshot({ path: info.outputPath('footer-forward-review.png'), fullPage: true });
      for (let index = 15; index >= 0; index--) {
        await nativeClick('이전', index === 0);
        await expect(tabs.nth(index)).toHaveAttribute('aria-selected', 'true');
        await record('backward', index);
      }
      await page.screenshot({ path: info.outputPath('footer-back-first.png'), fullPage: true });
      await tabs.first().focus();
      await page.keyboard.press('End');
      await expect(tabs.last()).toBeFocused();
      await record('keyboard-end', 16);
      await page.keyboard.press('Home');
      await expect(tabs.first()).toBeFocused();
      await record('keyboard-home', 0);
      expect(outside).toEqual([]);
      expect(fixture.writes).toEqual([]);
      expect(fixture.errors).toEqual([]);
    } finally {
      writeFileSync(
        info.outputPath('tab-navigation.json'),
        JSON.stringify(
          { measurements, outside, writes: fixture.writes, errors: fixture.errors },
          null,
          2,
        ),
      );
    }
  });
}

for (const size of [
  { name: 'mobile', width: 320, height: 568 },
  { name: 'landscape', width: 844, height: 390 },
  { name: 'short', width: 720, height: 500 },
]) {
  test(`stacked notices preserve custom choice and controls at ${size.name}`, async ({
    page,
  }, info) => {
    const fixture = await install(page, 'group');
    let status = 200,
      busy = false,
      reads = 0,
      posts = 0;
    const error =
      '선택한 답변을 반영하지 못했습니다. 조회 기준이 변경되어 다시 확인한 뒤 제출해 주세요.';
    await page.route(
      `**/api/projects/${fixture.project}/chat/conversations/c1/questions`,
      (route) => {
        reads++;
        return route.fulfill(
          status === 200
            ? { json: { questions: fixture.questions } }
            : { status, json: { detail: 'Temporary refresh timeout' } },
        );
      },
    );
    await page.route(`**/api/projects/${fixture.project}/chat/availability`, (route) =>
      route.fulfill({ json: { busy } }),
    );
    await page.route(`**/api/projects/${fixture.project}/chat/turns`, (route) => {
      posts++;
      return route.fulfill({ status: 422, json: { detail: error } });
    });
    await page.setViewportSize(size);
    await page.goto(`/projects/${fixture.project}?conversation=c1`);
    const card = page.locator('.conversation-choices .clarification-group');
    const tabs = card.getByRole('tab');
    await expect(tabs).toHaveCount(17);
    const custom =
      '첫 번째 서비스에서는 우리 회사의 원장 기록을 모두 유지하고 연결된 이력은 상태별로 구분해 주세요. '.repeat(
        12,
      );
    await card.getByRole('radio', { name: '직접 입력', exact: true }).check();
    const input = card.getByRole('textbox');
    await input.fill(custom);
    await expect(page.locator('.request-selection-summary')).toHaveCount(0);
    for (let i = 1; i < 16; i++) {
      await tabs.nth(i).click();
      await card.getByRole('radio').first().check();
    }
    await tabs.last().click();
    await card.getByRole('button', { name: '답변 제출하고 계속', exact: true }).click();
    await expect.poll(() => posts).toBe(1);
    await expect(page.locator('.composer-error')).toContainText(error);
    await tabs.first().click();
    await expect(input).toHaveValue(custom);
    let now = Date.now();
    const background = async () => {
      const before = reads;
      now += 20000;
      await page.clock.setFixedTime(now);
      await page.evaluate(() => window.dispatchEvent(new Event('visibilitychange')));
      await expect.poll(() => reads).toBeGreaterThan(before);
    };
    status = 504;
    await background();
    await expect(page.locator('.conversation-refresh')).toBeVisible();
    const issues: object[] = [],
      measurements: object[] = [];
    const inspect = async (phase: string) => {
      const result = await card.evaluate((node, phase) => {
        const panel = node.querySelector<HTMLElement>('.scope-selection-panel')!;
        const thread = node.closest<HTMLElement>('.question-thread')!;
        const footer = node.querySelector<HTMLElement>('.scope-selection-footer')!;
        const p = panel.getBoundingClientRect(),
          t = thread.getBoundingClientRect(),
          f = footer.getBoundingClientRect();
        const fields = {
          phase,
          escaped: [...document.querySelectorAll('body *')]
            .map((el) => ({ el, r: el.getBoundingClientRect(), style: getComputedStyle(el) }))
            .filter((x) => x.r.bottom > innerHeight + 1 && x.style.position === 'absolute')
            .map((x) => ({
              tag: x.el.tagName,
              cls: x.el.className,
              top: x.r.top,
              bottom: x.r.bottom,
              height: x.r.height,
              text: x.el.textContent?.slice(0, 70),
            })),
          thread: { top: t.top, bottom: t.bottom, height: t.height },
          panel: { top: p.top, bottom: p.bottom, height: p.height, scroll: panel.scrollTop },
          footer: { top: f.top, bottom: f.bottom },
          bodyVisible: Math.max(0, Math.min(p.bottom, t.bottom) - Math.max(p.top, t.top)),
          pageWidth: document.documentElement.scrollWidth,
          pageHeight: document.documentElement.scrollHeight,
          pageY: scrollY,
          controls: [...footer.querySelectorAll('button')].map((button) => {
            const b = button.getBoundingClientRect();
            const hit = document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2);
            return {
              text: button.textContent,
              top: b.top,
              bottom: b.bottom,
              hit: hit === button || button.contains(hit),
              inside: b.top >= t.top - 1 && b.bottom <= t.bottom + 1,
            };
          }),
        };
        return fields;
      }, phase);
      measurements.push(result);
      if (
        result.bodyVisible < 24 ||
        result.controls.some((x) => !x.hit || !x.inside) ||
        result.pageWidth > size.width ||
        result.pageHeight > size.height ||
        result.pageY !== 0
      )
        issues.push(result);
      await page.screenshot({ path: info.outputPath(`${phase}.png`), fullPage: true });
    };
    try {
      await inspect('stacked-errors');
      await input.focus();
      await expect(input).toBeFocused();
      await expect(input).toHaveValue(custom);
      await inspect('custom-focus');
      status = 200;
      await page.getByRole('button', { name: '다시 불러오기', exact: true }).click();
      await expect(page.locator('.conversation-refresh')).toHaveCount(0);
      busy = true;
      await background();
      await expect(page.locator('.composer-notice')).toBeVisible();
      await expect(page.locator('.conversation-choices:visible')).toHaveCount(0);
      // The user already submitted this answer; retain that attempt alongside the error.
      await expect(page.locator('.request-selection-summary')).toContainText(custom.trim());
      await page.screenshot({ path: info.outputPath('busy-notice.png'), fullPage: true });
      busy = false;
      await background();
      await expect(page.locator('.composer-notice')).toHaveCount(0);
      await expect(card).toBeVisible();
      await expect(input).toHaveValue(custom);
      await inspect('restored');
      expect(issues).toEqual([]);
      expect(fixture.errors).toEqual([]);
      expect(fixture.writes).toEqual([]);
    } finally {
      writeFileSync(
        info.outputPath('notice-layout.json'),
        JSON.stringify(
          { size, measurements, issues, posts, reads, errors: fixture.errors },
          null,
          2,
        ),
      );
    }
  });
}
