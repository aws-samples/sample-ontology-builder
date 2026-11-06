import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, test } from 'vitest';
import type { Answer, Question } from '../../lib/questions';
import { CalculationPreview } from './CalculationPreview';
import '../../i18n';

afterEach(cleanup);

function question(): Question {
  const answer: Answer = {
    question: 'Revenue',
    status: 'answered',
    engine: 'queryspec',
    sql: 'SELECT 12',
    columns: ['매출'],
    rows: [['12']],
    notes: [],
    message: '',
    clarification: null,
    knowledge_version: 1,
    elapsed_ms: {},
    scanned_bytes: 0,
    spec: {
      measures: [],
      dimensions: [{ table: 'dw.sales', column: 'region', label: '지역', time_grain: null }],
      filters: [{ table: 'dw.sales', column: 'region', op: '=', value: 'OLD' }],
      period: { start: '1999-01-01', end: '1999-01-31' },
      reason: 'An earlier request',
    },
    read: {
      knowledge_version: 1,
      tables: [{ id: 'dw.sales', label: '매출 내역' }],
      joins: [],
      joins_complete: true,
      periods: [{ table: 'dw.sales', key: 'dt', start: '2026-10-27', end: '2026-11-02', how: '' }],
      filters: [
        { table: 'dw.sales', column: 'region', column_label: '지역', op: '=', values: ['KR'] },
      ],
      rules: [
        {
          how: 'excluded',
          table: 'dw.sales',
          table_label: '매출 내역',
          column: 'test',
          column_label: '테스트 계정',
          value: 'true',
        },
      ],
      ratios: [],
    },
  };
  return {
    id: 'q',
    conversation_id: 'c',
    question: 'Revenue',
    status: 'running',
    asked_at: '2026-11-05T01:00:00Z',
    finished_at: null,
    answer: null,
    error: '',
    term_answer: null,
    knowledge_added: null,
    calculation_preview: {
      id: 'preview',
      revision: 2,
      created_at: '2026-11-05T01:00:00Z',
      observed_at: '2026-11-05T01:00:00Z',
      expires_at: '2026-11-05T01:05:00Z',
      answer,
    },
  };
}

test('preview basis shows recorded dates and conditions beside the verified result', () => {
  const { container } = render(<CalculationPreview question={question()} />);
  const basis = screen.getByLabelText('현재 계산 기준');
  expect(basis).toHaveTextContent('매출 내역 · 2026-10-27 ~ 2026-11-02');
  expect(basis).toHaveTextContent('지역 = KR');
  expect(basis).toHaveTextContent('테스트 계정 = true');
  expect(basis).not.toHaveTextContent('1999');
  expect(basis).not.toHaveTextContent('OLD');
  expect(basis).not.toHaveTextContent('dw.sales');
  expect(container.querySelector('.answer-figure strong')).toHaveTextContent('12');
});

test('fallback SQL cannot present an earlier spec as the basis of its result', () => {
  const value = question();
  const answer = value.calculation_preview!.answer;
  answer.engine = 'direct';
  answer.spec!.dimensions[0].label = '오래된 분류';
  const { container } = render(<CalculationPreview question={value} />);
  expect(container).not.toHaveTextContent('오래된 분류');
  expect(container).toHaveTextContent('2026-10-27');
});

test('missing recorded human labels never fall back to raw identifiers in the compact basis', () => {
  const value = question();
  const answer = value.calculation_preview!.answer;
  answer.spec = null;
  answer.read!.tables[0].label = '';
  answer.read!.filters[0].column_label = '';
  answer.read!.rules = [];
  render(<CalculationPreview question={value} />);
  expect(screen.queryByLabelText('현재 계산 기준')).toBeNull();
});
