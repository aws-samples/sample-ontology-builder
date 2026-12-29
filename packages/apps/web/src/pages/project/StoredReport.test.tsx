import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { answerColumns, cellText, csvCell } from '../../lib/answer-columns';
import type { Answer, Measure, Question } from '../../lib/questions';
import { ResultTable } from './ResultTable';
import { StoredReport } from './StoredReport';

function result(values: (string | null)[], measure: Partial<Measure> = {}): Answer {
  const label = measure.label ?? 'Revenue';
  return {
    question: 'Revenue by area',
    status: 'answered',
    engine: 'queryspec',
    spec: {
      dimensions: [{ table: 'sales', column: 'area', label: 'Area', time_grain: null }],
      measures: [{ metric: 'revenue', divide_by: null, label, ...measure }],
      period: null,
      reason: '',
    },
    sql: '',
    columns: ['Area', label],
    column_types: ['bigint', 'decimal(38,8)'],
    column_schema: { version: 1, columns: [{ role: 'dimension' }, { role: 'measure' }] },
    rows: values.map((v, i) => [String(30000 + i), v]),
    notes: [],
    message: '',
    clarification: null,
    knowledge_version: 1,
    elapsed_ms: {},
    scanned_bytes: 0,
  };
}

function rows(answer: Answer) {
  const question: Question = {
    id: 'revenue',
    conversation_id: 'report',
    question: answer.question,
    asked_at: '2026-01-01T00:00:00Z',
    finished_at: '2026-01-01T00:00:02Z',
    status: 'answered',
    answer,
    error: '',
    term_answer: null,
    knowledge_added: null,
  };
  const { container } = render(<StoredReport results={[question]} />);
  return Array.from(container.querySelectorAll('tbody tr'), (row) =>
    Array.from(row.querySelectorAll('td'), (cell) => cell.textContent),
  );
}

describe('stored report table precision', () => {
  it('uses only the decimal places present in each measure, preserving numeric keys and exact amounts', () => {
    const answer = result(['9007199254740993.01', '-200000.3', '0', null]);
    answer.columns.push('Length');
    answer.column_schema!.columns.push({ role: 'measure' });
    answer.column_types!.push('decimal(20,8)');
    answer.spec!.measures.unshift({ metric: 'length', label: 'Length', divide_by: null });
    answer.rows.forEach((row, i) => row.push(['0.000007', '3.50', '0', '-0.2'][i]));
    expect(rows(answer)).toEqual([
      ['30000', '9,007,199,254,740,993.01', '0.000007'],
      ['30001', '-200,000.30', '3.500000'],
      ['30002', '0.00', '0.000000'],
      ['30003', '-', '-0.200000'],
    ]);
  });

  it('keeps the scale of trailing zeroes in the returned strings without changing the desk, source or CSV', () => {
    const answer = result(['1.20', '2.3']);
    const original = structuredClone(answer);
    expect(rows(answer).map((r) => r[1])).toEqual(['1.20', '2.30']);
    expect(answer).toEqual(original);
    const formats = answerColumns(answer);
    expect(answer.rows.map((row) => csvCell(row[1], formats[1]))).toEqual(['1.20', '2.3']);
    const { container } = render(
      <ResultTable answer={answer} className="desk" formats={formats} full grown />,
    );
    expect(
      Array.from(container.querySelectorAll('tbody td:last-child'), (c) => c.textContent),
    ).toEqual(['1.2', '2.3']);
  });

  it('respects explicitly requested precision, including zero', () => {
    expect(rows(result(['2.1', '1.513'], { decimals: 0 })).map((r) => r[1])).toEqual(['2', '2']);
    expect(rows(result(['2', '1.5'], { decimals: 3 })).map((r) => r[1])).toEqual([
      '2.000',
      '1.500',
    ]);
  });

  it('leaves every cell in the column alone when its scale, unit or role is not established', () => {
    const legacy = result(['2.1', '3.02']);
    legacy.column_schema = null;
    const unknown = result(['2.1', '3.02']);
    unknown.column_schema!.columns[1].role = 'unknown';
    const label = result(['2.1', '3.02']);
    label.spec!.measures[0].label = 'Other';
    const text = result(['2.1', '3.02']);
    text.column_types![1] = 'varchar';
    const currency = result(['2.1', '3.021']);
    currency.column_readings = ['', 'usd'];
    const percent = result(['0.012', '0.03599']);
    percent.column_readings = ['', 'percent'];
    for (const answer of [
      legacy,
      unknown,
      label,
      text,
      currency,
      percent,
      result(['0.12', '1.2'], { label: 'Share (%)' }),
      result(['1.1', '2.301'], { divide_by: 'days' }),
      result(['1', '2.1234567']),
      result(['2.1', '3.02', '1.2e8']),
      result(['2.1', '3.02', '001']),
    ]) {
      const format = answerColumns(answer)[1];
      expect(rows(answer).map((r) => r[1])).toEqual(
        answer.rows.map((r) => cellText(r[1], format, true)),
      );
    }
  });
});
