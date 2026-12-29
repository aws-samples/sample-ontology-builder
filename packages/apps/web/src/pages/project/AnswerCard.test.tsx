import { OntopStep } from './AnswerProcess';
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { answerColumns } from '../../lib/answer-columns';
import { answerTrend } from '../../lib/answer-trend';
import { trendGeometry } from '../../lib/trend';
import type { Answer, Measure, Question } from '../../lib/questions';
import i18n from '../../i18n';
import { AnswerCard, inCard, scriptOf } from './AnswerCard';
import { AnswerExplorer } from './AnswerExplorer';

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

const noDataNote: Answer['notes'][number] = {
  code: 'period.no_data',
  params: { start: '2026-10-01', end: '2026-10-31', newest: '2014-05-30' },
  text: '요청 기간(2026-10-01~2026-10-31)에는 데이터가 없습니다. 최신 데이터는 2014-05-30까지입니다.',
};
const noDataBeforeNote: Answer['notes'][number] = {
  code: 'period.no_data_before',
  params: { start: '2026-10-01', end: '2026-10-31', earliest: '2026-11-01' },
  text: '요청 기간(2026-10-01~2026-10-31)에는 데이터가 없습니다. 데이터는 2026-11-01부터 있습니다.',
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

test('an unsupported time expression lets the person edit and explicitly submit a new question', async () => {
  const ask = vi.fn();
  render(
    <AnswerCard
      question={question({
        question: '동네의 2025년 시세',
        status: 'not_answerable',
        answer: {
          ...answer,
          status: 'not_answerable',
          rows: [],
          refusal: { code: 'plan.unplanned', params: { field: 'time_sense' } },
        },
      })}
      onAsk={ask}
    />,
  );
  const editor = screen.getByRole('textbox', { name: '기간과 집계 기준을 정해 다시 질문하기' });
  expect(editor).toHaveValue('동네의 2025년 시세');
  expect(screen.getByRole('button', { name: '수정한 질문으로 다시 묻기' })).toBeDisabled();
  await userEvent.clear(editor);
  await userEvent.type(editor, '동네의 2025년 평균 거래가');
  expect(ask).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole('button', { name: '수정한 질문으로 다시 묻기' }));
  expect(ask).toHaveBeenCalledExactlyOnceWith('동네의 2025년 평균 거래가');
});

test('term review stays folded until opened and proposes the selected meaning', async () => {
  const user = userEvent.setup();
  const onRemember = vi.fn();
  const onDiscuss = vi.fn();
  const q = question({
    answer: {
      ...answer,
      spec: {
        measures: [],
        dimensions: [],
        period: null,
        reason: '',
        assumed_terms: [
          { term: '기타', meaning: '주요 국가 이외의 국가', refers: [] },
          { term: '국가', meaning: '가입 국가', refers: [] },
        ],
      },
    },
  });
  const { rerender } = render(
    <AnswerCard question={q} canReply onRemember={onRemember} onDiscuss={onDiscuss} />,
  );
  expect(screen.getByText('가입 국가', { exact: false })).not.toBeVisible();
  const terms = screen.getByRole('button', { name: '용어 해석 확인 · 2개' });
  // One compact item of the answer's secondary row, which says what it opens.
  expect(terms).toHaveAttribute('aria-expanded', 'false');
  expect(
    within(screen.getByRole('group', { name: '답변 정보' })).getByRole('button', {
      name: '용어 해석 확인 · 2개',
    }),
  ).toBe(terms);
  await user.click(terms);
  expect(terms).toHaveAttribute('aria-expanded', 'true');
  const propose = screen.getAllByRole('button', { name: '맞아요, 지식으로 제안' });
  await user.click(propose[1]);
  expect(onRemember).toHaveBeenCalledExactlyOnceWith(1);
  rerender(
    <AnswerCard
      question={{ ...q, remembered: [1] }}
      canReply
      onRemember={onRemember}
      onDiscuss={onDiscuss}
    />,
  );
  expect(screen.getByText('지식 제안됨')).toBeVisible();
  expect(screen.getAllByRole('button', { name: '맞아요, 지식으로 제안' })).toHaveLength(1);
  await user.click(screen.getByRole('button', { name: '다르게 봐야 해요' }));
  expect(onDiscuss).toHaveBeenCalledWith("'기타'은(는) 이렇게 봐야 해요: ");
  await user.click(screen.getByRole('button', { name: '용어 해석 확인 · 2개' }));
  expect(screen.getByText('지식 제안됨')).not.toBeVisible();
});

test('an answer the model wrote the SQL for says so, and a running question says which path it tries', () => {
  const { rerender } = render(<AnswerCard question={question({})} />);
  expect(screen.getByText(/모델이 직접 작성한 SQL로 계산했어요/)).toBeInTheDocument();

  rerender(<AnswerCard question={question({ status: 'running', stage: 'ontop', answer: null })} />);
  expect(screen.getByRole('status', { name: '생각 중' })).toBeInTheDocument();
});

test('an internal calculation keeps its result without pretending the person asked again', () => {
  const { container } = render(<AnswerCard question={question({})} embedded />);
  expect(container.querySelector('.qa-question')).toBeNull();
  expect(container.querySelector('.answer-figure strong')).toHaveTextContent('1');
});

const unconfirmedEmpty =
  '조회 결과를 확정하지 못했습니다. 이 결과만으로 기록이 없다고 판단할 수 없습니다.';
const confirmedEmpty = '선택한 조회 범위에서 일치하는 기록이 없습니다.';

test('an empty retained result with a current SQL doubt cannot claim no matching records', () => {
  const held: Answer = {
    ...answer,
    engine: undefined,
    sql: '  SELECT 1  ',
    rows: [],
    fallthrough: [
      {
        engine: 'queryspec',
        kind: 'doubted',
        sql: 'SELECT 1',
        reason: 'A required population was not retained.',
      },
      { engine: 'direct', kind: 'failed', reason: 'No alternative result.' },
    ],
  };
  const { container } = render(
    <AnswerCard question={question({ answer: held })} onOpenDesk={() => {}} />,
  );
  expect(screen.getByText(unconfirmedEmpty)).toBeVisible();
  expect(screen.queryByText(confirmedEmpty)).toBeNull();
  expect(container.querySelector('.answer-empty')).toHaveAttribute('data-quality', 'unconfirmed');
  expect(screen.getByRole('button', { name: '자세히 보기' })).toBeInTheDocument();
  expect(held.status).toBe('answered');
});

test('an ordinary empty result names only the selected query scope', () => {
  const { container } = render(
    <AnswerCard question={question({ answer: { ...answer, rows: [], fallthrough: [] } })} />,
  );
  expect(screen.getByText(confirmedEmpty)).toBeVisible();
  expect(screen.queryByText(unconfirmedEmpty)).toBeNull();
  expect(container.querySelector('.answer-empty')).not.toHaveAttribute('data-quality');
});

test('a scalar zero remains a visible result instead of an empty-result message', () => {
  const { container } = render(
    <AnswerCard question={question({ answer: { ...answer, rows: [['0']], fallthrough: [] } })} />,
  );
  expect(container.querySelector('.answer-figure strong')).toHaveTextContent('0');
  expect(screen.queryByText(confirmedEmpty)).toBeNull();
  expect(screen.queryByText(unconfirmedEmpty)).toBeNull();
});

test.each([
  { name: 'another engine', engine: 'direct' as const, sql: 'SELECT 1' },
  { name: 'an earlier SQL statement', engine: 'queryspec' as const, sql: 'SELECT 2' },
])('a doubt about $name does not mark the returned empty result unconfirmed', ({ engine, sql }) => {
  const { container } = render(
    <AnswerCard
      question={question({
        answer: {
          ...answer,
          engine,
          sql,
          rows: [],
          fallthrough: [
            {
              engine: 'queryspec',
              kind: 'doubted',
              sql: 'SELECT 1',
              reason: 'The earlier query differed.',
            },
          ],
        },
      })}
    />,
  );
  expect(screen.getByText(confirmedEmpty)).toBeVisible();
  expect(screen.queryByText(unconfirmedEmpty)).toBeNull();
  expect(container.querySelector('.answer-empty')).not.toHaveAttribute('data-quality');
});

test('a successful retry note alone does not make an empty result unconfirmed', () => {
  render(
    <AnswerCard
      question={question({
        answer: {
          ...answer,
          rows: [],
          fallthrough: [],
          notes: [
            { code: 'answer.retried_doubted', params: {}, text: 'The earlier query was retried.' },
          ],
        },
      })}
    />,
  );
  expect(screen.getByText(confirmedEmpty)).toBeVisible();
  expect(screen.queryByText(unconfirmedEmpty)).toBeNull();
});

test('an unresolved-empty refusal keeps the unconfirmed explanation after status changes', () => {
  render(
    <AnswerCard
      question={question({
        status: 'not_answerable',
        answer: {
          ...answer,
          status: 'not_answerable',
          rows: [],
          refusal: { code: 'review.unresolved_empty' },
          fallthrough: [],
          notes: [noDataNote],
        },
      })}
    />,
  );
  expect(screen.getByText(unconfirmedEmpty)).toBeVisible();
  expect(screen.queryByText(confirmedEmpty)).toBeNull();
  expect(screen.queryByText(noDataNote.text)).toBeNull();
});

test('a current empty-result doubt takes priority over a no-data period note', () => {
  const { container } = render(
    <AnswerCard
      question={question({
        answer: {
          ...answer,
          engine: 'queryspec',
          rows: [],
          fallthrough: [
            {
              engine: 'queryspec',
              kind: 'doubted',
              sql: answer.sql,
              reason: 'The query does not retain the requested population.',
            },
          ],
          notes: [
            {
              code: 'period.no_data',
              params: { start: '2026-10-10', end: '2026-10-10', newest: '2026-07-29' },
              text: '요청한 날짜의 데이터가 아직 없습니다.',
            },
          ],
        },
      })}
    />,
  );
  expect(screen.getByText(unconfirmedEmpty)).toBeVisible();
  expect(screen.queryByText(confirmedEmpty)).toBeNull();
  expect(container.querySelector('.answer-availability')).toBeNull();
  expect(container.querySelector('.answer-figure strong')).toBeNull();
});

test('a zero over unloaded days is shown as unavailable data, with its evidence still accessible', () => {
  const { container } = render(
    <AnswerCard
      question={question({
        answer: {
          ...answer,
          rows: [['0']],
          notes: [
            {
              code: 'period.no_data',
              params: { start: '2026-10-10', end: '2026-10-10', newest: '2026-07-29' },
              text: '요청한 날짜의 데이터가 아직 없습니다.',
            },
          ],
        },
      })}
      onOpenDesk={() => {}}
    />,
  );
  expect(container.querySelector('.answer-availability')).toHaveTextContent('2026-07-29');
  expect(container.querySelector('.answer-figure strong')).toBeNull();
  expect(screen.getByRole('button', { name: '자세히 보기' })).toBeInTheDocument();
});

test.each(
  [
    {
      note: noDataNote,
      en: 'There is no data for 2026-10-01–2026-10-31. The newest data is from 2014-05-30.',
      ja: '指定期間（2026-10-01〜2026-10-31）のデータはありません。最新データは2014-05-30までです。',
    },
    {
      note: noDataBeforeNote,
      en: 'There is no data for 2026-10-01–2026-10-31. The data begins on 2026-11-01.',
      ja: '指定期間（2026-10-01〜2026-10-31）のデータはありません。データは2026-11-01からです。',
    },
  ].flatMap((said) => [
    { ...said, refused: false },
    { ...said, refused: true },
  ]),
)(
  '$note.code (refused: $refused) follows the reader language, but execution failures remain errors',
  async ({ note, en, ja, refused }) => {
    const missing: Answer = {
      ...answer,
      status: 'not_answerable',
      rows: [],
      notes: [note],
      fallthrough: [],
      // Refused coded as every refusal is since 2026-12-08, by the note's own code and
      // values (core/query/answer.py); an answer stored before carries the note alone.
      ...(refused && { refusal: { code: note.code, params: note.params } }),
    };
    const { container, rerender } = render(
      <AnswerCard
        question={question({
          status: 'not_answerable',
          answer: missing,
          error: note.text,
        })}
      />,
    );
    try {
      for (const [language, expected] of [
        ['ko', note.text],
        ['en', en],
        ['ja', ja],
        ['ko', note.text],
      ]) {
        await act(() => i18n.changeLanguage(language));
        expect(container.querySelector('.answer-availability')).toHaveTextContent(expected);
        expect(container.querySelector('.answer-problem')).toBeNull();
        expect(container.querySelector('.answer-figure strong')).toBeNull();
      }
      rerender(
        <AnswerCard
          question={question({
            status: 'failed',
            answer: { ...missing, status: 'failed', refusal: null },
            error: 'Query timed out',
          })}
        />,
      );
      expect(container.querySelector('.answer-problem')).toHaveTextContent('Query timed out');
      expect(container.querySelector('.answer-availability')).toBeNull();
    } finally {
      await act(() => i18n.changeLanguage('ko'));
    }
  },
);

test.each<{
  note: Answer['notes'][number];
  status: 'not_answerable' | 'failed';
  en: string;
  ja: string;
}>([
  {
    note: {
      code: 'cost.estimate',
      params: { size: '12.5GB', limit: '10GB' },
      text: '이 질문은 실행 전에 약 12.5GB를 읽는 것으로 재어져 한도(10GB)를 넘습니다. 기간을 좁히거나 조건을 더해 다시 물어 주세요.',
    },
    status: 'not_answerable',
    en: 'Measured before running, this question would read about 12.5GB, over the 10GB limit. Ask again with a narrower period or another condition.',
    ja: '実行前の見積もりでは約 12.5GB を読み、上限（10GB）を超えます。期間を狭めるか条件を加えて聞き直してください。',
  },
  {
    note: {
      code: 'cost.estimate_fits',
      params: { size: '12.5GB', limit: '10GB', n: 7 },
      text: '이 질문은 실행 전에 약 12.5GB를 읽는 것으로 재어져 한도(10GB)를 넘습니다. 기간을 7일로 좁히면 한도 안에 듭니다.',
    },
    status: 'not_answerable',
    en: 'Measured before running, this question would read about 12.5GB, over the 10GB limit. A period of 7 days fits.',
    ja: '実行前の見積もりでは約 12.5GB を読み、上限（10GB）を超えます。期間を 7 日に狭めれば上限内に収まります。',
  },
  {
    note: {
      code: 'cost.cap',
      params: { start: '2026-10-01', end: '2026-10-31', spent: '10.1GB' },
      text: '2026-10-01~2026-10-31을(를) 읽다가 스캔 상한에 닿아 멈췄습니다(10.1GB 읽음). 기간을 좁히거나 조건을 더해 다시 물어 주세요.',
    },
    status: 'not_answerable',
    en: 'Stopped at the scan limit reading 2026-10-01–2026-10-31 (10.1GB read). Ask again with a narrower period or another condition.',
    ja: '2026-10-01~2026-10-31を読む途中でスキャン上限に達して止まりました（10.1GB 読込）。期間を狭めるか条件を加えて聞き直してください。',
  },
  {
    note: {
      code: 'cost.cap_whole',
      params: { spent: '10.1GB' },
      text: '기간 없이 읽다가 스캔 상한에 닿아 멈췄습니다(10.1GB 읽음). 기간을 정하거나 조건을 더해 다시 물어 주세요.',
    },
    status: 'not_answerable',
    en: 'Stopped at the scan limit reading with no period (10.1GB read). Ask again with a period or another condition.',
    ja: '期間なしで読む途中でスキャン上限に達して止まりました（10.1GB 読込）。期間を決めるか条件を加えて聞き直してください。',
  },
  {
    note: {
      code: 'source.unreachable',
      params: { reason: 'AccessDenied: 원본 역할' },
      text: '데이터 원본에 접속하지 못해 질문을 실행하지 못했습니다. AccessDenied: 원본 역할',
    },
    status: 'failed',
    en: 'Could not reach the data source, so the question was not run. AccessDenied: 원본 역할',
    ja: 'データソースに接続できなかったため、質問を実行できませんでした。AccessDenied: 원본 역할',
  },
])(
  '$note.code localizes the saved failure and path without rewriting diagnostics',
  async ({ note, status, en, ja }) => {
    const original = question({
      status,
      error: note.text,
      answer: {
        ...answer,
        status,
        rows: [],
        notes: [note],
        fallthrough: [
          { engine: 'queryspec', kind: 'failed', reason: note.text },
          { engine: 'direct', kind: 'failed', reason: 'Driver detail: 원본 역할' },
        ],
      },
    });
    const { container, rerender } = render(<AnswerCard question={original} />);
    try {
      for (const [language, expected] of [
        ['en', en],
        ['ja', ja],
        ['ko', note.text],
      ]) {
        await act(() => i18n.changeLanguage(language));
        expect(container.querySelector('.answer-problem')).toHaveTextContent(expected);
        expect(container.querySelector('.answer-fallthrough')).toHaveTextContent(expected);
        expect(container.querySelector('.answer-fallthrough')).toHaveTextContent(
          'Driver detail: 원본 역할',
        );
      }
      // A diagnostic merely containing the note can add information: retain it verbatim.
      const additional = `${note.text} Extra detail from the source.`;
      await act(() => i18n.changeLanguage('en'));
      rerender(<AnswerCard question={{ ...original, error: additional }} />);
      expect(container.querySelector('.answer-problem')).toHaveTextContent(additional);
    } finally {
      await act(() => i18n.changeLanguage('ko'));
    }
  },
);

test.each<{
  code: string;
  params: Record<string, string>;
  text: string;
  en: string;
  ja: string;
}>([
  {
    code: 'column.unknown',
    params: { table: 'dw.orders', column: '주문번호' },
    text: 'dw.orders에 없는 컬럼 주문번호',
    en: 'Column 주문번호 does not exist in dw.orders.',
    ja: 'dw.ordersに列주문번호はありません。',
  },
  {
    code: 'date.form_unknown',
    params: { column: 'dw.orders.ordered_at', use: 'time_key' },
    text: 'dw.orders.ordered_at의 날짜 형식을 몰라 time_key(으)로 읽을 수 없습니다.',
    en: 'The date format of dw.orders.ordered_at is unknown, so it cannot be read as time_key.',
    ja: 'dw.orders.ordered_atの日付形式が不明なため、time_keyとして読み取れません。',
  },
  {
    code: 'across.sources',
    params: { tables: 'db_a.orders, db_b.members' },
    text: '서로 다른 소스의 테이블(db_a.orders, db_b.members)은 한 질문에서 함께 계산하지 않습니다.',
    en: 'Tables from different sources (db_a.orders, db_b.members) cannot be calculated together in one question.',
    ja: '異なるソースのテーブル(db_a.orders, db_b.members)を一つの質問でまとめて計算することはできません。',
  },
])(
  '$code localizes only the current refusal and matching path',
  async ({ code, params, text, en, ja }) => {
    const original = question({
      status: 'not_answerable',
      error: text,
      answer: {
        ...answer,
        status: 'not_answerable',
        message: text,
        refusal: { code, params },
        fallthrough: [
          { engine: 'queryspec', kind: 'compile', code, reason: text },
          { engine: 'ontop', kind: 'compile', code: 'other.reason', reason: text },
          { engine: 'direct', kind: 'compile', code, reason: 'Earlier diagnostic: 원본 값' },
        ],
      },
    });
    const { container, rerender } = render(<AnswerCard question={original} />);
    try {
      for (const [language, expected] of [
        ['en', en],
        ['ja', ja],
      ]) {
        await act(() => i18n.changeLanguage(language));
        expect(container.querySelector('.answer-problem')).toHaveTextContent(expected);
        const paths = container.querySelectorAll('.answer-fallthrough li');
        expect(paths[0]).toHaveTextContent(expected);
        expect(paths[1]).toHaveTextContent(text);
        expect(paths[2]).toHaveTextContent('Earlier diagnostic: 원본 값');
      }
      // Older or malformed metadata must keep the diagnostic, never empty placeholders.
      for (const refusal of [
        { code, params: {} },
        { code: 'future.reason', params },
      ]) {
        rerender(
          <AnswerCard question={{ ...original, answer: { ...original.answer!, refusal } }} />,
        );
        expect(container.querySelector('.answer-problem')).toHaveTextContent(text);
        expect(container.querySelector('.answer-problem')).not.toHaveTextContent('{{');
      }
    } finally {
      await act(() => i18n.changeLanguage('ko'));
    }
  },
);

test('a running question keeps one thinking indicator across all execution stages', () => {
  const running = (over: Partial<Question>) =>
    question({ status: 'running', answer: null, stage: 'queryspec', ...over });
  // Before the path is known it may be a greeting: only that it is read, no path, no steps.
  const { rerender } = render(<AnswerCard question={running({ step: 'interpret' })} />);
  expect(screen.getByRole('status')).toHaveAttribute('aria-label', '생각 중');
  expect(screen.queryByText('QuerySpec')).not.toBeInTheDocument();
  rerender(<AnswerCard question={running({ stage: '', step: '' })} />);
  expect(screen.getByRole('status')).toHaveAttribute('aria-label', '생각 중');
  expect(screen.queryByText('QuerySpec')).not.toBeInTheDocument();

  rerender(<AnswerCard question={running({ step: 'query' })} />);
  expect(screen.getByRole('status')).toHaveAttribute('aria-label', '생각 중');

  rerender(<AnswerCard question={running({ step: 'retry' })} />);
  expect(screen.getByRole('status')).toHaveAttribute('aria-label', '생각 중');

  rerender(<AnswerCard question={running({ step: 'review' })} />);
  expect(screen.getByRole('status')).toHaveAttribute('aria-label', '생각 중');

  // A later path reads and runs in one step; its review is said as the review.
  rerender(<AnswerCard question={running({ stage: 'direct', step: '' })} />);
  expect(screen.getByRole('status')).toHaveAttribute('aria-label', '생각 중');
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

test("the plan's own mistake is said as an internal error, kept, in the reader's language", async () => {
  // The server's words were once a reason of another question's ("a count per period
  // bucket"); the code says what happened, whatever the words.
  const crashed = question({
    status: 'not_answerable',
    error:
      '이 계산은 지금 만들 수 없습니다. 기간 버킷마다 세는 계산이라 다른 방식으로 답하지 않습니다.',
    answer: {
      ...answer,
      status: 'not_answerable',
      engine: 'queryspec',
      fallthrough: [],
      refusal: { code: 'plan.crash', params: {} },
      notes: [noDataNote],
    },
  });
  const { rerender } = render(<AnswerCard question={crashed} />);
  expect(
    screen.getByText('이 질문을 계산하는 중 내부 오류가 났습니다. 오류는 기록되었습니다.'),
  ).toBeInTheDocument();
  expect(screen.queryByText(/버킷/)).not.toBeInTheDocument();
  expect(screen.queryByText(noDataNote.text)).toBeNull();
  await i18n.changeLanguage('en');
  rerender(<AnswerCard question={crashed} />);
  expect(
    screen.getByText(
      'An internal error occurred while computing this question. It has been recorded.',
    ),
  ).toBeInTheDocument();
  await i18n.changeLanguage('ja');
  rerender(<AnswerCard question={crashed} />);
  expect(
    screen.getByText('この質問の計算中に内部エラーが発生しました。エラーは記録されています。'),
  ).toBeInTheDocument();
  await i18n.changeLanguage('ko');
});

test('a reply to a greeting is said as prose, not a card, and its suggestions ask', async () => {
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
  expect(screen.getByText('안녕하세요').closest('.qa-answer')).not.toHaveClass('qa-card');
  expect(screen.queryByText(/답하지 못했습니다|답할 수 없/)).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '지난달 매출' }));
  expect(asked).toEqual(['지난달 매출']);
});

const chat = (message: string): Partial<Question> => ({
  status: 'chat',
  answer: { ...answer, status: 'chat', engine: 'queryspec', fallthrough: [], message },
});

test('only a reply carrying data is a card; one on its way is not', () => {
  expect(inCard(question({}))).toBe(true);
  for (const status of [
    'running',
    'chat',
    'needs_clarification',
    'clarified',
    'not_answerable',
    'failed',
  ]) {
    expect(inCard(question({ status: status as Question['status'] }))).toBe(false);
  }
  // Answered with nothing to show is words too.
  expect(inCard(question({ answer: null }))).toBe(false);
});

test('a reply seen arriving comes in word by word; one already there does not', () => {
  const words = '안녕하세요! 무엇을 도와드릴까요? 매출을 물어보세요.';
  const { container, rerender } = render(
    <AnswerCard question={question({ status: 'running', answer: null })} />,
  );
  expect(container.querySelector('.qa-answer')).not.toHaveClass('qa-card');
  rerender(<AnswerCard question={question(chat(words))} />);
  const reply = container.querySelector('.qa-answer')!;
  expect(reply).not.toHaveClass('qa-card');
  expect(reply).toHaveAttribute('data-arrived');
  // All of it in the page at once, for a screen reader; only its drawing is staggered.
  expect(reply.querySelector('.answer-chat p')).toHaveTextContent(words);
  const groups = [...reply.querySelectorAll<HTMLElement>('.reveal-word')].map((w) =>
    Number(w.style.getPropertyValue('--group')),
  );
  expect(groups).toEqual([0, 1, 1, 2, 2]);

  // The same reply opened from the conversation's history is simply there.
  const history = render(<AnswerCard question={question(chat(words))} />);
  const opened = history.container.querySelector('.qa-answer')!;
  expect(opened).not.toHaveAttribute('data-arrived');
  expect(opened.querySelector('.reveal-word')).toBeNull();
  expect(opened.querySelector('.answer-chat p')).toHaveTextContent(words);
});

test('an answer with data seen arriving takes its card as it comes; on its way there is none', () => {
  const { container, rerender } = render(
    <AnswerCard question={question({ status: 'running', answer: null })} />,
  );
  const reply = container.querySelector('.qa-answer')!;
  expect(reply).not.toHaveClass('qa-card');
  expect(reply.querySelector('.question-progress .thinking-indicator')).not.toBeNull();
  rerender(<AnswerCard question={question({})} />);
  expect(container.querySelector('.qa-answer')).toBe(reply);
  expect(reply).toHaveClass('qa-card');
  expect(reply).toHaveAttribute('data-arrived');
  expect(reply.querySelector('.question-progress')).toBeNull();
});

async function openEvidence(count = 1) {
  const label = i18n.t('answer.documentsSay', { ns: 'project' });
  const trigger = within(
    screen.getByRole('group', { name: i18n.t('answer.information', { ns: 'project' }) }),
  ).getByRole('button', { name: `${label} ${count}` });
  expect(trigger).toHaveAttribute('aria-haspopup', 'dialog');
  await userEvent.click(trigger);
  return screen.getByRole('dialog', { name: label });
}

test('the answer keeps the documents behind one action and opens the quote with its source', async () => {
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
  expect(screen.queryByText('NPU는 첫 결제일이')).not.toBeInTheDocument();
  const said = await openEvidence();
  expect(said).toHaveAccessibleName('문서 근거');
  expect(said).toHaveTextContent('정의');
  expect(said).toHaveTextContent('NPU는 첫 결제일이 기준일인 유저다.');
  expect(said).toHaveTextContent('운영 정책.pdf · 2번째 조각');
  await userEvent.click(within(said).getByRole('button', { name: '닫기' }));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.queryByText('NPU는 첫 결제일이')).not.toBeInTheDocument();
});

test('one passage of a document is one card, its words tagged by what they are, its quote once', async () => {
  const quote = '대여 건수: 대여(rental) 기록의 수입니다. 기간은 대여일(rental_date)로 나눕니다.';
  const passage = {
    document_id: 'd1',
    document: 'DVD 대여점 운영 지표 정의서.docx',
    quote,
    segment: 3,
    about: '대여 건수',
  };
  render(
    <AnswerCard
      question={question({
        answer: {
          ...answer,
          engine: 'queryspec',
          fallthrough: [],
          evidence: [
            {
              ...passage,
              kind: 'definition',
              text: '대여 건수는 대여(rental) 기록의 수이며, 기간은 대여일(rental_date) 기준으로 나눈다.',
            },
            {
              ...passage,
              kind: 'metric',
              text: '대여 건수는 대여(rental) 기록의 수이며, 기간은 대여일(rental_date)로 나눈다.',
            },
          ],
        },
      })}
    />,
  );
  const said = await openEvidence();
  const cards = said.querySelectorAll('li.answer-document');
  expect(cards).toHaveLength(1);
  expect(
    [...cards[0].querySelectorAll('.answer-documents-kind')].map((k) => k.textContent),
  ).toEqual(['정의', '지표']);
  expect(said.querySelectorAll('blockquote')).toHaveLength(1);
  // The analysis' two near-same explanations are one, folded under the quote (its script).
  expect(said.querySelectorAll('details.answer-document-explanation')).toHaveLength(1);
  expect(said).toHaveTextContent('DVD 대여점 운영 지표 정의서.docx · 4번째 조각');
});

test('a short formula has a readable preview and keeps its exact source and competing rule', async () => {
  const quote = 'R = \\frac{\\text{total}}{\\text{Max}(1, \\frac{\\text{hours}}{24})}';
  const evidence = [
    quote,
    'W = \\text{R} \\times (\\text{units} + 1)',
    'W = \\text{R} \\times (\\text{units} - 1)',
    'T = \\frac{1}{\\sqrt{\\text{duration}}}',
    'B = \\frac{9 + 3}{\\text{days} - 1}',
  ].map((text) => ({
    document_id: 'd',
    document: 'metrics.txt',
    kind: 'metric' as const,
    segment: 0,
    about: text[0],
    text,
    quote: text,
  }));
  render(<AnswerCard question={question({ answer: { ...answer, evidence } })} />);
  const said = await openEvidence(5);
  expect(within(said).getByText('R = (total ÷ Max(1, (hours ÷ 24)))')).toBeVisible();
  expect(within(said).getByText('W = R × (units + 1)')).toBeVisible();
  expect(within(said).getByText('W = R × (units - 1)')).toBeVisible();
  expect(within(said).getByText(evidence[3].quote)).toBeVisible();
  expect(within(said).getByText('B = ((9 + 3) ÷ (days - 1))')).toBeVisible();
  const source = within(said).getByText(quote);
  expect(source).not.toBeVisible();
  await userEvent.click(within(said).getAllByText('문서 인용문')[0]);
  expect(source).toBeVisible();
});

test("an explanation in the quote's script is folded under it, one in another is shown", async () => {
  expect(scriptOf('대여 건수: 대여(rental) 기록의 수입니다.')).toBe('hangul');
  expect(scriptOf('An **active vendor** has orders.')).toBe('latin');
  render(
    <AnswerCard
      question={question({
        answer: {
          ...answer,
          engine: 'queryspec',
          fallthrough: [],
          evidence: [
            {
              document_id: 'd',
              document: 'policy.html',
              kind: 'definition',
              text: '최근 6개월 이내 주문이 있는 활성 공급업체.',
              quote: 'An **active vendor** has orders.',
              segment: 5,
              about: 'active vendor',
            },
          ],
        },
      })}
    />,
  );
  const said = await openEvidence();
  expect(within(said).getByText('최근 6개월 이내 주문이 있는 활성 공급업체.')).toBeVisible();
  expect(said.querySelector('details')).toBeNull();
});

test("a document's evidence reads its text prepared with the analysis in the reader's language", async () => {
  const evidence = {
    document_id: 'd1',
    document: '운영 정책.pdf',
    kind: 'definition' as const,
    text: 'NPU는 첫 결제일이 기준일인 유저다.',
    quote: 'NPU는 첫 결제일이',
    segment: 1,
    about: 'NPU',
    texts: { en: 'An NPU is a user whose first payment day is the reference day.' },
  };
  render(
    <AnswerCard
      question={question({
        answer: { ...answer, engine: 'queryspec', fallthrough: [], evidence: [evidence] },
      })}
    />,
  );
  try {
    await act(() => i18n.changeLanguage('en'));
    const said = await openEvidence();
    expect(said).toHaveAccessibleName('Document evidence');
    expect(said).toHaveTextContent(evidence.texts.en);
    // The quote stays the document's own words.
    expect(said).toHaveTextContent(evidence.quote);
    await act(() => i18n.changeLanguage('ja'));
    expect(said).toHaveAccessibleName('文書の根拠');
    expect(said).toHaveTextContent(evidence.quote);
    await act(() => i18n.changeLanguage('ko'));
    expect(said).toHaveAccessibleName('문서 근거');
    expect(said).toHaveTextContent(evidence.text);
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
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
  const { default: userEvent } = await import('@testing-library/user-event');
  // Out of the answer's way: a button that says how many, opening them.
  const toggle = screen.getByRole('button', { name: '해석 노트 2, 확인할 점 1' });
  expect(screen.queryByText(/기간을 지정하지 않아/)).toBeNull();
  await userEvent.click(toggle);
  // In a window of their own: the thread does not grow for them.
  const sheet = screen.getByRole('dialog', { name: '이 답을 어떻게 읽고 셌는지' });
  expect(sheet.querySelector('[data-family="time"]')).toHaveTextContent(/기간을 지정하지 않아/);
  expect(sheet).toHaveTextContent(
    '기간을 지정하지 않아 최신 데이터(base_dt=2026-07-29) 기준입니다.',
  );
  // A code the screen does not know is said as the note's own Korean.
  expect(screen.getByText('이 화면이 모르는 설명')).toBeInTheDocument();

  await i18n.changeLanguage('en');
  rerender(<AnswerCard question={asked} />);
  expect(sheet).toHaveTextContent(
    'No period was given: this is the newest data (base_dt=2026-07-29).',
  );
  await i18n.changeLanguage('ko');
});

test('answer tools stay compact while the evidence window keeps the processing details', async () => {
  const { default: userEvent } = await import('@testing-library/user-event');
  const opened: string[] = [];
  const asked = question({
    answer: {
      ...answer,
      elapsed_ms: { intent: 4800, query: 900 },
      scanned_bytes: 27 * 1024,
      notes: [{ code: 'text.reading', params: {}, text: '오류 이벤트를 세었습니다.' }],
    },
  });
  const { unmount } = render(
    <AnswerCard
      question={asked}
      onOpenDesk={() => opened.push('details')}
      onDiscuss={() => opened.push('discuss')}
    />,
  );
  const information = within(screen.getByRole('group', { name: '답변 정보' }));
  // One row: the way into the explorer first, then the notes as a compact item.
  expect(
    information
      .getAllByRole('button')
      .map((button) => button.getAttribute('aria-label') ?? button.textContent),
  ).toEqual(['자세히 보기', '해석 노트 1']);
  expect(information.getByRole('button', { name: '해석 노트 1' })).toBeVisible();
  // The explorer shows the version beside the answer; the card says it to a screen reader.
  expect(information.getByText('지식 v3')).toHaveClass('visually-hidden');
  expect(screen.queryByText('4.8초')).not.toBeInTheDocument();

  // Details open in the answer explorer, the card's one way to them.
  await userEvent.click(information.getByRole('button', { name: '자세히 보기' }));
  const tools = within(screen.getByRole('group', { name: '답변 도구' }));
  await userEvent.click(tools.getByRole('button', { name: 'Knoria AI' }));
  expect(opened).toEqual(['details', 'discuss']);
  unmount();

  // With no explorer to open, the version is said on the card itself.
  render(<AnswerCard question={asked} />);
  expect(screen.getByText('지식 v3')).toHaveClass('answer-context-version');
  expect(screen.queryByRole('button', { name: '자세히 보기' })).toBeNull();
  cleanup();

  // There, how it was made keeps the processing details.
  render(<AnswerExplorer open initialTab="process" question={asked} onClose={() => {}} />);
  const evidence = within(screen.getByRole('tabpanel'));
  expect(evidence.getByText('해석 시간')).toBeVisible();
  expect(evidence.getByText('4.8초')).toBeVisible();
  expect(evidence.getByText('조회 시간')).toBeVisible();
  expect(evidence.getByText('0.9초')).toBeVisible();
  expect(evidence.getByText('27 KB')).toBeVisible();
});

test.each([
  [{ intent: 4800, query: 900 }, '1행 · 0.9초 · 27 KB 읽음'],
  // An answer kept from before its time was measured: nothing stands where the time would.
  [{}, '1행 · 27 KB 읽음'],
])('the run is one line of what is known of it', (elapsed_ms, line) => {
  const asked = question({
    answer: {
      ...answer,
      engine: 'queryspec',
      fallthrough: [],
      spec: { measures: [], dimensions: [], period: null, reason: '', assumed_terms: [] },
      elapsed_ms,
      scanned_bytes: 27 * 1024,
    },
  });
  render(<AnswerExplorer open initialTab="process" question={asked} onClose={() => {}} />);
  const panel = screen.getByRole('tabpanel');
  expect(panel.querySelector('.pipeline-run')).toHaveTextContent(line);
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

/** What the chart is given for an answer: its times and one series per group. */
const trendOf = (question: Question) => {
  const answer = question.answer!;
  const formats = answerColumns(answer);
  return answerTrend(
    answer,
    formats,
    formats.findIndex((f) => f.kind === 'measure'),
  );
};

test('a time axis with another dimension draws one line per group, never one line across groups', () => {
  const two = monthly(['A', 'B']);
  // Each line runs along the three months of its own group, with its own values.
  expect(trendOf(two)).toEqual({
    xs: ['2026년 1월', '2026년 2월', '2026년 3월'],
    series: [
      { name: 'A', values: [10, 11, 12] },
      { name: 'B', values: [20, 21, 22] },
    ],
  });
  render(<AnswerCard question={two} />);
  expect(screen.getByRole('group', { name: '건수 추이' })).toBeInTheDocument();
  const legend = screen.getByRole('list', { name: /건수의 계열/ });
  expect(
    within(legend)
      .getAllByRole('button')
      .map((b) => b.textContent),
  ).toEqual(['A', 'B']);
});

test('four groups are four lines, as many as the chart tells apart', () => {
  expect(trendOf(monthly(['A', 'B', 'C', 'D']))!.series).toHaveLength(4);
  render(<AnswerCard question={monthly(['A', 'B', 'C', 'D'])} />);
  expect(
    within(screen.getByRole('list', { name: /건수의 계열/ })).getAllByRole('button'),
  ).toHaveLength(4);
});

test('too many groups for lines to be told apart are shown as the table', () => {
  expect(trendOf(monthly(['A', 'B', 'C', 'D', 'E']))).toBeNull();
  render(<AnswerCard question={monthly(['A', 'B', 'C', 'D', 'E'])} />);
  expect(screen.queryByRole('group', { name: /추이/ })).toBeNull();
  expect(screen.getByRole('table')).toBeInTheDocument();
});

test('a series is hidden and shown from its legend, the last one shown staying', async () => {
  const { default: userEvent } = await import('@testing-library/user-event');
  render(<AnswerCard question={monthly(['A', 'B'])} />);
  const [a, b] = within(screen.getByRole('list', { name: /건수의 계열/ })).getAllByRole('button');
  expect(a).toHaveAttribute('aria-pressed', 'true');
  await userEvent.click(a);
  expect(a).toHaveAttribute('aria-pressed', 'false');
  // B is the only one shown: it cannot be hidden too.
  expect(b).toBeDisabled();
  await userEvent.click(a);
  expect(b).toBeEnabled();
});

test('the chart is read from the keyboard: the arrows move through time and say each value', async () => {
  const { default: userEvent } = await import('@testing-library/user-event');
  render(<AnswerCard question={monthly(['A', 'B'])} />);
  const chart = screen.getByRole('group', { name: '건수 추이' });
  expect(chart).toHaveAccessibleDescription(/방향키/);
  chart.focus();
  await userEvent.keyboard('{ArrowRight}');
  expect(screen.getByText('2026년 1월: A 10, B 20')).toBeInTheDocument();
  await userEvent.keyboard('{End}');
  expect(screen.getByText('2026년 3월: A 12, B 22')).toBeInTheDocument();
  await userEvent.keyboard('{ArrowLeft}');
  expect(screen.getByText('2026년 2월: A 11, B 21')).toBeInTheDocument();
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
  expect(screen.getByRole('group', { name: '건수 추이' })).toBeInTheDocument();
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

test('a figure repeats its full digits only when its main display is abbreviated', () => {
  const numeric = (rows: string[][], columns = ['건수']) =>
    answered({
      spec: spec(columns.map((label) => ({ metric: null, label, divide_by: null }))),
      columns,
      column_types: columns.map(() => 'bigint'),
      rows,
    });
  const { container, rerender } = render(<AnswerCard question={numeric([['43349']])} />);
  expect(container.querySelector('.answer-figure strong')).toHaveTextContent('43,349');
  expect(container.querySelector('.answer-figure small')).toBeNull();
  rerender(<AnswerCard question={numeric([['43349', '12']], ['통화 수', '고객 수'])} />);
  expect(
    [...container.querySelectorAll('.answer-figure strong')].map((node) => node.textContent),
  ).toEqual(['43,349', '12']);
  expect(container.querySelectorAll('.answer-figure small')).toHaveLength(0);
  rerender(<AnswerCard question={numeric([['1234567']])} />);
  expect(container.querySelector('.answer-figure small')).toHaveTextContent('1,234,567');
});

const byMonth = (values: (string | null)[], decimals?: number) =>
  answered({
    spec: {
      measures: [{ metric: null, label: '매출', divide_by: null, decimals }],
      dimensions: [{ table: 'db.items', column: 'day', label: '월', time_grain: 'month' }],
      period: null,
      reason: '',
    },
    columns: ['월', '매출'],
    rows: values.map((v, i) => [`2026-0${i + 1}-01`, v]),
  });

/** Where the chart puts a series of one measure by month, in a 640 by 232 box. */
const placed = (values: (string | null)[]) => {
  const trend = trendOf(byMonth(values))!;
  return trendGeometry(
    trend.series.map((line) => line.values),
    trend.xs.length,
    { width: 640, height: 232, left: 52, right: 24, top: 18, bottom: 30 },
  );
};

test('a month with no value is a gap in the line and its area, never a 0', () => {
  const { runs, x } = placed(['50', '60', null, '70', '80']);
  // Two runs, Jan–Feb and Apr–May, and no point at all for March.
  expect(runs[0].map((run) => run.map((p) => p.i))).toEqual([
    [0, 1],
    [3, 4],
  ]);
  expect(runs[0].flat().some((p) => p.x === x(2))).toBe(false);
  render(<AnswerCard question={byMonth(['50', '60', null, '70', '80'])} />);
  screen.getByRole('group', { name: '매출 추이' }).focus();
});

test('a real 0 beside a gap is drawn at 0, and the gap is still no point', () => {
  const { runs, y } = placed(['40', '0', null, '20']);
  expect(runs[0].map((run) => run.map((p) => p.value))).toEqual([[40, 0], [20]]);
  const [[forty, zero], [twenty]] = runs[0];
  // y grows downwards: 0 sits on the baseline, 20 half way to 40.
  expect(zero.y).toBe(y(0));
  expect(zero.y).toBeGreaterThan(twenty.y);
  expect(twenty.y).toBeGreaterThan(forty.y);
  expect((zero.y + forty.y) / 2).toBeCloseTo(twenty.y);
});

test('a line of no values at all draws no point and names no peak', () => {
  expect(placed([null, null, null]).runs[0]).toEqual([]);
  render(<AnswerCard question={byMonth([null, null, null])} />);
  expect(screen.queryByText(/최고/)).toBeNull();
});

test('the peak named is the highest value, never a gap', () => {
  render(<AnswerCard question={byMonth(['40', null, '90', '20'])} />);
  expect(screen.getByText('최고 90')).toBeInTheDocument();
});

test('requested decimals apply to the peak, tooltip and live readout, but not axis ticks', async () => {
  const user = userEvent.setup();
  const values = ['64.34', '78.472', '38.612'];
  const { container, rerender } = render(<AnswerCard question={byMonth(values)} />);
  const ticks = () => [...container.querySelectorAll('.trend-tick-y')].map((t) => t.textContent);
  const original = ticks();
  expect(original.length).toBeGreaterThan(0);
  expect(screen.getByText('최고 78.472')).toBeInTheDocument();

  rerender(<AnswerCard question={byMonth(values, 3)} />);
  expect(ticks()).toEqual(original);
  expect(screen.getByText('최고 78.472')).toBeInTheDocument();
  screen.getByRole('group', { name: '매출 추이' }).focus();
  await user.keyboard('{Home}');
  expect(container.querySelector('.trend-tooltip-row strong')).toHaveTextContent(/^64\.340$/);
  expect(container.querySelector('.trend [aria-live="polite"]')).toHaveTextContent('매출 64.340');

  rerender(<AnswerCard question={byMonth(values, 0)} />);
  expect(screen.getByText('최고 78')).toBeInTheDocument();
  expect(container.querySelector('.trend-tooltip-row strong')).toHaveTextContent(/^64$/);
  expect(container.querySelector('.trend [aria-live="polite"]')).toHaveTextContent(/매출 64$/);
});

test('measures displayed together do not imply a shared scale or a part–whole relationship', () => {
  const figures = question({
    answer: {
      ...answer,
      spec: {
        measures: [
          { metric: null, label: '표준 AU', divide_by: null },
          { metric: null, label: '사업 AU', divide_by: null },
        ],
        dimensions: [],
        period: null,
        reason: '',
      },
      columns: ['표준 AU', '사업 AU'],
      column_types: ['bigint', 'bigint'],
      rows: [['306899', '245634']],
    },
  });
  const { container } = render(<AnswerCard question={figures} />);
  expect(screen.queryByRole('table')).toBeNull();
  expect(screen.getByText('표준 AU')).toBeInTheDocument();
  expect(screen.getByText('306,899')).toBeInTheDocument();
  expect(container.querySelector('.answer-figure-scale')).toBeNull();
  expect(container.querySelector('.answer-figures-relation')).toBeNull();
  expect(screen.queryByText('사업 AU = 표준 AU의 80%')).toBeNull();
});

test('a table of two keys and three figures keeps its names whole, each figure with its share under it', () => {
  render(
    <AnswerCard
      question={answered({
        spec: {
          measures: ['전', '후', '차이'].map((label) => ({ metric: null, label, divide_by: null })),
          dimensions: [
            { table: 'db.items', column: 'code', label: '코드', time_grain: null },
            { table: 'db.items', column: 'name', label: '이름', time_grain: null },
          ],
          period: null,
          reason: '',
        },
        columns: ['코드', '이름', '전', '후', '차이'],
        rows: [
          ['AA', '가나다라', '0', '1520000', '1520000'],
          ['BB', '마바사', '0', '76000', '76000'],
        ],
      })}
    />,
  );
  // No column is held to a width: the names are not squeezed to a letter a line.
  const cells = within(screen.getByRole('table')).getAllByRole('cell');
  expect(cells.every((c) => !c.getAttribute('style'))).toBe(true);
  expect(screen.getByText('가나다라')).toBeInTheDocument();
  // A short figure with every digit on hover; a share under each figure where its column
  // has any (none in a column of zeros).
  const [, , zero, after] = cells;
  expect(after).toHaveTextContent('152만');
  expect(after).toHaveAttribute('title', '1,520,000');
  expect(zero).not.toHaveAttribute('title');
  const shares = [...document.querySelectorAll<HTMLElement>('.result-bar')].map((b) =>
    b.style.getPropertyValue('--share'),
  );
  expect(shares).toEqual(['1.0000', '1.0000', '0.0500', '0.0500']);
});

test('a hidden condition does not imply a change to the reader’s permissions', () => {
  render(<AnswerCard question={question({ answer: null, withheld: 'access.condition' })} />);
  expect(screen.getByText(/계산에 쓰인 조건/)).toBeInTheDocument();
  expect(screen.queryByText(/데이터 범위가 바뀌어/)).not.toBeInTheDocument();
});

test('an answer withheld from its reader is the question and why, in the reader language', async () => {
  const withheld = question({ answer: null, withheld: 'access.narrowed' });
  const { rerender, container } = render(
    <AnswerCard question={withheld} onDiscuss={() => undefined} onAsk={() => undefined} />,
  );
  expect(screen.getByText('대상별 소요일 중앙값')).toBeInTheDocument();
  expect(screen.getByText(/볼 수 있는 데이터 범위가 바뀌어/)).toBeInTheDocument();
  // Said as it is, not as a failure: nothing to ask again, nothing to discuss, no card.
  expect(screen.queryByText(/답을 만들지 못했습니다/)).not.toBeInTheDocument();
  expect(screen.queryByRole('button')).not.toBeInTheDocument();
  expect(container.querySelector('.qa-card')).toBeNull();

  await i18n.changeLanguage('en');
  rerender(<AnswerCard question={withheld} />);
  expect(screen.getByText(/The data you may see changed/)).toBeInTheDocument();
  await i18n.changeLanguage('ja');
  rerender(<AnswerCard question={{ ...withheld, withheld: 'access.unknown_later' }} />);
  expect(screen.getByText('この回答は現在表示できません。')).toBeInTheDocument();
  await i18n.changeLanguage('ko');
});

test('a saved agent failure and its retry action switch languages without changing the question', async () => {
  const prompt = 'How many active vendors do we have?';
  const stopped = question({
    question: prompt,
    status: 'failed',
    answer: null,
    error: '에이전트 실행을 완료하지 못했습니다.',
  });
  const asked: string[] = [];
  await i18n.changeLanguage('ja');
  try {
    render(<AnswerCard question={stopped} onAsk={(text) => asked.push(text)} />);
    expect(
      screen.getByText('回答を作成できませんでした。エージェントの実行を完了できませんでした。'),
    ).toBeInTheDocument();
    expect(screen.queryByText(/에이전트 실행/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'もう一度質問する' })).toBeInTheDocument();
    await act(() => i18n.changeLanguage('en'));
    expect(screen.getByText(/The agent could not complete its run/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: i18n.t('project:answer.askAgain') }));
    expect(asked).toEqual([prompt]);
    await act(() => i18n.changeLanguage('ko'));
    expect(screen.getByText(/에이전트 실행을 완료하지 못했습니다/)).toBeInTheDocument();
    expect(stopped.error).toBe('에이전트 실행을 완료하지 못했습니다.');
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});

test('an explanation with no source quote remains visible instead of leaving empty evidence', async () => {
  await i18n.changeLanguage('en');
  try {
    render(
      <AnswerCard
        question={question({
          answer: {
            ...answer,
            evidence: [
              {
                document_id: 'd',
                document: 'policy.pdf',
                kind: 'rule',
                text: '구매 금액은 세금을 제외합니다.',
                quote: '',
                segment: 0,
                about: '',
              },
            ],
          },
        })}
      />,
    );
    const region = await openEvidence();
    expect(within(region).getByText('Analysis explanation · Korean')).toBeVisible();
    expect(within(region).getByText('구매 금액은 세금을 제외합니다.')).toBeVisible();
    expect(region.querySelector('blockquote')).toBeNull();
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});

test("an earlier attempt a later path's SQL contradicts is shown by its neutral word", async () => {
  // On Chinook: the QuerySpec's "60,000으로 나누기 계산은 표현할 수
  // 없습니다" beside an answer whose SQL divides by 60,000.
  const contradicted = '60,000으로 나누기 계산은 이 스펙의 필드로 표현할 수 없습니다.';
  render(
    <AnswerExplorer
      open
      initialTab="process"
      onClose={() => {}}
      question={question({
        answer: {
          ...answer,
          engine: 'ontop',
          fallthrough: [
            {
              engine: 'queryspec',
              kind: 'shape',
              reason: contradicted,
              shown: {
                code: 'fallthrough.other_path',
                params: {},
                text: '구조화 질의로는 이 계산을 표현하지 못해 다른 경로로 계산했습니다.',
              },
            },
          ],
        },
      })}
    />,
  );
  expect(
    screen.getByText('구조화 질의로는 이 계산을 표현하지 못해 다른 경로로 계산했습니다.'),
  ).toBeInTheDocument();
  expect(screen.queryByText(contradicted)).toBeNull();
});

test('the process opens with readable interpretation and result while exact SQL and identifiers stay expandable', async () => {
  const sql = "SELECT count(*) FROM events WHERE happened_at >= DATE '2026-09-01'";
  render(
    <AnswerExplorer
      open
      initialTab="process"
      onClose={() => {}}
      question={question({
        answer: {
          ...answer,
          engine: 'queryspec',
          fallthrough: [],
          sql,
          elapsed_ms: { intent: 7400, query: 1300 },
          scanned_bytes: 299,
          spec: {
            measures: [
              {
                metric: 'metric_internal_long_id',
                label: '마케팅 수신 동의 기록 수',
                divide_by: null,
              },
            ],
            dimensions: [],
            period: { start: '2026-09-01', end: '2026-09-30' },
            reason: '요청한 기간의 기록을 셉니다.',
          },
        },
      })}
    />,
  );
  const dialog = screen.getByRole('tabpanel');
  const stages = dialog.querySelectorAll('.process-step');
  expect(stages[0]).toHaveAttribute('open');
  expect(stages[1]).not.toHaveAttribute('open');
  expect(stages[2]).not.toHaveAttribute('open');
  expect(stages[3]).toHaveAttribute('open');
  expect(within(dialog).getByText('해석한 기간')).toBeVisible();
  expect(within(dialog).getByText('2026-09-01 ~ 2026-09-30')).toBeVisible();
  await userEvent.click(within(dialog).getByText('조회 SQL', { exact: true }));
  await waitFor(() => expect(stages[2]).toHaveAttribute('open'));
  expect(stages[2]).toHaveTextContent('2026-09-01');
  await userEvent.click(within(dialog).getByText('조회 기준', { exact: true }));
  expect(within(dialog).getByLabelText('QuerySpec JSON')).toHaveTextContent(
    'metric_internal_long_id',
  );
});

test('a newly refused unconfirmed result keeps every technical attempt behind its details', async () => {
  render(
    <AnswerCard
      question={question({
        status: 'not_answerable',
        answer: {
          ...answer,
          status: 'not_answerable',
          engine: 'queryspec',
          rows: [],
          refusal: { code: 'review.unresolved_empty' },
          fallthrough: [
            {
              engine: 'queryspec',
              kind: 'doubted',
              sql: answer.sql,
              reason: 'Different population was read.',
            },
            { engine: 'direct', kind: 'empty', reason: 'No alternative rows were returned.' },
          ],
        },
      })}
    />,
  );
  expect(
    screen.getByText(
      '조회 결과를 확정하지 못했습니다. 이 결과만으로 기록이 없다고 판단할 수 없습니다.',
    ),
  ).toBeVisible();
  expect(screen.getByText('No alternative rows were returned.')).not.toBeVisible();
  await userEvent.click(screen.getByText('검토 사유와 근거 보기'));
  expect(screen.getByText('No alternative rows were returned.')).toBeVisible();
});

test.each(['records.source_required', 'records.population_unverified'])(
  '%s explains the unconfirmed record scope without exposing internal plan fields',
  (code) => {
    const q = question({
      status: 'not_answerable',
      error: 'Set records_from.table and use LEFT JOIN or EXISTS.',
      answer: {
        ...answer,
        status: 'not_answerable',
        rows: [],
        refusal: { code },
        notes: [noDataNote],
      },
    });
    render(<AnswerCard question={q} />);
    expect(
      screen.getByText(
        '요청한 기록 범위를 유지하는 조회를 확정하지 못했습니다. 이 결과만으로 기록 유무를 판단할 수 없습니다.',
      ),
    ).toBeVisible();
    expect(screen.queryByText(/records_from/)).toBeNull();
    expect(screen.queryByText('선택한 조회 범위에서 일치하는 기록이 없습니다.')).toBeNull();
    expect(screen.queryByText(noDataNote.text)).toBeNull();
  },
);

test("the card's reason is left out only when the prose under it already says it", () => {
  const reason = '2023년 6월에 접수된 결제를 매장 ID별로 셌습니다.';
  const asked = question({ answer: { ...answer, reason_shown: reason } });
  const { rerender } = render(<AnswerCard question={asked} />);
  expect(screen.getByText(reason)).toBeInTheDocument();
  rerender(
    <AnswerCard
      question={asked}
      proseBelow={`2023년 6월에 접수된 결제를 **매장 ID별로** 셌습니다. 매장 1은 2,311건입니다.`}
    />,
  );
  expect(screen.queryByText(reason)).toBeNull();
  // Said differently, it is the card's own and stays.
  rerender(
    <AnswerCard question={asked} proseBelow="6월 결제를 매장마다 셌고, 매장 1은 2,311건입니다." />,
  );
  expect(screen.getByText(reason)).toBeInTheDocument();
});

test('an explained grouped result keeps its labeled table when full details can be opened', async () => {
  const user = (await import('@testing-library/user-event')).default;
  const onOpenDesk = vi.fn();
  const reason = '결제 고객의 소속 매장을 기준으로 집계했습니다.';
  const asked = answered({
    columns: ['매장 ID', '결제 건수'],
    column_types: ['int', 'int'],
    rows: [
      ['1', '398'],
      ['2', '316'],
    ],
    spec: {
      measures: [{ metric: null, label: '결제 건수', aggregation: 'count', divide_by: null }],
      dimensions: [
        { table: 'db.customer', column: 'store_id', label: '매장 ID', time_grain: null },
      ],
      period: null,
      reason: '',
    },
    reason_shown: reason,
  });
  const { rerender } = render(
    <AnswerCard question={asked} proseBelow="매장별 집계 결과입니다." onOpenDesk={onOpenDesk} />,
  );
  const table = within(screen.getByRole('table'));
  expect(table.getByRole('columnheader', { name: '매장 ID' })).toBeVisible();
  expect(table.getByRole('columnheader', { name: '결제 건수' })).toBeVisible();
  expect(table.getAllByRole('row').map((row) => row.textContent)).toEqual([
    '매장 ID결제 건수',
    '1398',
    '2316',
  ]);
  expect(screen.queryByText(reason)).toBeNull();
  await user.click(table.getByText('316'));
  expect(onOpenDesk).toHaveBeenCalledExactlyOnceWith(1);
  onOpenDesk.mockClear();
  await user.click(table.getByRole('button', { name: '1 결과 선택' }));
  expect(onOpenDesk).toHaveBeenCalledExactlyOnceWith(0);
  onOpenDesk.mockClear();
  await user.click(screen.getByRole('button', { name: /자세히 보기/ }));
  expect(onOpenDesk).toHaveBeenCalledExactlyOnceWith();
  rerender(<AnswerCard question={asked} proseBelow="매장별 집계 결과입니다." />);
  expect(screen.getByRole('table')).toBeVisible();
  expect(screen.getByText(reason)).toBeVisible();
});
