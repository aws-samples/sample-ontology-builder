import { act, render } from '@testing-library/react';
import { expect, test } from 'vitest';
import i18n from '../../i18n';
import { answerColumns } from '../../lib/answer-columns';
import type { Answer } from '../../lib/questions';
import { ResultTable } from './ResultTable';

const answer = {
  question: '매장별 평점과 주문 수',
  status: 'answered',
  engine: 'direct',
  spec: null,
  sql: `SELECT s.name AS "매장", s.store_id AS "매장 번호", s.rating AS "평점", COUNT(*) AS "주문 수"
    FROM stores s JOIN orders o ON o.store_id = s.store_id GROUP BY 1, 2, 3`,
  columns: ['매장', '매장 번호', '평점', '주문 수'],
  column_types: ['varchar', 'bigint', 'double', 'bigint'],
  rows: [
    ['강남', '10042', '4.25', '1250'],
    ['서초', '7', '4.5', '98'],
    ['송파', '10044', '4', '1001'],
    ['성수', '10045', null, '3'],
  ],
} as unknown as Answer;

const cells = (container: HTMLElement, column: number) =>
  [...container.querySelectorAll<HTMLTableCellElement>('tbody tr')].map(
    (row) => row.querySelectorAll('td')[column],
  );

test.each([true, false])(
  'numbers SQL worked out stand to the right with their points in line, and every cell keeps its letters (full: %s)',
  (full) => {
    const { container } = render(
      <ResultTable
        answer={answer}
        className=""
        formats={answerColumns(answer)}
        grown
        full={full}
      />,
    );
    const heads = [...container.querySelectorAll<HTMLElement>('thead th')];
    expect(heads.map((head) => head.dataset.amount ?? '')).toEqual(['', '', 'true', 'true']);
    expect(cells(container, 1).map((cell) => cell.dataset.amount)).toEqual(
      Array(4).fill(undefined),
    );
    // What is missing after the last digit is left as room, never written.
    expect(cells(container, 2).map((cell) => cell.dataset.lacks ?? '')).toEqual([
      '',
      '0',
      '.00',
      '',
    ]);
    expect(cells(container, 3).every((cell) => cell.dataset.lacks === undefined)).toBe(true);
    expect(
      [...container.querySelectorAll('tbody tr')].map((row) =>
        [...row.querySelectorAll('td')].map((cell) => cell.textContent),
      ),
    ).toEqual(answer.rows.map((row) => row.map((value) => value ?? '-')));
  },
);

test('a measure in short words of its own leaves the numbers beside it in line, in any language', async () => {
  const measured = {
    ...answer,
    engine: 'queryspec',
    columns: ['매장', '매출'],
    column_types: ['varchar', 'double'],
    spec: {
      measures: [{ metric: null, label: '매출', divide_by: null }],
      dimensions: [{ table: 'stores', column: 'name', label: '매장', time_grain: null }],
      period: null,
      reason: '',
    },
    rows: [
      ['강남', '410000000'],
      ['서초', '120.5'],
      ['송파', '7'],
    ],
  } as unknown as Answer;
  const formats = answerColumns(measured);
  const { container } = render(
    <ResultTable answer={measured} className="" formats={formats} full={false} grown />,
  );
  const [first, second, third] = cells(container, 1);
  expect(first).toHaveTextContent('4.1억');
  expect(first).toHaveAttribute('title', '410,000,000');
  expect([first, second, third].map((cell) => cell.dataset.lacks ?? '')).toEqual(['', '', '.0']);
  expect(third).toHaveTextContent(/^7$/);
  const language = i18n.language;
  await act(() => i18n.changeLanguage('en'));
  expect(cells(container, 1)[0]).toHaveTextContent('410M');
  await act(() => i18n.changeLanguage(language));
});
