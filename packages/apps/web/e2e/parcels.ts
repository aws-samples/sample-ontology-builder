import type { Page } from '@playwright/test';
import { conversation } from './agent-turn';
import { showcaseSnapshot } from './showcase';

// One compound question about a made-up parcel company: who was late again and again, and in
// which order they are made up to. Its four results are of the four kinds a report draws: a
// row of three counts, a short breakdown, a wide list of which the question names some
// columns, and two scores with their ranks. Every name and number in it is invented.

const TOP: (string | null)[][] = [
  ['C-2043', null, 'D-5107', 'S-8803', '아주 급함', 'W-311', '1.83647799', '91.472', '365.888'],
  ['C-1178', null, 'D-5230', 'S-8810', '아주 급함', 'W-287', '2.0', '84.056', '336.224'],
  ['C-3390', null, 'D-5312', 'S-8822', '아주 급함', 'W-140', '4.0', '79.442', '317.768'],
  ['C-2961', null, 'D-5388', 'S-8829', '아주 급함', 'W-402', '1.713615', '75.196', '300.784'],
  ['C-4417', '정기 손님', 'D-5401', 'S-8834', '아주 급함', 'W-055', '2.0', '72.754', '291.016'],
];
const RANKED: string[][] = [
  ['D-5107', 'S-8803', '365.888', '1', '91.472', '1', '1'],
  ['D-5230', 'S-8810', '336.224', '2', '84.056', '7', '1'],
  ['D-5312', 'S-8822', '317.768', '3', '79.442', '8', '1'],
  ['D-5388', 'S-8829', '300.784', '4', '75.196', '14', '1'],
  ['D-5401', 'S-8834', '291.016', '5', '72.754', '17', '1'],
  ['D-6117', 'S-9004', '259.02', '11', '86.34', '5', '1'],
  ['D-6120', 'S-9011', '182.748', '29', '91.374', '2', '1'],
  ['D-6133', 'S-9018', '88.302', '63', '88.302', '3', '1'],
  ['D-6158', 'S-9026', '86.984', '66', '86.984', '4', '1'],
];
const LISTED = ['손님 번호', '배송 번호', '조사 번호', '급한 정도', '지연 반복 점수(DRS)'];

export const ASKED = [
  '늦은 배송을 거듭 겪은 손님을 대상으로 보상 순서를 정하려고 합니다. 등록된 업무 정의에 해당하는 대상을 찾아 전체 기간으로 분석해 주세요.',
  '대상 손님 수, 늦은 배송 수, 조사 기록 수는 각각 몇 건인가요?',
  '조사 기록을 급한 정도별로 나눠 건수를 보여 주세요.',
  `보상 점수(RPS) 상위 5개 조사 기록을 보여 주세요. 결과표에는 ${LISTED.join(', ')}, 불편 지수(DIX), 보상 점수(RPS)를 포함해 주세요.`,
  'RPS 대신 DIX만으로 순위를 매기면 상위 5개 중 몇 개가 남나요? 한 번이라도 상위 5개에 든 배송의 전체 순위를 비교하고 이유를 설명해 주세요.',
].join('\n\n');

/** The short titles its results are headed by, in the question's order. */
export const TITLES = [
  '주요 수치',
  '급한 정도별 조사 기록 수',
  '보상 점수 (RPS) 상위 5건',
  'RPS·DIX 순위 비교',
];
/** A value of each that nothing else on the page says: where it stands is where it is read. */
export const VALUES = { counts: '412', urgency: '134', top: 'C-2043', ranks: 'D-6117' };

const SHARED = '전체 기간을 대상으로, 지연 이력이 있고 지연 반복 점수가 1.5를 넘는 손님의 ';
// Long enough that its last line is far under what the panel shows at once.
const LONG_SQL = [
  'WITH ranked AS (',
  '  SELECT d.id AS delivery_id, s.id AS survey_id, s.rps, s.dix,',
  ...Array.from({ length: 60 }, (_, i) => `    s.note_${i} AS note_${i},`),
  '    rank() OVER (ORDER BY s.rps DESC) AS a,',
  '    rank() OVER (ORDER BY s.dix DESC) AS b',
  '  FROM survey s JOIN delivery d ON d.id = s.delivery_id',
  ')',
  'SELECT delivery_id AS "배송 번호", survey_id AS "조사 번호", rps AS "RPS",',
  '  a AS "RPS 전체 순위", dix AS "DIX", b AS "DIX 전체 순위",',
  '  sum(CASE WHEN a <= 5 AND b <= 5 THEN 1 ELSE 0 END) OVER () AS "상위 5개 공통 개수"',
  'FROM ranked WHERE a <= 5 OR b <= 5',
  'ORDER BY a',
].join('\n');

const measure = (label: string) => ({ metric: null, label, divide_by: null });
const note = (code: string, text: string, params: Record<string, string> = {}) => ({
  code,
  params,
  text,
});
const LEFT_OUT = note('scope.default_filter', '배송을 마친 것만 셌습니다.', {
  column: '상태',
  term: '마친 배송',
  values: '배송 완료',
});

// What each of them says it was held to.
const READ = {
  knowledge_version: 12,
  tables: [],
  joins: [],
  joins_complete: true,
  rules: [],
  periods: [],
  ratios: [],
  filters: [
    {
      table: 'survey',
      column: 'late_before',
      column_label: '지연 이력',
      op: '=',
      values: ['있음'],
    },
  ],
};

const RESULTS = [
  {
    id: 'counts',
    ask: '고유 손님 수, 늦은 배송 수, 조사 기록 수를 각각 구해 주세요. 같은 손님이 여러 번 나오면 한 번만 셉니다.',
    engine: 'queryspec',
    groups: {},
    columns: ['대상 손님 수', '늦은 배송 수', '조사 기록 수'],
    types: ['bigint', 'bigint', 'bigint'],
    rows: [['398', '405', '412']],
    sql: 'SELECT count(DISTINCT c.id) AS "대상 손님 수", count(DISTINCT d.id) AS "늦은 배송 수", count(*) AS "조사 기록 수" FROM survey s JOIN delivery d ON d.id = s.delivery_id JOIN customer c ON c.id = d.customer_id',
  },
  {
    id: 'urgency',
    ask: '조사 기록을 급한 정도별로 나누어 각각의 건수를 보여 주세요. 급한 정도가 비어 있는 기록은 따로 표시합니다.',
    engine: 'queryspec',
    groups: { '급한 정도': 'urgency' },
    columns: ['급한 정도', '조사 기록 수'],
    types: ['varchar', 'bigint'],
    rows: [
      ['아주 급함', '134'],
      ['급함', '93'],
      ['조금 급함', '96'],
      ['보통', '89'],
    ],
    sql: 'SELECT s.urgency AS "급한 정도", count(*) AS "조사 기록 수" FROM survey s GROUP BY 1',
  },
  {
    id: 'top',
    ask: '조사 기록마다 불편 지수에 급한 정도의 배수를 곱한 보상 점수(RPS)를 계산해 상위 5개를 손님 번호, 배송 번호, 조사 번호, 급한 정도, DRS, DIX, RPS와 함께 보여 주세요.',
    engine: 'queryspec',
    // The name of a customer and the record of the weather came along unasked.
    groups: {
      '손님 번호': 'customer_id',
      '손님 번호 이름': null,
      '배송 번호': 'delivery_id',
      '조사 번호': 'id',
      '급한 정도': 'urgency',
      'Weather log ref': 'weather_ref',
    },
    columns: [
      '손님 번호',
      '손님 번호 이름',
      '배송 번호',
      '조사 번호',
      '급한 정도',
      'Weather log ref',
      '지연 반복 점수 (DRS)',
      '불편 지수 (DIX)',
      '보상 점수 (RPS)',
    ],
    types: [
      ...Array.from({ length: 6 }, () => 'varchar'),
      'double',
      'decimal(12,3)',
      'decimal(12,3)',
    ],
    rows: TOP,
    sql: 'SELECT c.id AS "손님 번호", c.name AS "손님 번호 이름", d.id AS "배송 번호", s.id AS "조사 번호", s.urgency AS "급한 정도", s.weather_ref AS "Weather log ref", c.drs AS "지연 반복 점수 (DRS)", s.dix AS "불편 지수 (DIX)", s.dix * m.times AS "보상 점수 (RPS)" FROM survey s JOIN delivery d ON d.id = s.delivery_id JOIN customer c ON c.id = d.customer_id JOIN multiplier m ON m.urgency = s.urgency ORDER BY "보상 점수 (RPS)" DESC, d.id ASC LIMIT 5',
  },
  {
    id: 'ranks',
    ask: 'RPS 순위와 DIX만으로 매긴 순위의 상위 5개에 한 번이라도 든 배송에 대해 두 점수와 각각의 전체 순위를 비교하고, 두 상위 5개에 공통으로 든 배송의 수를 보여 주세요.',
    engine: 'direct',
    columns: [
      '배송 번호',
      '조사 번호',
      'RPS',
      'RPS 전체 순위',
      'DIX',
      'DIX 전체 순위',
      '상위 5개 공통 개수',
    ],
    types: ['varchar', 'varchar', 'decimal(12,3)', 'bigint', 'decimal(12,3)', 'bigint', 'bigint'],
    rows: RANKED,
    sql: LONG_SQL,
  },
] as const;
export type ResultId = (typeof RESULTS)[number]['id'];
export const IDS: ResultId[] = RESULTS.map(({ id }) => id);

/** A plan and what it says of its columns: the stored one each group is, by its label; null
 * for the name of the one before it, which the server adds. */
const planned = (groups: Record<string, string | null>, columns: readonly string[]) => {
  const given = Object.entries(groups);
  return {
    spec: {
      dimensions: given.flatMap(([label, column]) =>
        column ? [{ table: 'survey', column, label, time_grain: null }] : [],
      ),
      measures: columns.slice(given.length).map(measure),
      period: null,
      reason: '',
    },
    column_schema: {
      version: 1,
      columns: columns.map((_, i) => {
        if (i >= given.length) return { role: 'measure' };
        return given[i][1] ? { role: 'dimension' } : { role: 'dimension_label', of: i - 1 };
      }),
    },
  };
};
/** What the company's knowledge has of the records it asks about. */
const [ORDERS] = showcaseSnapshot.tables;
const SURVEY = {
  ...ORDERS,
  id: 'survey',
  name: 'survey',
  label: '조사 기록',
  columns: [
    ['id', '조사 번호', 'identifier'],
    ['delivery_id', '배송 번호', 'identifier'],
    ['customer_id', '손님 번호', 'identifier'],
    ['weather_ref', 'Weather log ref', 'identifier'],
    ['urgency', '급한 정도', 'dimension'],
  ].map(([name, label, role]) => ({ ...ORDERS.columns[0], name, label, role, synonyms: [] })),
};

const table = (columns: string[], rows: (string | null)[][]) =>
  [columns, columns.map(() => '---'), ...rows].map((row) => `|${row.join('|')}|`).join('\n');
/** What it is answered with: words of its own, a table the report has already, two ranks. */
export const SAID = [
  '늦은 배송을 거듭 겪은 손님은 **398명**입니다. 전체 기간 기준입니다.',
  '**급한 정도별 조사 기록 수**\n\n' +
    table(['급한 정도', '조사 기록 수'], RESULTS[1].rows as never),
  '**RPS와 DIX만으로 매긴 순위 비교**\n\n' +
    table(
      ['배송 번호', 'RPS (순위)', 'DIX (순위)'],
      RANKED.map((row) => [row[0], `${row[2]} (${row[3]}위)`, `${row[4]} (${row[5]}위)`]),
    ),
  '**순위가 달라지는 이유**\n- RPS는 DIX에 급한 정도의 배수를 곱하므로 급할수록 크게 올라갑니다.\n- DIX만으로 보면 상위에 들던 배송이 RPS에서는 내려갑니다.',
].join('\n\n');

type Started = Awaited<ReturnType<typeof conversation>>;
export type Part = Record<string, unknown> & { id: string; question: string; status: string };

/** The question asked, and its results told one at a time in the order a test gives. */
export async function parcels(page: Page) {
  const c: Started = await conversation(page, ASKED, { tables: [SURVEY] });
  // As the server tells every question of a project.
  const asked = { ...c.root, project_id: c.id };
  const results = RESULTS.map((made): Part => ({
    ...asked,
    id: made.id,
    question: SHARED + made.ask,
    agent_turn_id: c.root.id,
    parent_id: 'split',
    status: 'answered',
    revision: 2,
    parts: [],
    answer: {
      ...c.child.answer,
      question: SHARED + made.ask,
      engine: made.engine,
      ...('groups' in made ? planned(made.groups, made.columns) : { spec: null }),
      read: READ,
      columns: made.columns,
      column_types: made.types,
      rows: made.rows,
      sql: made.sql,
      notes: [LEFT_OUT, note('text', '질문을 이렇게 읽었습니다.')],
    },
  }));
  const split = {
    ...asked,
    id: 'split',
    agent_turn_id: c.root.id,
    status: 'split',
    question: ASKED,
    parts: IDS,
  };
  const done = new Set<string>();
  const running = (part: Part) => ({ ...part, status: 'running', answer: null, revision: 1 });
  /** The conversation as it is read now, with `more` in place of the results it names. */
  const read = (more: Part[] = []) =>
    c.setQuestions([
      asked,
      split,
      ...results.map(
        (part) =>
          more.find(({ id }) => id === part.id) ?? (done.has(part.id) ? part : running(part)),
      ),
    ]);
  let sequence = 0;
  const history: Record<string, unknown>[] = [];
  const step = async (name: string) => {
    const at = new Date().toISOString();
    for (const past of history) past.finished_at = at;
    const now = {
      sequence: ++sequence,
      step: name,
      text: name,
      words: {},
      started_at: at,
      finished_at: null,
      elapsed_ms: 500,
    };
    history.push(now);
    await c.emit({
      type: 'progress',
      turn_id: c.root.id,
      language: 'ko',
      ...now,
      history,
      finished: false,
      turn_elapsed_ms: 2000,
      first_result_ms: null,
      total_ms: null,
    });
  };
  const plan = ({ id, answer }: Part) => {
    const { columns } = answer as { columns: string[] };
    return {
      question_id: id,
      revision: 1,
      attempt: 0,
      stage: 'queryspec',
      step: 'query',
      measures: columns.slice(-1),
      groups: columns.slice(0, 1),
      filters: ['지연 이력 있음', '지연 반복 점수 1.5 초과'],
      relationships: [],
      period: '',
    };
  };
  return {
    ...c,
    results,
    split,
    read,
    step,
    /** The four are being worked out, and the page is told so. */
    begin: async () => {
      await step('understanding');
      await c.progress({
        narration: [
          {
            sequence: 1,
            source: 'agent',
            kind: 'preface',
            text: '정의부터 확인하고 네 가지를 계산하겠습니다.',
          },
        ],
      });
      read();
      await step('reading_data');
      await c.progress({
        question_ids: ['split', ...IDS],
        current_plans: results.map(plan) as never,
      });
    },
    /** One of them is settled for good while the others go on. */
    arrive: async (id: ResultId) => {
      const part = results.find((one) => one.id === id)!;
      done.add(id);
      read();
      await c.emit({
        type: 'result_ready',
        turn_id: c.root.id,
        part_id: id,
        call_id: 'calculation',
        index: IDS.indexOf(id),
        of: IDS.length,
        ready_at: new Date().toISOString(),
        elapsed_ms: 2000,
        question: part,
      });
      await c.progress({
        current_plans: results.filter((one) => !done.has(one.id)).map(plan) as never,
      });
    },
    write: async () => {
      await step('reviewing_results');
      await step('composing');
    },
    complete: (listed: unknown[] = results) => c.finish(listed, SAID, [split, ...listed]),
  };
}
