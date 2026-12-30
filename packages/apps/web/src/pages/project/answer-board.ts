import { answerColumns, cellText, figure, mostlyFilled } from '../../lib/answer-columns';
import { besideColumn } from '../../lib/answer-values';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer } from '../../lib/questions';
import { recountNote } from './CalculationAvailability';

export type BoardValue = {
  id: string;
  row: number;
  column: number;
  label: string;
  value: string;
  exact: string;
  number: number | null;
  detail: string;
  time?: number;
};

/** Shared heights require explicit compatible units, never merely numeric values. */
function comparableMeasures(answer: Answer, snapshot?: KnowledgeSnapshot): boolean {
  const units = (answer.spec?.measures ?? []).map((measure) => {
    if (measure.derive || measure.divide_by) return undefined;
    const metric = snapshot?.metrics.find((m) => m.id === measure.metric);
    if (metric?.divide_by) return undefined;
    const aggregation = metric?.aggregation ?? measure.aggregation;
    if (!aggregation) return undefined;
    if (['count', 'count_distinct'].includes(aggregation)) return 'count';
    const table = metric?.table ?? measure.table;
    const column = metric?.target_column ?? measure.column;
    const unit = snapshot?.tables
      .find((source) => source.id === table)
      ?.columns.find((field) => field.name === column)?.unit;
    return unit ? `unit:${unit}` : undefined;
  });
  return units.length > 1 && units.every((unit) => unit && unit === units[0]);
}

/** Values, labels, and scales come only from output roles and actual returned cells. */
export function boardValues(answer: Answer, snapshot?: KnowledgeSnapshot, pickedColumn?: number) {
  const formats = answerColumns(answer, snapshot);
  const roles =
    answer.column_schema?.version === 1 &&
    answer.column_schema.columns.length === answer.columns.length
      ? answer.column_schema.columns
      : undefined;
  const measured = formats.flatMap((format, index) =>
    (roles ? roles[index].role === 'measure' : format.kind === 'measure') && format.numeric
      ? [index]
      : [],
  );
  // Names that are mostly missing name nothing: the next column tells the rows apart.
  const unnamed = (index: number) =>
    besideColumn(answer, index) !== null && !mostlyFilled(answer, index);
  const labels = formats.flatMap((_, index) =>
    measured.includes(index) || unnamed(index) ? [] : [index],
  );
  const metric = measured.includes(pickedColumn ?? -1) ? pickedColumn! : measured[0];
  const single = answer.rows.length === 1 && measured.length > 1 && labels.length === 0;
  const formatted = (row: number, column: number, full = false) => {
    let value = answer.rows[row][column] ?? null;
    if (formats[column]?.kind === 'time' && value) {
      value = value.slice(0, 10);
      if (!/^\d{4}(-\d{2}(-\d{2})?)?$/.test(value)) return answer.rows[row][column]!;
    }
    return cellText(
      value,
      measured.includes(column) ? { ...formats[column], kind: 'measure' } : formats[column],
      full,
    );
  };
  const timeColumn =
    labels.length === 1 && formats[labels[0]].kind === 'time' ? labels[0] : undefined;
  const timeOf = (row: number) => {
    if (timeColumn == null) return undefined;
    const raw = answer.rows[row][timeColumn] ?? '';
    const date = /^\d{4}-\d{2}-\d{2}/.test(raw)
      ? raw.slice(0, 10)
      : /^\d{4}-\d{2}$/.test(raw)
        ? `${raw}-01`
        : /^\d{4}$/.test(raw)
          ? `${raw}-01-01`
          : '';
    const stamp = Date.parse(`${date}T00:00:00Z`);
    return Number.isFinite(stamp) ? stamp : undefined;
  };
  const values: BoardValue[] = single
    ? measured.map((column) => ({
        id: `measure:${column}`,
        row: 0,
        column,
        label: answer.columns[column],
        value: formatted(0, column),
        exact: formatted(0, column, true),
        number: figure(answer.rows[0][column], { ...formats[column], kind: 'measure' }),
        detail: '',
      }))
    : answer.rows.map((cells, row) => {
        const column = metric ?? labels[0] ?? 0;
        const label =
          metric == null
            ? (answer.columns[column] ?? '')
            : labels.length
              ? labels
                  .slice(0, 2)
                  .map((index) => formatted(row, index))
                  .join(' · ')
              : answer.columns[column];
        return {
          id: `row:${row}`,
          row,
          column,
          label,
          value: formatted(row, column),
          exact: formatted(row, column, true),
          number:
            metric == null ? null : figure(cells[column], { ...formats[column], kind: 'measure' }),
          detail:
            metric == null
              ? labels
                  .filter((index) => index !== column)
                  .slice(0, 2)
                  .map((index) => `${answer.columns[index]} · ${formatted(row, index)}`)
                  .join(' / ')
              : '',
          time: timeOf(row),
        };
      });
  const unavailable =
    answer.notes.some((note) => ['period.no_data', 'period.no_data_before'].includes(note.code)) &&
    !recountNote(answer) &&
    answer.rows.every((row) => row.every((value) => value === null || Number(value) === 0));
  if (unavailable) values.length = 0;
  const numbers = values
    .map((v) => v.number)
    .filter((v): v is number => v !== null && Number.isFinite(v));
  const comparable =
    values.length > 1 &&
    numbers.length > 0 &&
    numbers.every((value) => value >= 0) &&
    (!single || comparableMeasures(answer, snapshot));
  const largest = numbers.reduce((top, value) => Math.max(top, value), 0);
  const smallest = numbers.reduce((bottom, value) => Math.min(bottom, value), 0);
  const max = comparable ? largest : 0;
  const timeline =
    !single &&
    metric != null &&
    values.length > 1 &&
    numbers.length > 0 &&
    values.every((value) => value.time != null) &&
    new Set(values.map((value) => value.time)).size === values.length;
  if (timeline) values.sort((a, b) => a.time! - b.time!);
  return {
    values,
    formats,
    measured,
    metric,
    single,
    comparable,
    max,
    timeline,
    unavailable,
    minNumber: smallest,
    maxNumber: largest,
    metricLabel: metric != null && !single ? answer.columns[metric] : '',
    groupLabel:
      metric != null && !single
        ? labels
            .slice(0, 2)
            .map((index) => answer.columns[index])
            .join(' · ')
        : '',
  };
}

/** At most this many values read better as flat tiles or bars than as a board. */
export const FLAT_VALUES = 3;

/**
 * A small result read simply (one table, or two joined once) is shown flat; its board and
 * model stay one tool away. More values, or a wider read, keep the board.
 */
export function prefersFlatView(answer: Answer, valueCount: number): boolean {
  const read = answer.read;
  if (!read || valueCount < 1 || valueCount > FLAT_VALUES) return false;
  const tables = read.tables.length;
  return tables === 1 || (tables === 2 && read.joins.length <= 1);
}
