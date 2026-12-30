import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { initialKnowledge, type KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';
import type { AgentTurn, DocumentPassage } from '../../lib/agentChat';
import { AnswerExplorer } from './AnswerExplorer';

const snapshot = {
  ...initialKnowledge('p'),
  version: 4,
  tables: [
    {
      id: 'db.customer',
      label: '고객',
      description: '고객 정보',
      columns: [
        { name: 'store_id', label: '매장 ID', description: '고객의 등록 매장', role: 'identifier' },
      ],
    },
  ],
} as unknown as KnowledgeSnapshot;
const question = {
  id: 'q1',
  question: '매장별 결제 건수',
  status: 'answered',
  answer: {
    question: '매장별 결제 건수',
    status: 'answered',
    knowledge_version: 4,
    engine: 'queryspec',
    spec: {
      measures: [{ metric: null, label: '결제 건수', aggregation: 'count' }],
      dimensions: [{ table: 'db.customer', column: 'store_id', label: '매장 ID' }],
      period: null,
    },
    columns: ['매장 ID', '결제 건수'],
    column_types: ['int', 'int'],
    rows: [
      ['1', '398'],
      ['2', '316'],
    ],
    sql: 'SELECT store_id, count(*) FROM payment GROUP BY store_id',
    read: {
      knowledge_version: 4,
      tables: [{ id: 'db.customer', label: '고객' }],
      joins: [],
      joins_complete: true,
      rules: [],
      filters: [],
      periods: [],
    },
    notes: [],
    message: '',
    elapsed_ms: {},
    scanned_bytes: 0,
  },
} as unknown as Question;

test('independent measures explain their own sources and drill into only the chosen measure', async () => {
  const independent = {
    ...question,
    answer: {
      ...question.answer!,
      columns: ['전체 고객사 수', '전체 사용자 수'],
      rows: [['15', '762']],
      spec: {
        ...question.answer!.spec!,
        dimensions: [],
        measures: [
          {
            metric: null,
            table: 'db.customer',
            column: 'id',
            label: '전체 고객사 수',
            aggregation: 'count_distinct',
            divide_by: null,
          },
          {
            metric: null,
            table: 'db.user',
            column: 'id',
            label: '전체 사용자 수',
            aggregation: 'count_distinct',
            divide_by: null,
          },
        ],
      },
      read: {
        ...question.answer!.read!,
        tables: [
          { id: 'db.customer', label: '고객사' },
          { id: 'db.user', label: '사용자' },
        ],
      },
    },
  };
  const knowledge = {
    ...snapshot,
    tables: [
      {
        ...snapshot.tables[0],
        id: 'db.customer',
        label: '고객사',
        columns: [{ name: 'id', label: '고객사 ID' }],
      },
      {
        ...snapshot.tables[0],
        id: 'db.user',
        label: '사용자',
        columns: [{ name: 'id', label: '사용자 ID' }],
      },
    ],
  } as KnowledgeSnapshot;
  render(<AnswerExplorer open question={independent} snapshot={knowledge} onClose={() => {}} />);
  const customer = screen.getByRole('region', { name: '전체 고객사 수' });
  const users = screen.getByRole('region', { name: '전체 사용자 수' });
  expect(within(customer).getByRole('button', { name: '고객사 · 고객사' })).toBeVisible();
  expect(customer).toHaveTextContent('고객사 ID');
  expect(within(customer).queryByText('15')).toBeNull();
  expect(within(users).getByRole('button', { name: '사용자 · 사용자' })).toBeVisible();
  expect(users).toHaveTextContent('사용자 ID');
  expect(within(users).queryByText('762')).toBeNull();
  await userEvent.click(within(users).getByRole('button', { name: '전체 사용자 수 · 762 선택' }));
  const detail = screen.getByLabelText('선택한 결과');
  expect(detail).toHaveTextContent('전체 사용자 수: 762');
  expect(detail).not.toHaveTextContent('전체 고객사 수');
  expect(within(detail).queryByText('15')).toBeNull();
});

test('the infographic connects recorded grouping to proportional results and their explanation', async () => {
  const reason = '결제 고객의 소속 매장을 기준으로 집계했습니다.';
  const { container } = render(
    <AnswerExplorer
      open
      question={{ ...question, answer: { ...question.answer!, reason_shown: reason } }}
      snapshot={snapshot}
      onClose={() => {}}
    />,
  );
  const radii = [...container.querySelectorAll('.infographic-value-area')].map((circle) =>
    Number(circle.getAttribute('r')),
  );
  expect((radii[1] / radii[0]) ** 2).toBeCloseTo(316 / 398);
  await userEvent.click(screen.getByRole('button', { name: '1 · 398 선택' }));
  await userEvent.click(screen.getByRole('button', { name: '돌아가기 · 한눈에 보기' }));
  await userEvent.click(screen.getByRole('button', { name: '고객 · 매장 ID' }));
  expect(screen.queryByLabelText('선택한 결과')).toBeNull();
  expect(screen.getByLabelText('선택한 지식')).toHaveTextContent('고객의 등록 매장');
  await userEvent.click(screen.getByRole('button', { name: '이 결과의 기준' }));
  expect(screen.getByText(reason)).toBeVisible();
});

test.each([
  [
    ['1', '398'],
    ['2', null],
  ],
  [
    ['1', '-398'],
    ['2', '316'],
  ],
])(
  'missing or negative values keep an exact presentation without area encoding (%j)',
  (...rows) => {
    const { container } = render(
      <AnswerExplorer
        open
        question={{ ...question, answer: { ...question.answer!, rows } }}
        snapshot={snapshot}
        onClose={() => {}}
      />,
    );
    expect(container.querySelector('.infographic-value-area')).toBeNull();
    expect(container.querySelectorAll('.answer-flat-value')).toHaveLength(2);
  },
);

test('the panel opens without a modal, restores focus, and supports keyboard resizing', async () => {
  const opener = document.createElement('button');
  document.body.append(opener);
  opener.focus();
  const onClose = vi.fn();
  const { rerender } = render(
    <AnswerExplorer open question={question} snapshot={snapshot} onClose={onClose} />,
  );
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.getByRole('heading', { name: question.question })).toHaveFocus();
  const resize = screen.getByRole('separator');
  resize.focus();
  await userEvent.keyboard('{End}');
  expect(resize).toHaveAttribute('aria-valuenow', resize.getAttribute('aria-valuemax'));
  await userEvent.keyboard('{Escape}');
  expect(onClose).toHaveBeenCalledOnce();
  rerender(
    <AnswerExplorer open={false} question={question} snapshot={snapshot} onClose={onClose} />,
  );
  expect(opener).toHaveFocus();
  opener.remove();
});

test('opened from a row of a table, it gives the focus back to the table', () => {
  const props = { question, snapshot, onClose: () => {} };
  render(
    <div tabIndex={0} data-testid="table">
      <table>
        <tbody>
          <tr>
            <td>12</td>
          </tr>
        </tbody>
      </table>
    </div>,
  );
  // A row takes no focus itself: the browser had put it on the table it is in.
  const pressed = { current: screen.getByRole('row') };
  const { rerender } = render(<AnswerExplorer {...props} open opener={pressed} />);
  expect(screen.getByRole('heading', { name: question.question })).toHaveFocus();
  rerender(<AnswerExplorer {...props} open={false} opener={pressed} />);
  expect(screen.getByTestId('table')).toHaveFocus();
});

test('selecting a sorted result preserves its identity and reveals its grouping definition', async () => {
  const ask = vi.fn();
  render(
    <AnswerExplorer open question={question} snapshot={snapshot} onClose={() => {}} onAsk={ask} />,
  );
  await userEvent.click(screen.getByRole('button', { name: '표로 보기' }));
  await userEvent.click(screen.getByRole('button', { name: '결제 건수로 정렬' }));
  await userEvent.click(screen.getByRole('button', { name: '결제 건수로 정렬' }));
  await userEvent.click(screen.getByRole('button', { name: '2 결과 선택' }));
  const selected = screen.getByLabelText('선택한 결과');
  expect(selected).toHaveTextContent('매장 ID: 2 · 결제 건수: 316');
  await userEvent.click(screen.getByRole('button', { name: '정의와 기준' }));
  expect(screen.getByLabelText('선택한 지식')).toHaveTextContent('고객의 등록 매장');
  await userEvent.click(screen.getByRole('button', { name: '돌아가기 · 선택한 결과' }));
  expect(ask).not.toHaveBeenCalled();
  await userEvent.click(within(selected).getByRole('button', { name: '이 결과 자세히 질문하기' }));
  expect(ask).toHaveBeenCalledWith(expect.stringContaining('매장 ID: 2 · 결제 건수: 316'));
});

test('opening another row of the same answer updates the selected result, and overview clears it', () => {
  const props = { open: true, question, snapshot, onClose: () => {} };
  const { rerender } = render(<AnswerExplorer {...props} initialRow={1} opening={1} />);
  expect(screen.getByLabelText('선택한 결과')).toHaveTextContent('매장 ID: 2 · 결제 건수: 316');
  expect(screen.getByRole('button', { name: '2 · 316 선택', hidden: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  rerender(<AnswerExplorer {...props} initialRow={0} opening={2} />);
  expect(screen.getByLabelText('선택한 결과')).toHaveTextContent('매장 ID: 1 · 결제 건수: 398');
  rerender(<AnswerExplorer {...props} opening={3} />);
  expect(screen.queryByLabelText('선택한 결과')).toBeNull();
  rerender(<AnswerExplorer {...props} initialRow={99} opening={4} />);
  expect(screen.queryByLabelText('선택한 결과')).toBeNull();
});

test('changing answers clears the selection and access withdrawal removes the panel', async () => {
  const props = { open: true, snapshot, onClose: () => {} };
  const { rerender } = render(<AnswerExplorer {...props} question={question} />);
  await userEvent.click(screen.getByRole('button', { name: '1 · 398 선택' }));
  rerender(<AnswerExplorer {...props} question={{ ...question, id: 'q2' }} />);
  expect(screen.queryByLabelText('선택한 결과')).toBeNull();
  rerender(<AnswerExplorer {...props} question={{ ...question, withheld: 'access.narrowed' }} />);
  expect(screen.queryByRole('complementary')).toBeNull();
});

test('saved document quotes remain readable when there is no recorded graph', async () => {
  const noRead = {
    ...question,
    answer: {
      ...question.answer!,
      read: null,
      spec: null,
      evidence: [
        {
          document_id: 'd1',
          document: '매장 안내',
          about: '소속 매장',
          text: '해석한 설명',
          quote: '원문 인용',
          segment: 0,
          kind: 'definition' as const,
        },
      ],
    },
  };
  render(<AnswerExplorer open question={noRead} onClose={() => {}} />);
  expect(screen.queryByRole('button', { name: /구분 기준/ })).toBeNull();
  await userEvent.click(screen.getByText('답을 뒷받침하는 문서'));
  await userEvent.click(screen.getByText('소속 매장'));
  expect(screen.getByText('원문 인용')).toBeVisible();
  expect(screen.getByText('해석한 설명')).toBeVisible();
});

test('document-only answers explore exact saved citations rather than inventing data relationships', async () => {
  const passages = ['doc-a', 'doc-b'].map((id, index) => ({
    document_id: id,
    document_name: `자료 ${index + 1}`,
    text: `저장된 원문 ${index + 1}`,
    section: '',
    path: '',
    page: null,
    segment: index,
    source_url: '',
    uri: '',
    via: 'search_documents',
  })) as DocumentPassage[];
  const doc = {
    ...question,
    status: 'chat' as const,
    answer: {
      ...question.answer!,
      status: 'chat' as const,
      message: '자료에 근거한 답변',
      rows: [],
      columns: [],
      spec: null,
      read: null,
    },
  };
  const { rerender } = render(
    <AnswerExplorer open question={doc} documentPassages={passages} onClose={() => {}} />,
  );
  expect(screen.queryByRole('table')).toBeNull();
  expect(screen.queryByText('이번 답의 연결')).toBeNull();
  expect(screen.queryByText('저장된 원문 1')).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: /자료 1/ }));
  expect(screen.getByText('저장된 원문 1')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: /자료 2/ }));
  expect(screen.getByText('저장된 원문 2')).toBeVisible();
  expect(screen.queryByText('저장된 원문 1')).toBeNull();
  rerender(<AnswerExplorer open question={doc} documentPassages={[]} onClose={() => {}} />);
  expect(screen.queryByRole('complementary')).toBeNull();
});

test('historical definitions can load while the actual result and its selection stay visible', async () => {
  const { rerender } = render(
    <AnswerExplorer open question={question} knowledgeLoading onClose={() => {}} />,
  );
  expect(screen.getByRole('status')).toHaveTextContent('답변 당시의 정의');
  await userEvent.click(screen.getByRole('button', { name: '2 · 316 선택' }));
  rerender(<AnswerExplorer open question={question} snapshot={snapshot} onClose={() => {}} />);
  expect(screen.queryByRole('status')).toBeNull();
  expect(screen.getByLabelText('선택한 결과')).toHaveTextContent('316');
  await userEvent.click(screen.getByRole('button', { name: '정의와 기준' }));
  expect(screen.getByLabelText('선택한 지식')).toHaveTextContent('고객의 등록 매장');
});

test('every observed time point can be selected with the keyboard, including between date labels', async () => {
  const timeline = {
    ...question,
    answer: {
      ...question.answer!,
      columns: ['날짜', '결제 건수'],
      column_types: ['date', 'int'],
      rows: Array.from({ length: 9 }, (_, index) => [`2026-07-0${index + 1}`, String(100 + index)]),
      spec: {
        ...question.answer!.spec!,
        dimensions: [
          { table: 'db.customer', column: 'date', label: '날짜', time_grain: 'day' as const },
        ],
      },
    },
  };
  render(<AnswerExplorer open question={timeline} snapshot={snapshot} onClose={() => {}} />);
  const intermediate = screen.getByRole('button', { name: /101 선택$/ });
  intermediate.focus();
  await userEvent.keyboard('{Enter}');
  expect(screen.getByLabelText('선택한 결과')).toHaveTextContent('101');
  expect(intermediate).toHaveAttribute('aria-pressed', 'true');
});

test('derived values show their recorded operands instead of inventing a source table', async () => {
  const calculated = {
    ...question,
    answer: {
      ...question.answer!,
      columns: ['응답 수', '전체 수', '응답 비율'],
      rows: [['10', '20', '0.5']],
      spec: {
        ...question.answer!.spec!,
        dimensions: [],
        measures: [
          { metric: null, table: 'db.customer', label: '응답 수', divide_by: null },
          { metric: null, table: 'db.customer', label: '전체 수', divide_by: null },
          {
            metric: null,
            label: '응답 비율',
            divide_by: null,
            derive: { op: 'ratio' as const, of: 0, other: 1 },
          },
        ],
      },
    },
  };
  render(<AnswerExplorer open question={calculated} snapshot={snapshot} onClose={() => {}} />);
  await userEvent.click(screen.getByText('계산된 지표'));
  const derivation = screen.getByLabelText('계산된 지표');
  expect(derivation).toHaveTextContent('응답 수 · 전체 수');
  expect(derivation).toHaveTextContent('→ 비율 →');
  expect(derivation).toHaveTextContent('응답 비율');
});

test('a figure of a formula shows each measure it is computed from once', async () => {
  const measure = (label: string) => ({
    metric: null,
    table: 'db.customer',
    label,
    divide_by: null,
  });
  const calculated = {
    ...question,
    answer: {
      ...question.answer!,
      columns: ['응답 수', '전체 수', '만점 수', '점수'],
      rows: [['10', '20', '5', '75']],
      spec: {
        ...question.answer!.spec!,
        dimensions: [],
        measures: [
          measure('응답 수'),
          measure('전체 수'),
          measure('만점 수'),
          {
            metric: null,
            label: '점수',
            divide_by: null,
            // (응답 수 + 만점 수) / 전체 수 * 100 + 0 * 응답 수
            derive: {
              op: 'formula' as const,
              of: 0,
              formula: {
                op: '+' as const,
                left: {
                  op: '*' as const,
                  left: {
                    op: '/' as const,
                    left: { op: '+' as const, left: { measure: 0 }, right: { measure: 2 } },
                    right: { measure: 1 },
                  },
                  right: { number: 100 },
                },
                right: { op: '*' as const, left: { number: 0 }, right: { measure: 0 } },
              },
            },
          },
        ],
      },
    },
  };
  render(<AnswerExplorer open question={calculated} snapshot={snapshot} onClose={() => {}} />);
  await userEvent.click(screen.getByText('계산된 지표'));
  const derivation = screen.getByLabelText('계산된 지표');
  expect(derivation).toHaveTextContent('응답 수 · 만점 수 · 전체 수');
  expect(derivation).toHaveTextContent('→ 계산식 →');
});

test('a small grouped result explains the recorded source and keeps the model one tool away', () => {
  const { container } = render(
    <AnswerExplorer open question={question} snapshot={snapshot} onClose={() => {}} />,
  );
  const graphic = container.querySelector('.answer-infographic');
  expect(graphic).toBeInTheDocument();
  expect(container.querySelector('.answer-board-viewport')).toBeNull();
  expect(
    within(graphic as HTMLElement)
      .getAllByRole('button', { name: /선택$/ })
      .map((button) => button.getAttribute('aria-label')),
  ).toEqual(['1 · 398 선택', '2 · 316 선택']);
  expect(screen.getByRole('button', { name: '표로 보기' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '모형으로 보기' })).toBeInTheDocument();
});

test('more than three values keep the board', () => {
  const many = {
    ...question,
    answer: {
      ...question.answer!,
      rows: [
        ['1', '398'],
        ['2', '316'],
        ['3', '120'],
        ['4', '90'],
      ],
    },
  } as Question;
  const { container } = render(
    <AnswerExplorer open question={many} snapshot={snapshot} onClose={() => {}} />,
  );
  expect(container.querySelector('.answer-flat')).toBeNull();
  expect(container.querySelector('.answer-board-viewport')).not.toBeNull();
});

const turn: AgentTurn = {
  id: 'turn',
  conversation_id: 'c',
  status: 'completed',
  cancel_requested: false,
  created_at: '2026-10-24T03:12:00Z',
  finished_at: '2026-10-24T03:12:06Z',
  model_id: 'claude',
  calls: [],
  question_ids: ['q1'],
  model_calls: 1,
  input_tokens: 0,
  output_tokens: 0,
  model_usd: 0,
  withheld: '',
  progress_detail: {
    type: 'progress',
    turn_id: 'turn',
    sequence: 2,
    step: 'reading_data',
    text: '',
    words: {},
    language: 'ko',
    started_at: '2026-10-24T03:12:02Z',
    finished_at: '2026-10-24T03:12:06Z',
    elapsed_ms: 4000,
    turn_elapsed_ms: 6000,
    finished: true,
    first_result_ms: null,
    total_ms: 6000,
    history: [
      {
        sequence: 1,
        step: 'understanding',
        text: '',
        words: {},
        started_at: '2026-10-24T03:12:00Z',
        finished_at: '2026-10-24T03:12:02Z',
        elapsed_ms: 2000,
      },
      {
        sequence: 2,
        step: 'reading_data',
        text: '',
        words: {},
        started_at: '2026-10-24T03:12:02Z',
        finished_at: '2026-10-24T03:12:06Z',
        elapsed_ms: 4000,
      },
    ],
  },
};

test('how the turn went heads the process tab, folded, above how the calculation was made', async () => {
  render(
    <AnswerExplorer
      open
      question={question}
      snapshot={snapshot}
      onClose={() => {}}
      progress={{ turn }}
    />,
  );
  expect(screen.queryByRole('region', { name: '진행 흐름' })).toBeNull();
  await userEvent.click(screen.getByRole('tab', { name: '이 답을 만든 과정' }));
  const progress = screen.getByRole('region', { name: '진행 흐름' });
  const toggle = within(progress).getByRole('button', { name: /진행 흐름/ });
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  expect(toggle).toHaveTextContent('2단계 · 6초');
  expect(within(progress).queryByRole('list', { name: '확인한 과정' })).toBeNull();
  expect(
    progress.compareDocumentPosition(document.querySelector('.pipeline-step')!) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  await userEvent.click(toggle);
  expect(toggle).toHaveAttribute('aria-expanded', 'true');
  const steps = within(progress).getByRole('list', { name: '확인한 과정' });
  expect(steps).toHaveTextContent('+0 ms');
  expect(steps).toHaveTextContent('데이터를 조회했습니다');
});

test('opened on how it was made, the progress fold starts open', () => {
  render(
    <AnswerExplorer
      open
      question={question}
      snapshot={snapshot}
      onClose={() => {}}
      initialTab="process"
      progress={{ turn }}
    />,
  );
  expect(screen.getByRole('button', { name: /진행 흐름/ })).toHaveAttribute(
    'aria-expanded',
    'true',
  );
  expect(screen.getByRole('list', { name: '확인한 과정' })).toBeInTheDocument();
});

test('a document answer heads its evidence with the same progress fold', async () => {
  const doc = {
    ...question,
    status: 'chat' as const,
    answer: { ...question.answer!, status: 'chat' as const, message: '자료에 근거한 답변' },
  };
  const passages = [
    {
      document_id: 'doc-a',
      document_name: '자료 1',
      text: '저장된 원문',
      section: '',
      path: '',
      page: null,
      segment: 0,
      source_url: '',
      uri: '',
      via: 'search_documents',
    },
  ] as DocumentPassage[];
  render(
    <AnswerExplorer
      open
      question={doc}
      documentPassages={passages}
      onClose={() => {}}
      progress={{ turn: { ...turn, id: 'q1' } }}
    />,
  );
  const progress = screen.getByRole('region', { name: '진행 흐름' });
  expect(progress.closest('.answer-document-evidence')).not.toBeNull();
  await userEvent.click(within(progress).getByRole('button', { name: /진행 흐름/ }));
  expect(within(progress).getByRole('list', { name: '확인한 과정' })).toBeInTheDocument();
});
