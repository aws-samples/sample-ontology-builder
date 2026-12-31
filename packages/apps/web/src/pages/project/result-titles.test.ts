import { beforeAll, describe, expect, test } from 'vitest';
import i18n, { ready } from '../../i18n';
import type { Answer, Question } from '../../lib/questions';
import { answerColumns } from '../../lib/answer-columns';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { askedColumns } from './asked-columns';
import { partNames, resultTitles } from './result-titles';

beforeAll(async () => {
  await ready;
  await i18n.changeLanguage('ko');
});

const LONG = '전체 기간을 대상으로 늦은 배송을 거듭 겪은 손님만 골라 다음을 계산해 주세요: ';

function result(
  id: string,
  columns: string[],
  types: string[],
  rows: (string | null)[][],
  more: Partial<Answer> = {},
  asked = LONG + id,
): Question {
  return {
    id,
    conversation_id: 'c',
    question: asked,
    asked_at: '2026-01-01T00:00:00Z',
    finished_at: null,
    status: 'answered',
    error: '',
    term_answer: null,
    knowledge_added: null,
    answer: {
      question: asked,
      status: 'answered',
      engine: 'direct',
      spec: null,
      sql: `SELECT ${columns.map((c, i) => (types[i] === 'varchar' ? `t.c${i} AS "${c}"` : `sum(t.c${i}) AS "${c}"`)).join(', ')} FROM t GROUP BY 1`,
      columns,
      column_types: types,
      rows,
      notes: [],
      message: '',
      clarification: null,
      knowledge_version: 1,
      elapsed_ms: {},
      scanned_bytes: 0,
      ...more,
    },
  };
}
const titled = (results: Question[], said = '') =>
  [...resultTitles(results, said, undefined, 'ko').values()].map((title) => title.text);
const read = (filters: unknown[] = [], periods: unknown[] = []) =>
  ({
    knowledge_version: 1,
    tables: [],
    joins: [],
    joins_complete: true,
    rules: [],
    periods,
    filters,
    ratios: [],
  }) as never;

const on = (column_label: string, op: string, ...values: unknown[]) => ({
  table: 't',
  column: column_label,
  column_label,
  op,
  values,
});
/** The same result, held to these. */
const held = (of: Question, filters: unknown[], periods: unknown[] = [], more = {}): Question => ({
  ...of,
  answer: { ...of.answer!, read: read(filters, periods), ...more },
});
const partitions = (start: string | null, end: string | null, how = '') => ({
  table: 't',
  key: 'dt',
  start,
  end,
  how,
});

const counts = result(
  'counts',
  ['대상 손님 수', '늦은 배송 수', '조사 기록 수'],
  ['bigint', 'bigint', 'bigint'],
  [['111', '111', '111']],
);
const grades = result(
  'grades',
  ['급한 정도', '조사 기록 수'],
  ['varchar', 'bigint'],
  [
    ['급함', '34'],
    ['보통', '28'],
  ],
);
const total = (id: string, name = '매출액') => result(id, [name], ['bigint'], [['120']]);
const ordered = (order: string, more = '', name = 'Return Pressure Score (RPS)') =>
  result(
    'top',
    ['손님 번호', name],
    ['varchar', 'double'],
    [
      ['C-1', '9.5'],
      ['C-2', '8.25'],
    ],
    {
      sql: `SELECT c.id AS "손님 번호", s.dix * m.times AS "${name}"${more} FROM s JOIN m ON m.u = s.u JOIN c ON c.id = s.c ${order}`,
    },
  );
const top = ordered('ORDER BY 2 DESC, c.id LIMIT 2');

describe('a short title says what a result shows', () => {
  const ranks = result(
    'ranks',
    ['배송 번호', 'RPS', 'RPS 전체 순위', 'DIX', 'DIX 전체 순위'],
    ['varchar', 'double', 'bigint', 'double', 'bigint'],
    [
      ['D-1', '9.1', '1', '3.2', '2'],
      ['D-2', '8.1', '2', '3.9', '1'],
    ],
  );

  test('from the names and the order in the results, keeping each question to be read', () => {
    const titles = resultTitles(
      [counts, grades, top, ranks],
      'RPS와 DIX를 견줘 주세요',
      undefined,
      'ko',
    );
    expect([...titles.values()].map((title) => title.text)).toEqual([
      '주요 수치',
      '급한 정도별 조사 기록 수',
      'RPS 상위 2건',
      'RPS·DIX 순위 비교',
    ]);
    expect(titles.get('top')!.asked).toBe(top.question);
  });

  test('a short question names its result itself', () => {
    const short = { ...grades, id: 'short', question: '급한 정도별 조사 기록 수' };
    expect(resultTitles([short, top], '', undefined, 'ko').get('short')).toEqual({
      text: '급한 정도별 조사 기록 수',
    });
  });

  test('the short form of a name only where it was said and the name spells it out', () => {
    expect(titled([top, grades])[0]).toBe('Return Pressure Score (RPS) 상위 2건');
    // What stands behind a name may be its unit, or be spelled in another language.
    for (const name of ['매출액 (USD)', '보상 점수 (RPS)', 'Used power (KWH)'])
      expect(titled([ordered('ORDER BY 2 DESC LIMIT 2', '', name), grades], 'USD RPS KWH')[0]).toBe(
        `${name} 상위 2건`,
      );
  });

  test.each([
    ['all there are, fewer than it may return', 'ORDER BY 2 DESC LIMIT 5', '', '손님 번호별 RPS'],
    ['the lowest', 'ORDER BY 2 LIMIT 2', '', 'RPS 하위 2건'],
    ['the first by what it does not show', 'ORDER BY s.at DESC LIMIT 2', '', null],
    ['the next ones', 'ORDER BY 2 DESC OFFSET 2 LIMIT 2', '', null],
    ['the first kept on the way', 'WHERE s.id IN (SELECT id FROM s ORDER BY at LIMIT 9)', '', null],
  ])('%s', (_, order, more, title) => {
    const one = ordered(order, more);
    expect(titled([one, grades], 'RPS')[0]).toBe(title ?? one.question);
  });

  test('the first few a plan asked for, however many stand at the last place', () => {
    const plan = (top: unknown, measures: string[], more = {}) =>
      result(
        'plan',
        ['지역', ...measures],
        ['varchar', ...measures.map(() => 'bigint')],
        ['서울', '부산', '대구', '광주'].map((region) => [region, ...measures.map(() => '7')]),
        {
          engine: 'queryspec',
          spec: {
            top,
            measures: measures.map((label) => ({ label })),
            dimensions: [{ label: '지역', table: 't', column: 'region' }],
            period: null,
            reason: '',
            ...more,
          } as never,
          sql: 'SELECT d0, m0 FROM (SELECT d0, m0, RANK() OVER (ORDER BY m0 DESC) AS m1 FROM t) WHERE m1 <= 3 ORDER BY m0 DESC LIMIT 1001',
        },
      );
    const first = (one: Question) => titled([one, grades])[0].replace(one.question, '-');
    const three = { n: 3, lowest: false };
    expect(first(plan(three, ['매출액']))).toBe('매출액 상위 4건');
    expect(first(plan({ n: 3, lowest: true, measure: 1 }, ['매출액', '비용']))).toBe(
      '비용 하위 4건',
    );
    // The next ones, by a figure it does not show, or the first of a rank it never asked for.
    expect(first(plan(three, ['매출액'], { offset: 2 }))).toBe('-');
    expect(first(plan(three, ['매출액'], { measures: [{ label: '비용' }] }))).toBe('-');
    expect(first(plan(null, ['매출액']))).toBe('-');
  });

  test('a rank it is put in order by is read as the figure it belongs to', () => {
    const by = (way: string, scores: string[], over = `ORDER BY s.wis ${way}`, name = 'WIS 순위') =>
      result(
        'by',
        ['조사 번호', 'WIS', name],
        ['varchar', 'double', 'bigint'],
        scores.map((score, i) => [`S-${i}`, score, String(i + 1)]),
        {
          sql: `WITH q AS (SELECT s.id, s.wis, rank() OVER (${over}) AS r FROM s) SELECT q.id AS "조사 번호", q.wis AS "WIS", q.r AS "${name}" FROM q ORDER BY q.r LIMIT 3`,
        },
      );
    const first = (one: Question) => titled([one, grades])[0].replace(one.question, '-');
    expect(first(by('DESC', ['9.1', '8.4', '7.2']))).toBe('WIS 상위 3건');
    expect(first(by('ASC', ['1.5', '2', '10']))).toBe('WIS 하위 3건');
    // Neither way along the figure, of no figure by its name, or first in each group only.
    expect(first(by('DESC', ['9.1', '7.2', '8.4']))).toBe('-');
    expect(first(by('DESC', ['9.1', '8.4', '7.2'], undefined, '순번'))).toBe('-');
    expect(first(by('', ['9.1', '8.4', '7.2'], 'PARTITION BY s.region ORDER BY s.wis DESC'))).toBe(
      '-',
    );
  });

  test.each([
    ['names of fields', { columns: ['grade', 'n'] }],
    [
      'a list of records',
      {
        columns: ['지역', '조사 기록 수'],
        rows: [
          ['서울', '3'],
          ['서울', '4'],
        ],
      },
    ],
    ['one group alone', { rows: [['급함', '34']] }],
    ['a query that is not given', { sql: '' }],
    ['rows withheld in part', {}, { projection_scope: 'narrowed' }],
    ['not confirmed', { refusal: { code: 'review.unresolved_empty' } }],
  ] as [string, Partial<Answer>, Partial<Question>?][])(
    '%s keep the question',
    (_, change, about = {}) => {
      const one = { ...grades, ...about, answer: { ...grades.answer!, ...change } };
      expect(titled([one, counts])[0]).toBe(grades.question);
    },
  );
});

describe('a title tells its result from the others, or its question does', () => {
  test('two it cannot tell apart keep their questions', () => {
    const twin = { ...grades, id: 'twin', question: LONG + '모든 기록으로 다시 계산' };
    expect(titled([grades, twin])).toEqual([grades.question, twin.question]);
    // The same figure counted twice, whatever stands beside it.
    const again = result('again', ['매출액', '비용'], ['bigint', 'bigint'], [['120', '7']]);
    expect(titled([total('one'), again])).toEqual([LONG + 'one', again.question]);
    expect(titled([total('one'), grades])).toEqual(['매출액', '급한 정도별 조사 기록 수']);
  });

  test('beside one that names its columns as fields, it may be the same figure again', () => {
    const fields = (columns: string[], types: string[]) =>
      result('fields', columns, types, [['7', '7']]);
    const [figures, groups] = [
      fields(['txn_count', 'total'], ['bigint', 'bigint']),
      fields(['grade', '손님 수'], ['varchar', 'bigint']),
    ];
    expect(titled([counts, figures])).toEqual([counts.question, figures.question]);
    expect(titled([grades, figures])[0]).toBe('급한 정도별 조사 기록 수');
    // Of other things, or of the same by a name of their own.
    expect(titled([grades, groups])[0]).toBe('급한 정도별 조사 기록 수');
    const again = fields(['grade', '조사 기록 수'], ['varchar', 'bigint']);
    expect(titled([grades, again])[0]).toBe(grades.question);
  });

  test('a whole number its query does not explain may be a figure or a name', () => {
    const counted = counts.answer!.columns.map((name) => `(SELECT count(*) FROM q) AS "${name}"`);
    const again = { ...counts, id: 'again', question: LONG + '모든 기록으로 다시 계산' };
    again.answer = { ...counts.answer!, sql: `WITH q AS (SELECT 1) SELECT ${counted.join(', ')}` };
    expect(titled([counts, again])).toEqual([counts.question, again.question]);
    const both = result(
      'both',
      ['지역', '주문 건수', '매출액'],
      ['varchar', 'bigint', 'decimal(12,2)'],
      [
        ['서울', '3', '1.5'],
        ['부산', '4', '2.5'],
      ],
    );
    const union = `${both.answer!.sql} UNION ALL ${both.answer!.sql}`;
    expect(titled([both, counts])[0]).toBe('지역별 주문 건수·매출액');
    expect(titled([{ ...both, answer: { ...both.answer!, sql: union } }, counts])[0]).toBe(
      both.question,
    );
  });

  test('another value of one column, or other days', () => {
    const seoul = held(grades, [on('지역', '=', '서울'), on('점수', '>', '1')]);
    const busan = held({ ...grades, id: 'busan' }, [on('지역', '=', '부산'), on('점수', '>', '1')]);
    expect(titled([seoul, busan])).toEqual([
      '급한 정도별 조사 기록 수 · 지역 = 서울',
      '급한 정도별 조사 기록 수 · 지역 = 부산',
    ]);
    const from = (id: string, score: string) => held(total(id), [on('점수', '<', score)]);
    expect(titled([from('a', '50'), from('b', '60')])).toEqual([
      '매출액 · 점수 < 50',
      '매출액 · 점수 < 60',
    ]);
  });

  test('a condition only one of them says is said, and the other keeps its question', () => {
    // It may be held to the same and say it another way, or to nothing: its question tells.
    const orders = total('orders', '주문 건수');
    expect(titled([held(total('seoul'), [on('지역', '=', '서울')]), held(orders, [])])).toEqual([
      '매출액 · 지역 = 서울',
      orders.question,
    ]);
    // Said by all, it tells none of them from the others.
    const late = [on('지연 이력', '=', '있음')];
    expect(titled([held(total('all'), late), held(orders, late), held(grades, late)])).toEqual([
      '매출액',
      '주문 건수',
      '급한 정도별 조사 기록 수',
    ]);
    // A column of no name people use cannot be said; nor can more than a title holds.
    const coded = held(total('coded'), [on('st_cd', '=', 'C')]);
    const many = held(total('many'), [on('가', '=', '1'), on('나', '=', '2'), on('다', '=', '3')]);
    for (const one of [coded, many])
      expect(titled([one, orders])).toEqual([one.question, orders.question]);
    // Whether a value is there at all is how a query reads it.
    expect(titled([held(total('is'), [on('st_cd', 'is not null')]), orders])[0]).toBe('매출액');
  });

  test('a plan that never names a column is held to nothing of it', () => {
    const planned = (name: string, filters: unknown[], ...named: string[]) =>
      held(total(name, name), filters, [], {
        engine: 'queryspec',
        spec: {
          measures: [{ label: name }],
          dimensions: [],
          filters: named.map((column) => ({ any: [{ table: 't', column }] })),
          period: null,
          reason: '완료',
        },
      });
    const done = planned('매출액', [on('상태', '=', '완료')], '상태');
    expect(titled([done, planned('방문자 수', [])])).toEqual(['매출액 · 상태 = 완료', '방문자 수']);
    // Named in a way its query cannot say, it may be held to it.
    const maybe = planned('방문자 수', [], '상태');
    expect(titled([done, maybe])).toEqual(['매출액 · 상태 = 완료', maybe.question]);
    // The same figure is told by what only one says where the other is held to none of it.
    const all = { ...planned('매출액', []), id: 'all', question: LONG + '모두' };
    expect(titled([done, all])).toEqual(['매출액 · 상태 = 완료', all.question]);
    const other = { ...planned('매출액', [], '상태'), id: 'other', question: LONG + '달리' };
    expect(titled([done, other])).toEqual([done.question, other.question]);
    const written = { ...held(total('매출액'), []), id: 'written', question: LONG + '따로' };
    expect(titled([done, written])).toEqual([done.question, written.question]);
  });

  test('a column its rows are told apart by is seen in them', () => {
    const seoul = held(total('seoul'), [on('급한 정도', '=', '급함')]);
    expect(titled([seoul, held(grades, [])])).toEqual([
      '매출액 · 급한 정도 = 급함',
      '급한 정도별 조사 기록 수',
    ]);
  });

  test('the days asked for, never the partitions read for them', () => {
    const march = { start: '2026-03-01', end: '2026-03-31' };
    const april = { start: '2026-04-01', end: '2026-04-30' };
    const planned = (name: string, period: typeof march, ...read: unknown[]) =>
      held(total(`${name} ${period.start}`, name), [], read, {
        engine: 'queryspec',
        spec: { measures: [{ label: name }], dimensions: [], period, reason: '' },
      });
    const late = partitions('2026-03-01', '2026-04-07', 'period.partition_lag');
    expect(titled([planned('매출액', march, late), planned('매출액', april)])).toEqual([
      '매출액 · 2026-03-01 ~ 2026-03-31',
      '매출액 · 2026-04-01 ~ 2026-04-30',
    ]);
    const newest = partitions('2026-10-28', '2026-10-28', 'period.latest');
    expect(titled([planned('매출액', march), planned('가입자 수', march, newest)])).toEqual([
      '매출액',
      '가입자 수',
    ]);
    // A written query says them as conditions; its partitions alone may be other days.
    const wide = held(
      total('wide', '주문 건수'),
      [on('주문일', '>=', '2026-03-01 00:00:00'), on('주문일', '<', '2026-04-01')],
      [partitions('2026-03-01', '2026-04-07')],
    );
    expect(titled([wide, planned('매출액', march)])).toEqual(['주문 건수', '매출액']);
    expect(titled([wide, planned('매출액', april)])).toEqual([
      '주문 건수 · 2026-03-01 ~ 2026-03-31',
      '매출액 · 2026-04-01 ~ 2026-04-30',
    ]);
    const only = held(total('only', '주문 건수'), [], [partitions('2026-03-01', '2026-04-07')]);
    expect(titled([only, planned('매출액', march)])).toEqual([
      only.question,
      '매출액 · 2026-03-01 ~ 2026-03-31',
    ]);
    // The plan it was tried with first is not what it was held to.
    const tried = held(
      total('tried', '주문 건수'),
      [on('주문월', 'between', '2026-04-01', '2026-04-30')],
      [],
      {
        spec: { measures: [], dimensions: [], period: march, reason: '' },
      },
    );
    expect(titled([tried, planned('매출액', march)])[0]).toBe(
      '주문 건수 · 2026-04-01 ~ 2026-04-30',
    );
    const same = held(total('same'), [], [partitions('2026-03-01', '2026-04-07')]);
    expect(titled([only, same])).toEqual(['주문 건수', '매출액']);
  });

  test('from one that keeps its question as well', () => {
    const short = held({ ...grades, id: 'march', question: '3월 급한 정도별 조사 기록 수' }, [
      on('월', '=', '3'),
    ]);
    const long = held(grades, [on('월', '=', '4')]);
    expect(titled([short, long])).toEqual([
      '3월 급한 정도별 조사 기록 수',
      '급한 정도별 조사 기록 수 · 월 = 4',
    ]);
  });
});

describe('what a part is headed by until its result says what it shows', () => {
  const ALL = '전체 기간을 대상으로, 지연 이력이 있고 지연 반복 점수가 1.5를 넘는 손님의 ';
  const named = (...questions: string[]) =>
    [
      ...partNames(
        questions.map((question, i) => ({ ...counts, id: String(i), question })),
        undefined,
      ).values(),
    ].map((title) => title.text);

  test('the words that tell it from the others, in one sentence and without what brackets explain', () => {
    const questions = [
      `${ALL}고유 손님 수, 늦은 배송 수, 조사 기록 수를 각각 구해 주세요. 같은 손님은 한 번만 셉니다.`,
      `${ALL}조사 기록을 급한 정도(아주 급함, 급함, 보통)별로 나누어 건수를 보여 주세요.`,
      `${ALL}조사 기록 중 보상 점수(RPS: 불편 지수(DIX)에 배수를 곱한 값) 상위 5개를 보여 주세요.`,
    ];
    expect(named(...questions)).toEqual([
      '고유 손님 수, 늦은 배송 수, 조사 기록 수를 각각 구해 주세요',
      '조사 기록을 급한 정도별로 나누어 건수를 보여 주세요',
      '조사 기록 중 보상 점수 상위 5개를 보여 주세요',
    ]);
    // The whole question is there to be read.
    const [first] = partNames([{ ...counts, id: 'a', question: questions[0] }], undefined).values();
    expect(first.asked).toBe(questions[0]);
  });

  test('two that go on alike are told apart where they part', () => {
    const both = `${ALL}배송 가운데 두 점수 차이가 1.20을 넘는 배송을 대상으로 할 때, `;
    expect(
      named(
        `${both}조사가 참조한 기록으로 구한 배송 건수를 알려 주세요.`,
        `${both}배송에 이어진 모든 기록으로 구한 배송 건수를 알려 주세요.`,
        `${ALL}조사 기록을 급한 정도별로 나누어 건수를 보여 주세요.`,
      ),
    ).toEqual([
      '조사가 참조한 기록으로 구한 배송 건수를 알려 주세요',
      '배송에 이어진 모든 기록으로 구한 배송 건수를 알려 주세요',
      '조사 기록을 급한 정도별로 나누어 건수를 보여 주세요',
    ]);
  });

  test('where only the last words differ, with enough before them to be read, at one word', () => {
    expect(named(`${ALL}매출 합계와 건수를 지역별로.`, `${ALL}매출 합계와 건수를 월별로.`)).toEqual(
      ['매출 합계와 건수를 지역별로', '매출 합계와 건수를 월별로'],
    );
  });

  test('never from between a number and what it counts', () => {
    const [name] = named(`${ALL}점수 50 미만인 배송의 건수`, `${ALL}점수 50 이상인 배송의 건수`);
    expect(name).toBe('50 미만인 배송의 건수');
  });

  test('in English and in Japanese as well', () => {
    const en = 'For the whole period, among customers with repeated late deliveries, ';
    expect(
      named(`${en}how many deliveries are there?`, `${en}show the surveys by urgency. Skip none.`),
    ).toEqual(['How many deliveries are there?', 'Show the surveys by urgency']);
    // A particle belongs to the word before it, which is said again.
    const ja = '全期間を対象に、配送の遅れを繰り返し経験した登録済みの定義に当てはまる顧客';
    expect(
      named(
        `${ja}について、遅延配送数を求めてください。`,
        `${ja}の調査記録を緊急度別に示してください。`,
      ),
    ).toEqual([
      '顧客について、遅延配送数を求めてください',
      '顧客の調査記録を緊急度別に示してください',
    ]);
  });

  test('a short one, and one that nothing else tells apart, is its whole question', () => {
    expect(named('월별 배송 건수를 구해 주세요.', '월별 보상 금액 합계를 구해 주세요.')).toEqual([
      '월별 배송 건수를 구해 주세요.',
      '월별 보상 금액 합계를 구해 주세요.',
    ]);
    const twice = [`${ALL}매출(세금 제외)을 보여 주세요.`, `${ALL}매출(세금 포함)을 보여 주세요.`];
    expect(named(...twice)).toEqual(twice);
  });
});

describe('the columns a question lists', () => {
  const columns = [
    '손님 번호',
    '손님 번호 이름',
    '배송 번호',
    '급한 정도',
    'Weather log ref',
    '지연 점수 (DRS)',
    '보상 점수 (RPS)',
  ];
  const types = ['varchar', 'varchar', 'varchar', 'varchar', 'varchar', 'double', 'double'];
  const roles: Record<string, unknown> = {
    '손님 번호 이름': { role: 'dimension_label', of: 0 },
    '지연 점수 (DRS)': { role: 'measure' },
    '보상 점수 (RPS)': { role: 'measure' },
  };
  const known = (role: string, more = {}) =>
    ({
      tables: [
        {
          id: 'survey',
          columns: [
            { name: 'Weather log ref', label: 'Weather log ref', role, synonyms: [], ...more },
          ],
        },
      ],
    }) as unknown as KnowledgeSnapshot;
  const wide = (
    names = columns,
    kinds = types,
    { snapshot = known('identifier'), filled = false } = {},
  ) => {
    const row = names.map((name) => (name === '손님 번호 이름' && !filled ? null : '1'));
    const figures = names.filter((name) => (roles[name] as { role?: string })?.role === 'measure');
    const answer = result('wide', names, kinds, [row, row.map((v) => v && '2')], {
      engine: 'queryspec',
      column_schema: {
        version: 1,
        columns: names.map((name) => roles[name] ?? { role: 'dimension' }),
      } as never,
      spec: {
        measures: figures.map((label) => ({ label })),
        dimensions: names
          .filter((name) => !roles[name])
          .map((label) => ({ label, table: 'survey', column: label })),
        period: null,
        reason: '',
      } as never,
    }).answer!;
    return (...said: string[]) => {
      const at = askedColumns(answer, answerColumns(answer, snapshot), said, snapshot);
      return at && at.map((i) => names[i]);
    };
  };
  const list =
    '상위 5개를 손님 번호, 배송 번호, 급한 정도, 지연 점수(DRS), 보상 점수(RPS)와 함께 보여 주세요.';
  const asked = ['손님 번호', '배송 번호', '급한 정도', '지연 점수 (DRS)', '보상 점수 (RPS)'];

  test('stand first, whatever the calculation brought along between them', () => {
    expect(wide()(list)).toEqual(asked);
    expect(
      wide()(
        '보상할 순서를 알려 주세요.',
        '손님 번호, 배송 번호, 급한 정도, DRS, RPS를 구해 주세요.',
      ),
    ).toEqual(asked);
  });
  test('with the name of a code beside it, where its rows have one', () => {
    expect(wide(columns, types, { filled: true })(list)).toEqual([
      '손님 번호',
      '손님 번호 이름',
      ...asked.slice(1),
    ]);
  });
  test.each([
    [
      'a figure is not in the list',
      '손님 번호, 배송 번호, 급한 정도, 지연 점수(DRS)를 보여 주세요.',
    ],
    ['only the figures are named', '손님마다 지연 점수(DRS), 보상 점수(RPS)를 보여 주세요.'],
    ['another column may be meant by other words', `${list} 손님 이름도 옆에 적어 주세요.`],
    ['or by one word of its name', `${list} Add the weather of that day.`],
    ['nothing is listed', '보상 점수가 높은 손님 다섯을 보여 주세요. 배송 번호도요.'],
  ])('stay as they came where %s', (_, said) => {
    expect(wide()(said)).toBeNull();
  });
  test('stay as they came where one more may be needed to read them', () => {
    // A currency, a grade, a day: whatever the knowledge does not have as the ID of a record.
    for (const role of ['code', 'dimension', 'time', 'attribute'])
      expect(wide(columns, types, { snapshot: known(role) })(list)).toBeNull();
    expect(wide(columns, types, { snapshot: { tables: [] } as never })(list)).toBeNull();
    // Named in the question by what the knowledge calls it in another language.
    const names = { i18n: { ko: { label: '날씨 기록', description: '', synonyms: ['기상'] } } };
    const other = wide(columns, types, { snapshot: known('identifier', names) });
    expect(other(list)).toEqual(asked);
    expect(other(`${list} 그날 날씨도요.`)).toBeNull();
    expect(other(`${list} 기상도 알려 주세요.`)).toBeNull();
  });
  test('whatever word of theirs the question says of another column', () => {
    // It asks about delays: the listed score has the word as well, so the record is not meant.
    const names = { i18n: { ko: { label: '지연 기록', description: '', synonyms: [] } } };
    const noted = wide(columns, types, { snapshot: known('identifier', names) });
    expect(noted(`지연이 잦은 손님을 찾아 ${list}`)).toEqual(asked);
    expect(noted(`${list} 지연 기록도 옆에 적어 주세요.`)).toBeNull();
    // A name made of the words of others is meant where all of it stands, however spaced.
    const parts = { i18n: { ko: { label: '배송 지연 번호', description: '', synonyms: [] } } };
    const made = wide(columns, types, { snapshot: known('identifier', parts) });
    expect(made(`지연이 잦은 배송을 찾아 ${list}`)).toEqual(asked);
    expect(made(`${list} 배송지연 번호도요.`)).toBeNull();
  });
  test('by the short form the question gives a name', () => {
    const long = columns.map((name) => (name === '보상 점수 (RPS)' ? '보상 점수' : name));
    roles['보상 점수'] = { role: 'measure' };
    const read = wide(long);
    const kept = [...asked.slice(0, -1), '보상 점수'];
    const by = '손님 번호, 배송 번호, 급한 정도, DRS, RPS와 함께 보여 주세요.';
    expect(read(`보상 점수(RPS = 지연 점수의 두 배)가 높은 다섯을 ${by}`)).toEqual(kept);
    expect(read('보상 점수(RPS)가 높은 다섯을 찾아 주세요.', by)).toEqual(kept);
    // No text says what the letters stand for.
    expect(read(`보상 점수가 높은 다섯을 ${by}`)).toBeNull();
  });
  test('stay as they came in a table that is not wide, or with nothing before what was asked', () => {
    expect(wide(columns.slice(2), types.slice(2))(list)).toBeNull();
    const behind = [...asked, 'Weather log ref', '손님 번호 이름'];
    expect(
      wide(behind, ['varchar', 'varchar', 'varchar', 'double', 'double', 'varchar', 'varchar'])(
        list,
      ),
    ).toBeNull();
  });
});
