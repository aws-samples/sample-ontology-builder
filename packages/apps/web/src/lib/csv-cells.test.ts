import { expect, test } from 'vitest';
import cases from '../../../../core/tests/csv_cells.json';
import { csvCell, engineNumber, TEXT } from './answer-columns';

/**
 * A cut answer's whole file is written by the server (core/query/csv_cells.py), the rows on the
 * screen here: one list of cases holds the two to the same cells, so that the file goes on as the
 * screen's own CSV began.
 */
test.each(cases)(
  '$value of a $type is written as the server writes it',
  ({ value, type, cell }) => {
    expect(csvCell(value, { ...TEXT, numeric: engineNumber(type) })).toBe(cell);
  },
);
