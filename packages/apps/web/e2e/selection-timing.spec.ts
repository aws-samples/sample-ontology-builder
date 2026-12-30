import { agentWorking } from './conversation-navigation';
import { expect, test } from '@playwright/test';
import { writeFileSync } from 'node:fs';
import type { Question, Answer } from '../src/lib/questions';
import type { AgentTurn } from '../src/lib/agentChat';
import { routeRuntime } from './runtime';
import { showcase } from './showcase';

const permutations = [
  [0, 1, 2, 3],
  [3, 2, 1, 0],
  [1, 3, 0, 2],
  [2, 0, 3, 1],
  [0, 3, 2, 1],
  [2, 1, 0, 3],
];
type Frame = {
  allowedRows: string[];
  rows: string[];
  missingResults: string[];
  previous: number;
  receipts: number;
  scopeKept: boolean;
  inputs: number;
  busy: boolean;
  choose: number;
  missingReceipts: string[];
};
type Channel = {
  send: (id: string, event: unknown) => void;
  streams: Record<string, number>;
  trace: { active: boolean; allowedRows: string[]; seen: boolean; frames: Frame[] };
};

for (const order of permutations)
  test(`selection stages remain stable with completion order ${order.join('-')}`, async ({
    page,
  }, info) => {
    const project = `timing-${order.join('')}`;
    const at = (offset: number) => new Date(Date.now() + offset).toISOString();
    const blank: Answer = {
      question: '',
      status: 'chat',
      engine: 'queryspec',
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
    const q = (id: string, fields: Partial<Question> = {}): Question => ({
      id,
      conversation_id: 'c1',
      question: id,
      asked_at: at(-20000),
      finished_at: at(-10000),
      status: 'chat',
      answer: { ...blank },
      error: '',
      term_answer: null,
      knowledge_added: null,
      response_language: 'ko',
      parts: [],
      ...fields,
    });
    const row = (text: string): Answer => ({
      ...blank,
      status: 'answered',
      sql: 'SELECT id, state FROM records',
      columns: ['기록', '상태'],
      column_types: ['varchar', 'varchar'],
      rows: [[text, 'FOUND']],
    });
    const planned = ['원장 조회', 'A 서비스 조회', 'B 서비스 조회'];
    const previous = q('previous', {
      question: '이전 독립 질문',
      status: 'answered',
      answer: row('PREVIOUS-KEPT'),
      asked_at: at(-60000),
    });
    const scope = (
      id: string,
      label: string,
      parts: string[],
      extra: Partial<Question> = {},
    ): Question =>
      q(id, {
        question: label,
        status: 'needs_clarification',
        answer: {
          ...blank,
          status: 'needs_clarification',
          clarification: {
            kind: 'choice',
            term: label,
            question: '조회할 항목을 선택하세요.',
            options: [],
          },
          scope_selection: {
            id: id.repeat(8),
            max_selected: parts.length,
            parts: parts.map((question, index) => ({ index, question })),
          },
        },
        ...extra,
      });
    const root = scope('root', '시리얼 해시의 원장과 서비스 기록을 확인해 주세요.', planned);
    const companies = planned.map((label, index) =>
      q(`company-${index}`, {
        question: label,
        parent_id: root.id,
        agent_turn_id: 'step-1',
        status: 'needs_clarification',
        answer: {
          ...blank,
          status: 'needs_clarification',
          clarification: {
            kind: 'choice',
            term: `회사 ${index}`,
            question: `${label}에서 조회할 회사 범위`,
            options: [
              {
                label: '우리 회사(company-0001)',
                description: '현재 회사의 기록',
                meaning: '',
                refers: [],
              },
              {
                label: '전체 고객사',
                description: '권한이 있는 전체 회사',
                meaning: '',
                refers: [],
              },
            ],
          },
        },
      }),
    );
    const ledger = q('ledger', {
      question: '원장 조회',
      status: 'answered',
      parent_id: companies[0].id,
      agent_turn_id: 'step-2',
      answer: row('CURRENT-LEDGER'),
    });
    const regions = [
      scope('region-alpha', 'A 서비스 리전 선택', ['A 서비스 EU 기록', 'A 서비스 US 기록'], {
        parent_id: companies[1].id,
        agent_turn_id: 'step-2',
      }),
      scope('region-bravo', 'B 서비스 리전 선택', ['B 서비스 EU 기록', 'B 서비스 US 기록'], {
        parent_id: companies[2].id,
        agent_turn_id: 'step-2',
      }),
    ];
    const leaves = [
      'A 서비스 EU 기록',
      'A 서비스 US 기록',
      'B 서비스 EU 기록',
      'B 서비스 US 기록',
    ].map((label, index) =>
      q(`leaf-${index}`, {
        question: label,
        parent_id: regions[index < 2 ? 0 : 1].id,
        agent_turn_id: 'step-3',
        asked_at: at(0),
        finished_at: null,
        status: 'running',
        answer: null,
        stage: 'queryspec',
        step: 'query',
      }),
    );
    const expected = [
      'CURRENT-LEDGER',
      'CURRENT-ALPHA-EU',
      'CURRENT-ALPHA-US',
      'CURRENT-BRAVO-EU',
      'CURRENT-BRAVO-US',
    ];
    const makeTurn = (id: string, fields: Partial<AgentTurn> = {}): AgentTurn => ({
      id,
      conversation_id: 'c1',
      status: 'running',
      cancel_requested: false,
      created_at: at(0),
      finished_at: null,
      model_id: 'synthetic',
      calls: [],
      question_ids: [],
      model_calls: 1,
      input_tokens: 0,
      output_tokens: 0,
      model_usd: 0,
      revision: 1,
      withheld: '',
      ...fields,
    });
    const questions = new Map<string, Question>([
      [previous.id, previous],
      [root.id, root],
    ]);
    const turns = new Map<string, AgentTurn>([
      [
        root.id,
        makeTurn(root.id, {
          status: 'completed',
          created_at: root.asked_at,
          finished_at: root.finished_at,
        }),
      ],
    ]);
    const receipts: Question[] = [];
    const postBodies: Record<string, unknown>[] = [];
    const errors: string[] = [];
    const unexpected: string[] = [];
    const leafReads: Record<string, number> = {};
    const runningReads: Record<string, number> = {};
    const events: string[] = [];
    let stage = 0;
    let staleLists: Question[][] = [];
    let listReads = 0;
    let busy = false;
    const snapshots: Question[][] = [];
    const snapshot = () => structuredClone([...questions.values()].reverse());
    page.on('pageerror', (e) => errors.push(e.message));
    await page.route('**/config.json', (route) =>
      route.fulfill({
        json: { auth: 'dev', realtime: false, agentChat: true, answererRuntimeArn: 'test-runtime' },
      }),
    );
    await page.route('**/api/**', (route) => {
      const path = new URL(route.request().url()).pathname;
      if (path === `/api/projects/${project}`)
        return route.fulfill({
          json: {
            id: project,
            name: '순서와 지연 검증',
            role: 'viewer',
            description: '',
            knowledge_languages: ['ko'],
          },
        });
      for (const [suffix, key] of [
        ['/documents', 'documents'],
        ['/document-collections', 'collections'],
        ['/web-sources', 'sources'],
        ['/analyses', 'analyses'],
      ])
        if (path.endsWith(suffix)) return route.fulfill({ json: { [key]: [] } });
      if (path.endsWith('/knowledge/review/settings'))
        return route.fulfill({ json: { enabled: false } });
      if (path.endsWith('/chat/availability')) return route.fulfill({ json: { busy } });
      if (!['GET', 'HEAD', 'OPTIONS'].includes(route.request().method()))
        unexpected.push(`${route.request().method()} ${path}`);
      return route.fulfill({ status: 404, json: { detail: 'Unused synthetic endpoint' } });
    });
    await showcase(page, project);
    await page.route(`**/api/projects/${project}/chat/question-options`, (route) =>
      route.fulfill({
        json: {
          agent_chat: true,
          models: [{ id: 'synthetic', label: 'Test model' }],
          default_model: 'synthetic',
          stop: true,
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
              created_at: root.asked_at,
              updated_at: root.asked_at,
            },
          ],
        },
      }),
    );
    await page.route(
      `**/api/projects/${project}/chat/conversations/c1/questions`,
      async (route) => {
        listReads++;
        const stale = staleLists.length > 0;
        const read = staleLists.shift() ?? snapshot();
        if (stale) await new Promise((resolve) => setTimeout(resolve, 90 + order[0] * 35));
        else if (listReads % 3 === 0) await new Promise((resolve) => setTimeout(resolve, 30));
        events.push(`GET list ${listReads} ${read.length}`);
        await route.fulfill({ json: { questions: read } });
      },
    );
    await page.route(`**/api/projects/${project}/chat/conversations/c1/turns`, (route) =>
      route.fulfill({ json: { turns: [...turns.values()] } }),
    );
    await page.route(`**/api/projects/${project}/chat/questions/*`, (route) => {
      const id = new URL(route.request().url()).pathname.split('/').at(-1)!;
      const item = questions.get(id);
      if (item?.status === 'answered') leafReads[id] = (leafReads[id] ?? 0) + 1;
      if (item?.status === 'running') runningReads[id] = (runningReads[id] ?? 0) + 1;
      return route.fulfill({ json: item });
    });
    await page.route(`**/api/projects/${project}/chat/turns`, (route) => {
      postBodies.push(route.request().postDataJSON());
      snapshots.push(snapshot());
      staleLists.push(snapshot());
      stage++;
      busy = true;
      const source = stage === 1 ? root : stage === 2 ? companies[0] : regions[0];
      const input = route.request().postDataJSON().reply;
      const receipt = q(`step-${stage}`, {
        question: root.question,
        status: 'running',
        finished_at: null,
        asked_at: at(stage * 100),
        term_answer: {
          question_id: source.id,
          option: input.option ?? null,
          text: input.text ?? null,
          ...(input.scope_selection_id
            ? { scope_selection_id: input.scope_selection_id, selected_parts: input.selected_parts }
            : {}),
        },
        answer: null,
      });
      receipts.push(receipt);
      questions.set(receipt.id, receipt);
      const turn = makeTurn(receipt.id);
      turns.set(turn.id, turn);
      events.push(`POST ${stage}`);
      return route.fulfill({ status: 202, json: { question: receipt, turn } });
    });
    await routeRuntime(page, (route) => {
      unexpected.push('Network runtime');
      return route.abort();
    });
    await page.addInitScript(() => {
      const channel = window as unknown as Channel;
      const controllers: Record<string, ReadableStreamDefaultController<Uint8Array>> = {};
      channel.streams = {};
      channel.send = (id, event) => {
        controllers[id].enqueue(new TextEncoder().encode(`data: ${JSON.stringify(event)}\n\n`));
        if ((event as { type: string }).type === 'done') controllers[id].close();
      };
      const original = window.fetch.bind(window);
      window.fetch = (input, init) => {
        const url = input instanceof Request ? input.url : String(input);
        if (!url.includes('/answerer/')) return original(input, init);
        const body = JSON.parse(String(init?.body));
        // Waking the runtime opens no stream: routeRuntime answers it.
        if (body.action === 'wake') return original(input, init);
        const id = body.turn_id;
        channel.streams[id] = (channel.streams[id] ?? 0) + 1;
        return Promise.resolve(
          new Response(
            new ReadableStream({
              start(controller) {
                controllers[id] = controller;
              },
            }),
            { headers: { 'content-type': 'text/event-stream' } },
          ),
        );
      };
    });
    const emit = (id: string, event: unknown) =>
      page.evaluate(({ id, event }) => (window as unknown as Channel).send(id, event), {
        id,
        event,
      });
    const twoFrames = () =>
      page.evaluate(
        () =>
          new Promise<void>((resolve) =>
            requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
          ),
      );
    const expectTargetOverview = async () => {
      const overview = page.locator('.request-selection-targets');
      await expect(overview.locator('.request-selection-target')).toHaveCount(planned.length);
      for (const [index, label] of planned.entries()) {
        await expect(overview.locator(`[data-target-number="${index + 1}"]`)).toContainText(label);
        expect((await overview.innerText()).split(label)).toHaveLength(2);
      }
      await expect(page.locator('.request-selection-history')).toHaveJSProperty('open', false);
    };
    const visibleResults = async (rows: string[]) => {
      await expect(page.getByRole('cell', { name: /^CURRENT-/ })).toHaveText(rows);
      await expect(page.getByRole('cell', { name: /^PREVIOUS-KEPT(?: 결과 선택)?$/ })).toHaveCount(
        1,
      );
      await expect(page.locator('.request-selection-summary')).toHaveCount(1);
    };
    const held = () => visibleResults([]);
    const accepted = async (n: number) => {
      await expect.poll(() => postBodies.length).toBe(n);
      await expect
        .poll(() =>
          page.evaluate((id) => (window as unknown as Channel).streams[id] ?? 0, `step-${n}`),
        )
        .toBe(1);
      await twoFrames();
      await held();
      await expect(page.locator('.conversation-progress-choose')).toHaveCount(0);
      await expect(page.locator('.conversation-choices:visible')).toHaveCount(0);
    };
    const publish = async (n: number, items: Question[]) => {
      const receipt = {
        ...receipts[n - 1],
        status: 'chat' as const,
        finished_at: at(0),
        answer: { ...blank, message: `선택 단계 ${n} 확인 완료` },
      };
      receipts[n - 1] = receipt;
      questions.set(receipt.id, receipt);
      for (const item of items) questions.set(item.id, item);
      busy = false;
      const turn = {
        ...turns.get(receipt.id)!,
        status: 'completed' as const,
        finished_at: at(0),
        question_ids: items.map((item) => item.id),
        revision: (turns.get(receipt.id)?.revision ?? 0) + 1,
      };
      turns.set(turn.id, turn);
      staleLists = [];
      await emit(turn.id, { type: 'agent_turn', turn });
      await emit(turn.id, { type: 'agent_turn', turn });
      await emit(turn.id, {
        type: 'answer',
        question_id: receipt.id,
        question: receipt,
        answer: receipt.answer,
      });
      await emit(turn.id, { type: 'done', question_id: receipt.id });
      await twoFrames();
    };
    await page.goto(`/projects/${project}?conversation=c1`);
    const host = page.locator('.conversation-choices:visible');
    await expect(host).toHaveCount(1);
    await host.getByRole('tab', { name: '검토', exact: true }).click();
    await expect(page.locator('.request-selection-summary')).toHaveCount(0);
    await page.evaluate((planned) => {
      const ch = window as unknown as Channel;
      const t = (ch.trace = {
        active: true,
        allowedRows: [] as string[],
        seen: false,
        frames: [] as Frame[],
      });
      const seenIds = new Set<string>();
      const seenRows = new Set<string>();
      const visible = (el: Element) =>
        el.getClientRects().length > 0 && getComputedStyle(el).display !== 'none';
      const draw = () => {
        const receipts = [...document.querySelectorAll('.request-selection-summary')];
        const text = receipts.map((el) => el.textContent ?? '').join(' ');
        if (receipts.length) t.seen = true;
        const ids = [...document.querySelectorAll<HTMLElement>('.request-selection-entry')].map(
          (el) => el.dataset.selectionId!,
        );
        const missingReceipts = [...seenIds].filter((id) => !ids.includes(id));
        ids.forEach((id) => seenIds.add(id));
        const rows = [...document.querySelectorAll('td')]
          .map((el) => el.textContent?.trim() ?? '')
          .filter((x) => x.startsWith('CURRENT-'));
        const missingResults = [...seenRows].filter((row) => !rows.includes(row));
        rows.forEach((row) => seenRows.add(row));
        t.frames.push({
          allowedRows: [...t.allowedRows],
          rows,
          missingResults,
          previous: [...document.querySelectorAll('td')].filter(
            (el) => el.textContent?.trim() === 'PREVIOUS-KEPT',
          ).length,
          receipts: receipts.length,
          scopeKept: !t.seen || planned.every((x) => text.includes(x)),
          inputs: [...document.querySelectorAll('.conversation-choices .scope-selection')].filter(
            visible,
          ).length,
          busy: [...document.querySelectorAll('.agent-workspace[data-active]')].some(visible),
          choose: [...document.querySelectorAll('.conversation-progress-choose')].filter(visible)
            .length,
          missingReceipts,
        });
        if (t.active) requestAnimationFrame(draw);
      };
      draw();
    }, planned);
    try {
      await host.getByRole('button', { name: '선택한 대상 조회', exact: true }).click();
      await accepted(1);
      root.status = 'clarified';
      root.parts = companies.map((item) => item.id);
      await publish(1, companies);
      await expect(host).toHaveCount(1);
      const companyCard = host.locator('.clarification-group');
      await expect(companyCard.getByRole('tab')).toHaveCount(4);
      const priorSelection = await page.locator('.request-selection-summary').innerHTML();
      for (let i = 0; i < 3; i++) {
        await companyCard.getByRole('tab').nth(i).click();
        await companyCard.getByRole('radio').first().check();
      }
      await companyCard.getByRole('tab', { name: '검토', exact: true }).click();
      await expect(page.locator('.request-selection-entry')).toHaveCount(1);
      expect(await page.locator('.request-selection-summary').innerHTML()).toBe(priorSelection);
      await companyCard.getByRole('button', { name: '답변 제출하고 계속', exact: true }).click();
      await accepted(2);
      await expectTargetOverview();
      companies.forEach((item, index) => {
        item.status = 'clarified';
        item.parts = [index === 0 ? ledger.id : regions[index - 1].id];
        questions.set(item.id, item);
      });
      await publish(2, [ledger, ...regions]);
      await held();
      await expect(host).toHaveCount(1);
      const regionCard = host.locator('.clarification-group');
      await expect(regionCard.getByRole('tab')).toHaveCount(3);
      const companySelections = await page.locator('.request-selection-summary').innerHTML();
      await regionCard.getByRole('tab', { name: '검토', exact: true }).click();
      await expect(page.locator('.request-selection-entry')).toHaveCount(4);
      expect(await page.locator('.request-selection-summary').innerHTML()).toBe(companySelections);
      await regionCard.getByRole('button', { name: '선택한 대상 조회', exact: true }).click();
      await accepted(3);
      regions.forEach((item, index) => {
        item.status = 'clarified';
        item.parts = leaves.slice(index * 2, index * 2 + 2).map((leaf) => leaf.id);
        questions.set(item.id, item);
      });
      leaves.forEach((item) => questions.set(item.id, item));
      staleLists = [];
      let revision = 2;
      let active = {
        ...turns.get('step-3')!,
        question_ids: leaves.map((leaf) => leaf.id),
        revision,
      };
      turns.set(active.id, active);
      await emit(active.id, { type: 'agent_turn', turn: active });
      await expect(agentWorking(page)).toHaveCount(1);
      await held();
      // Start from children the browser has read as running, then let their ordinary
      // polling read answered receipts before granting any result_ready permission.
      await expect.poll(() => leaves.every((leaf) => runningReads[leaf.id] > 0)).toBe(true);
      // They stand in the order of the question's parts from the first, whichever came first.
      const certified: string[] = [];
      const inOrder = () => expected.filter((row) => certified.includes(row));
      for (const index of order) {
        const before = snapshot();
        const done = {
          ...leaves[index],
          status: 'answered' as const,
          finished_at: at(0),
          stage: '' as const,
          step: '' as const,
          answer: row(expected[index + 1]),
        };
        leaves[index] = done;
        questions.set(done.id, done);
        staleLists.push(before);
        await expect.poll(() => leafReads[done.id] ?? 0).toBeGreaterThan(0);
        await twoFrames();
        // An answered receipt alone cannot reveal this child or its uncertified siblings.
        await visibleResults(inOrder());
        const ready = {
          type: 'result_ready',
          turn_id: active.id,
          part_id: done.id,
          call_id: `call-${index}`,
          index,
          of: 4,
          ready_at: at(0),
          elapsed_ms: 30,
          question: done,
        };
        certified.push(expected[index + 1]);
        await page.evaluate(
          (rows) => ((window as unknown as Channel).trace.allowedRows = rows),
          certified,
        );
        await emit(active.id, ready);
        await emit(active.id, ready);
        active = { ...active, revision: ++revision };
        turns.set(active.id, active);
        await emit(active.id, { type: 'agent_turn', turn: active });
        await emit(active.id, { type: 'agent_turn', turn: { ...active, revision: revision - 1 } });
        await expect.poll(() => leafReads[done.id] ?? 0).toBeGreaterThan(0);
        await twoFrames();
        // Replayed ready events and old revisions cannot duplicate or withdraw a result.
        await visibleResults(inOrder());
        await expect(agentWorking(page)).toHaveCount(1);
      }
      await page.screenshot({ path: info.outputPath('certified-children-before-final.png') });
      await page.evaluate(
        (rows) => ((window as unknown as Channel).trace.allowedRows = rows),
        expected,
      );
      await publish(3, leaves);
      await expect(page.getByRole('cell', { name: /^CURRENT-/ })).toHaveCount(5);
      await expect(agentWorking(page)).toHaveCount(0);
      // Results seen live keep their place and order (no move into a separate
      // consolidated block): every result once, the live ones as the question has them, and
      // the held ledger with its own step.
      const finalOrder = (
        await page.getByRole('cell', { name: /^CURRENT-/ }).allTextContents()
      ).map((x) => x.trim());
      expect([...finalOrder].sort()).toEqual([...expected].sort());
      const live = page.locator(`[data-turn="step-3"]`).getByRole('cell', { name: /^CURRENT-/ });
      expect((await live.allTextContents()).map((x) => x.trim())).toEqual(inOrder());
      await expect(
        page.locator(`[data-turn="step-2"]`).getByRole('cell', { name: /^CURRENT-LEDGER/ }),
      ).toHaveCount(1);
      await expect(page.getByRole('cell', { name: /^PREVIOUS-KEPT(?: 결과 선택)?$/ })).toHaveCount(
        1,
      );
      await expect(page.locator('.request-selection-summary')).toHaveCount(1);
      await expect(page.locator('.request-selection-entry')).toHaveCount(6);
      await expectTargetOverview();
      const selectionHistory = page.locator('.request-selection-history');
      await selectionHistory.locator(':scope > summary').click();
      for (const source of [root, ...companies, ...regions]) {
        await expect(
          page.locator(`.request-selection-entry[data-selection-id="${source.id}"]`),
        ).toBeVisible();
      }
      await selectionHistory.locator(':scope > summary').click();
      await expect(page.locator('.conversation-choices:visible')).toHaveCount(0);
      await page.screenshot({ path: info.outputPath('all-results-final.png') });
      await twoFrames();
      const frames = await page.evaluate(() => {
        const t = (window as unknown as Channel).trace;
        t.active = false;
        return t.frames;
      });
      expect(frames.filter((f) => f.rows.some((row) => !f.allowedRows.includes(row)))).toEqual([]);
      expect(
        frames.filter((f) => new Set(f.rows).size !== f.rows.length || f.missingResults.length),
      ).toEqual([]);
      expect(
        frames.filter((f) => f.receipts > 1 || !f.scopeKept || f.missingReceipts.length),
      ).toEqual([]);
      expect(
        frames.filter((f) => f.inputs > 1 || (f.busy && f.choose > 0) || f.previous !== 1),
      ).toEqual([]);
      expect(postBodies).toHaveLength(3);
      expect(unexpected).toEqual([]);
      expect(errors).toEqual([]);
    } finally {
      const frames = await page.evaluate(() => {
        const t = (window as unknown as Channel).trace;
        t.active = false;
        return t.frames;
      });
      writeFileSync(
        info.outputPath('timing.json'),
        JSON.stringify(
          {
            order,
            frames,
            postBodies,
            leafReads,
            runningReads,
            listReads,
            events,
            errors,
            unexpected,
          },
          null,
          2,
        ),
      );
    }
  });
