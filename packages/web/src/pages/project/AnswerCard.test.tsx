import { render, screen } from '@testing-library/react';
import type { Answer, Measure, Question } from '../../lib/questions';
import i18n from '../../i18n';
import { AnswerCard, OntopStep } from './AnswerCard';

const answer: Answer = {
  question: '대상별 소요일 중앙값',
  status: 'answered',
  spec: null,
  engine: 'direct',
  fallthrough: [
    {
      engine: 'queryspec',
      kind: 'shape',
      reason: '표현할 수 없음',
      shape: '집계한 값을 다시 집계',
    },
    { engine: 'ontop', kind: 'failed', reason: '번역 실패' },
  ],
  sql: 'SELECT 1',
  columns: ['값'],
  rows: [['1']],
  notes: [],
  message: '',
  clarification: null,
  knowledge_version: 3,
  elapsed_ms: {},
  scanned_bytes: 0,
};

const question = (over: Partial<Question>): Question => ({
  id: 'q1',
  conversation_id: 'c1',
  question: '대상별 소요일 중앙값',
  asked_at: '2026-09-25T00:00:00Z',
  finished_at: '2026-09-25T00:00:09Z',
  status: 'answered',
  answer,
  error: '',
  term_answer: null,
  knowledge_added: null,
  remembered: [],
  ...over,
});

test('an answer the model wrote the SQL for says so, and a running question says which path it tries', () => {
  const { rerender } = render(<AnswerCard question={question({})} />);
  expect(screen.getByText(/모델이 직접 쓴 SQL로 답했습니다/)).toBeInTheDocument();

  rerender(<AnswerCard question={question({ status: 'running', stage: 'ontop', answer: null })} />);
  expect(screen.getByText(/Ontop으로 다시 풀어보는 중/)).toBeInTheDocument();
});

test('a running question says the step it is on, as the answer reports it', () => {
  const running = (over: Partial<Question>) =>
    question({ status: 'running', answer: null, stage: 'queryspec', ...over });
  const { rerender } = render(<AnswerCard question={running({ step: 'interpret' })} />);
  expect(screen.getByRole('status')).toHaveTextContent('질문을 해석하는 중');

  rerender(<AnswerCard question={running({ step: 'query' })} />);
  expect(screen.getByRole('status')).toHaveTextContent('데이터를 조회하는 중');

  rerender(<AnswerCard question={running({ step: 'retry' })} />);
  expect(screen.getByRole('status')).toHaveTextContent('해석을 고쳐 다시 읽는 중');

  rerender(<AnswerCard question={running({ step: 'review' })} />);
  expect(screen.getByRole('status')).toHaveTextContent('결과가 질문에 맞는지 확인하는 중');

  // A later path reads and runs in one step; its review is said as the review.
  rerender(<AnswerCard question={running({ stage: 'direct', step: '' })} />);
  expect(screen.getByRole('status')).toHaveTextContent('모델이 SQL을 직접 쓰는 중');
});

test('a question no path answered lists each path and why', () => {
  render(
    <AnswerCard
      question={question({
        status: 'not_answerable',
        error: '답할 수 없습니다',
        answer: {
          ...answer,
          status: 'not_answerable',
          engine: 'queryspec',
          fallthrough: [
            ...answer.fallthrough!,
            { engine: 'direct', kind: 'not_answerable', reason: '데이터 없음' },
          ],
        },
      })}
    />,
  );
  expect(screen.getByText('집계한 값을 다시 집계', { exact: false })).toBeInTheDocument();
  expect(screen.getByText('번역 실패')).toBeInTheDocument();
  expect(screen.getByText('데이터 없음')).toBeInTheDocument();
});

test('a reply to a greeting is a plain bubble whose suggestions ask', async () => {
  const { default: userEvent } = await import('@testing-library/user-event');
  const asked: string[] = [];
  render(
    <AnswerCard
      question={question({
        status: 'chat',
        answer: {
          ...answer,
          status: 'chat',
          engine: 'queryspec',
          fallthrough: [],
          message: '안녕하세요',
        },
      })}
      suggestions={['지난달 매출']}
      onAsk={(text) => asked.push(text)}
    />,
  );
  expect(screen.getByText('안녕하세요')).toBeInTheDocument();
  expect(screen.queryByText(/답하지 못했습니다|답할 수 없/)).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '지난달 매출' }));
  expect(asked).toEqual(['지난달 매출']);
});

test('what the documents say about an answer is quoted with the document it is from', () => {
  render(
    <AnswerCard
      question={question({
        answer: {
          ...answer,
          engine: 'queryspec',
          fallthrough: [],
          evidence: [
            {
              document_id: 'd1',
              document: '운영 정책.pdf',
              kind: 'definition',
              text: 'NPU는 첫 결제일이 기준일인 유저다.',
              quote: 'NPU는 첫 결제일이',
              segment: 1,
              about: 'NPU',
            },
          ],
        },
      })}
    />,
  );
  const said = screen.getByRole('region', { name: '문서에서' });
  expect(said).toHaveTextContent('정의');
  expect(said).toHaveTextContent('NPU는 첫 결제일이 기준일인 유저다.');
  expect(said).toHaveTextContent('운영 정책.pdf · 2번째 조각');
});

test('how an answer was computed is said in the reader language, from its code', async () => {
  const note = {
    code: 'period.latest',
    params: { latest: 'base_dt=2026-07-29' },
    text: '기간을 지정하지 않아 최신 데이터(base_dt=2026-07-29) 기준입니다.',
  };
  const unknown = { code: 'from.a.newer.server', params: {}, text: '이 화면이 모르는 설명' };
  const asked = question({
    answer: { ...answer, engine: 'queryspec', fallthrough: [], notes: [note, unknown] },
  });
  const { rerender } = render(<AnswerCard question={asked} />);
  expect(
    screen.getByText('기간을 지정하지 않아 최신 데이터(base_dt=2026-07-29) 기준입니다.'),
  ).toBeInTheDocument();
  // A code the screen does not know is said as the note's own Korean.
  expect(screen.getByText('이 화면이 모르는 설명')).toBeInTheDocument();

  await i18n.changeLanguage('en');
  rerender(<AnswerCard question={asked} />);
  expect(
    screen.getByText('No period was given: this is the newest data (base_dt=2026-07-29).'),
  ).toBeInTheDocument();
  await i18n.changeLanguage('ko');
});

test('a question that stopped is said so in the reader language and can be asked again', async () => {
  const { default: userEvent } = await import('@testing-library/user-event');
  const asked: string[] = [];
  const stopped = question({ status: 'failed', answer: null, error: 'job.deadline_passed' });
  const { rerender } = render(<AnswerCard question={stopped} onAsk={(text) => asked.push(text)} />);
  expect(screen.getByText(/제한 시간 안에 끝나지 않아/)).toBeInTheDocument();
  expect(screen.queryByText(/job\.deadline_passed/)).not.toBeInTheDocument();

  await userEvent.click(screen.getByRole('button', { name: '다시 묻기' }));
  expect(asked).toEqual(['대상별 소요일 중앙값']);

  await i18n.changeLanguage('ja');
  rerender(
    <AnswerCard question={{ ...stopped, error: 'job.start_failed' }} onAsk={() => undefined} />,
  );
  expect(screen.getByText(/開始できませんでした/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'もう一度質問する' })).toBeInTheDocument();
  await i18n.changeLanguage('ko');
  // An error of the job's own words is said as it is; an answered question has no button.
  rerender(
    <AnswerCard question={{ ...stopped, error: '쿼리 실행 실패' }} onAsk={() => undefined} />,
  );
  expect(screen.getByText(/쿼리 실행 실패/)).toBeInTheDocument();
  rerender(<AnswerCard question={question({})} onAsk={() => undefined} />);
  expect(screen.queryByRole('button', { name: '다시 묻기' })).not.toBeInTheDocument();
});

test('a comparison not made because a result was cut says so, not that the engines differ', () => {
  const ontop = {
    status: 'answered' as const,
    sparql: '',
    sql: '',
    columns: ['값'],
    rows: [['1']],
    message: '',
    elapsed_ms: 0,
  };
  const { rerender } = render(
    <OntopStep
      question={question({ ontop: { ...ontop, same_as_answer: null, truncated: true } })}
    />,
  );
  expect(screen.getByText(/두 엔진을 비교하지 않았습니다/)).toBeInTheDocument();
  expect(screen.queryByText(/결과가 다릅니다/)).not.toBeInTheDocument();

  rerender(<OntopStep question={question({ ontop: { ...ontop, same_as_answer: false } })} />);
  expect(screen.getByText(/결과가 다릅니다/)).toBeInTheDocument();
});

const answered = (over: Partial<Answer>) =>
  question({ answer: { ...answer, engine: 'queryspec', fallthrough: [], ...over } });
const spec = (measures: Measure[]) => ({
  measures,
  dimensions: [{ table: 'db.items', column: 'grade', label: '등급', time_grain: null }],
  period: null,
  reason: '',
});

test('a share is shown as a percentage and a small figure with its digits, never as 0', () => {
  const { rerender } = render(
    <AnswerCard
      question={answered({
        spec: spec([
          { metric: null, label: '건수', divide_by: null },
          { metric: null, label: '비중', divide_by: null, derive: { op: 'share', of: 0 } },
        ]),
        columns: ['등급', '건수', '비중'],
        rows: [
          ['A', '457', '0.0457'],
          ['B', '9543', '0.9543'],
        ],
      })}
    />,
  );
  expect(screen.getByText('4.57%')).toBeInTheDocument();
  expect(screen.getByText('95.4%')).toBeInTheDocument();

  rerender(
    <AnswerCard
      question={answered({
        spec: { ...spec([{ metric: null, label: '평균', divide_by: null }]), dimensions: [] },
        columns: ['평균'],
        rows: [['0.0031']],
      })}
    />,
  );
  expect(screen.getByText('0.0031', { selector: 'strong' })).toBeInTheDocument();
});

const monthly = (groups: string[]) =>
  answered({
    spec: {
      measures: [{ metric: null, label: '건수', divide_by: null }],
      dimensions: [
        { table: 'db.items', column: 'made_at', label: '월', time_grain: 'month' },
        { table: 'db.items', column: 'grade', label: '등급', time_grain: null },
      ],
      period: null,
      reason: '',
    },
    columns: ['월', '등급', '건수'],
    rows: groups.flatMap((group, g) =>
      ['2026-01-01', '2026-02-01', '2026-03-01'].map((month, m) => [
        month,
        group,
        String((g + 1) * 10 + m),
      ]),
    ),
  });

test('a time axis with another dimension draws one line per group, never one line across groups', () => {
  const { container } = render(<AnswerCard question={monthly(['A', 'B'])} />);
  const lines = container.querySelectorAll('.answer-chart-line');
  expect(lines).toHaveLength(2);
  // Each line runs along the three months of its own group.
  lines.forEach((line) => expect(line.getAttribute('d')!.match(/[ML]/g)).toHaveLength(3));
  const legend = screen.getByRole('list', { name: '건수' });
  expect(legend).toHaveTextContent('A');
  expect(legend).toHaveTextContent('B');
});

test('four groups are four lines, as many as the chart tells apart', () => {
  const { container } = render(<AnswerCard question={monthly(['A', 'B', 'C', 'D'])} />);
  expect(container.querySelectorAll('.answer-chart-line')).toHaveLength(4);
});

test('too many groups for lines to be told apart are shown as the table', () => {
  const { container } = render(<AnswerCard question={monthly(['A', 'B', 'C', 'D', 'E'])} />);
  expect(container.querySelector('.answer-chart')).toBeNull();
  expect(screen.getByRole('table')).toBeInTheDocument();
});

const daily = (days: number, measures: string[]) =>
  answered({
    spec: {
      measures: measures.map((label) => ({ metric: null, label, divide_by: null })),
      dimensions: [{ table: 'db.items', column: 'made_at', label: '일', time_grain: 'day' }],
      period: null,
      reason: '',
    },
    columns: ['일', ...measures],
    rows: Array.from({ length: days }, (_, d) => [
      `2026-01-${String(d + 1).padStart(2, '0')}`,
      ...measures.map((_, m) => String(d * 10 + m)),
    ]),
  });

test('the table is open under a chart when it is the answer: few rows, or measures the chart does not draw', async () => {
  const { default: userEvent } = await import('@testing-library/user-event');
  const { rerender } = render(<AnswerCard question={daily(3, ['건수'])} />);
  expect(screen.getByRole('img')).toBeInTheDocument();
  expect(screen.getByRole('table')).toBeInTheDocument();
  // The toggle stays: the table folds away under the chart.
  await userEvent.click(screen.getByRole('button', { name: '표 접기' }));
  expect(screen.queryByRole('table')).not.toBeInTheDocument();

  rerender(<AnswerCard key="two" question={daily(30, ['건수', '금액'])} />);
  expect(screen.getByRole('table')).toBeInTheDocument();

  // A long series of one measure: the chart says it, the table waits behind the toggle.
  rerender(<AnswerCard key="long" question={daily(30, ['건수'])} />);
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: /표로 보기/ })).toBeInTheDocument();
});

test('one value is said as it came when nothing says it is a figure: a code keeps its zeros', () => {
  const { container, rerender } = render(
    <AnswerCard
      question={answered({ spec: null, engine: 'direct', columns: ['code'], rows: [['001']] })}
    />,
  );
  expect(container.querySelector('.answer-figure strong')?.textContent).toBe('001');
  expect(container.querySelector('.answer-figure small')).toBeNull();
  rerender(
    <AnswerCard
      question={answered({
        spec: spec([{ metric: null, label: '건수', divide_by: null }]),
        columns: ['건수'],
        rows: [['1234567']],
      })}
    />,
  );
  expect(container.querySelector('.answer-figure small')?.textContent).toBe('1,234,567');
});

/** The points a chart line passes through, as [x, y], and how many runs it is drawn in. */
const pathPoints = (d: string) => ({
  runs: (d.match(/M /g) ?? []).length,
  points: [...d.matchAll(/[ML] ([\d.]+) ([\d.]+)/g)].map((m) => [Number(m[1]), Number(m[2])]),
});

const byMonth = (values: (string | null)[]) =>
  answered({
    spec: {
      measures: [{ metric: null, label: '매출', divide_by: null }],
      dimensions: [{ table: 'db.items', column: 'day', label: '월', time_grain: 'month' }],
      period: null,
      reason: '',
    },
    columns: ['월', '매출'],
    rows: values.map((v, i) => [`2026-0${i + 1}-01`, v]),
  });

test('a month with no value is a gap in the line and its area, never a 0', () => {
  const { container } = render(<AnswerCard question={byMonth(['50', '60', null, '70', '80'])} />);
  const line = pathPoints(container.querySelector('.answer-chart-line')!.getAttribute('d')!);
  // Two runs, Jan–Feb and Apr–May, and no point at all for March.
  expect(line.runs).toBe(2);
  expect(line.points).toHaveLength(4);
  const xs = line.points.map(([x]) => x);
  const step = xs[1] - xs[0];
  expect(xs[2] - xs[1]).toBeCloseTo(2 * step);
  const area = container.querySelector('.answer-chart-area')!.getAttribute('d')!;
  expect(area.match(/Z/g)).toHaveLength(2);
});

test('a real 0 beside a gap is drawn at 0, and the gap is still no point', () => {
  const { container } = render(<AnswerCard question={byMonth(['40', '0', null, '20'])} />);
  const line = pathPoints(container.querySelector('.answer-chart-line')!.getAttribute('d')!);
  expect(line.runs).toBe(2);
  expect(line.points).toHaveLength(3);
  const [[, forty], [, zero], [, twenty]] = line.points;
  // y grows downwards: 0 is the lowest point drawn, 40 the highest, 20 half way.
  expect(zero).toBeGreaterThan(twenty);
  expect(twenty).toBeGreaterThan(forty);
  expect((zero + forty) / 2).toBeCloseTo(twenty);
  // The peak named is the highest value, never a gap.
  expect(container.querySelector('.answer-chart-value')?.textContent).toContain('40');
});

test('a line of no values at all draws no point and names no peak', () => {
  const { container } = render(<AnswerCard question={byMonth([null, null, null])} />);
  const d = container.querySelector('.answer-chart-line')?.getAttribute('d') ?? '';
  expect(pathPoints(d).points).toHaveLength(0);
  expect(container.querySelector('.answer-chart-peak')).toBeNull();
});
