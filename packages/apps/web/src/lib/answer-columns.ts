import i18n from '../i18n';
import { measureReadings, returnedRole } from './answer-values';
import { answerNumber, toNumber, type Reading } from './format';
import type { KnowledgeSnapshot } from './knowledge';
import type { Answer } from './questions';

/** A column of an answer: a date along time, a value that names a group, or a figure. */
export type ColumnKind = 'time' | 'label' | 'measure';

/**
 * How one column of an answer reads, decided from what the column is and never from its
 * values: '202606' in a text column stays '202606', '001' stays '001'.
 * `numeric`: its values are numbers and compared as numbers; only numeric measures
 * align right and are written with separators or in short units.
 */
export type ColumnFormat = {
  kind: ColumnKind;
  numeric: boolean;
  reading: Reading;
  /** Decimal places requested for this measure in its displayed unit. */
  decimals?: number;
  /** A short table cell may need the same digits as its detail view. */
  compact?: false;
  /** A time column's grain (day, month, year). */
  grain: string | null;
};

/** A column nothing describes: its values are words, written as they came. */
export const TEXT: ColumnFormat = { kind: 'label', numeric: false, reading: 'number', grain: null };

// Trino / Athena number types, and XML Schema's (what Ontop gives each binding).
const ENGINE_NUMBER =
  /^(tinyint|smallint|integer|int|bigint|real|double|float|decimal|numeric)\b|[#:](integer|int|long|short|byte|decimal|double|float|(non)?(negative|positive)integer|unsigned(int|long|short|byte))$/i;

/** Whether an engine's type for a column holds numbers: bigint, decimal(38,2), xsd:integer. */
export function engineNumber(type: string | undefined): boolean {
  return Boolean(type && ENGINE_NUMBER.test(type.trim()));
}

/** The knowledge's type of a table's column (the catalogue's, as analysed), if it has one. */
function knownType(snapshot: KnowledgeSnapshot | undefined, table: string, column: string) {
  return snapshot?.tables.find((t) => t.id === table)?.columns.find((c) => c.name === column)?.type;
}

/** Match precision by the returned label. Reordered outputs and hidden sort
 * measures make a positional guess unsafe, especially across fallback paths. */
function requestedDecimals(answer: Answer, label: string): number | undefined {
  const spec = answer.spec;
  if (!spec || spec.dimensions.some((d) => d.label === label)) return undefined;
  const named = spec.measures.filter((m) => m.label === label);
  if (named.length !== 1 || answer.columns.indexOf(label) !== answer.columns.lastIndexOf(label))
    return undefined;
  const places = named[0].decimals;
  return places != null && Number.isInteger(places) && places >= 0 && places <= 6
    ? places
    : undefined;
}

/**
 * Each column's format. What says so, first to last: the engine's type for the column (the
 * answer's column_types, '' where the engine did not say); the spec (a measure is a figure,
 * a dimension with a grain is time, and a dimension's type is its column's in the
 * knowledge); nothing else. A column nothing describes is text.
 */
export function answerColumns(
  answer: Answer,
  snapshot?: KnowledgeSnapshot,
  engineTypes: readonly string[] = answer.column_types ?? [],
): ColumnFormat[] {
  const spec = answer.spec;
  const measures = spec?.measures.length ?? 0;
  const firstMeasure = answer.columns.length - measures;
  const readings = measureReadings(answer, snapshot);
  const sqlReadings =
    !spec &&
    answer.column_readings?.length === answer.columns.length &&
    (!engineTypes.length || engineTypes.length === answer.columns.length);
  const dimensionOf = (label: string) => spec?.dimensions.find((d) => d.label === label);
  return answer.columns.map((label, index) => {
    const told = engineTypes[index];
    const role = returnedRole(answer, index);
    // The compiler keeps extra places on a percentage whose scale is
    // unresolved. Preserve its digits rather than rounding a fraction as units.
    const undecided =
      readings[index] !== 'percent' &&
      readings[index] !== 'percentage_points' &&
      readings[index] !== 'usd' &&
      /%\s*[)\]]?\s*$/u.test(label.normalize('NFKC'));
    const decimals = requestedDecimals(answer, label);
    const measure =
      role && role !== 'unknown' ? role === 'measure' : decimals != null || index >= firstMeasure;
    if ((spec && measure) || readings[index] === 'usd') {
      return {
        ...(decimals != null && measure && !undecided ? { decimals } : {}),
        kind: 'measure',
        numeric: told ? engineNumber(told) : true,
        reading: readings[index] ?? 'number',
        grain: null,
      };
    }
    // A display-only answer may omit its spec. Keep the server's units in both
    // views, respecting any key role or text type on the returned column.
    if (
      sqlReadings &&
      (readings[index] === 'percent' || readings[index] === 'percentage_points') &&
      (!answer.column_schema || role === 'measure' || role === 'unknown') &&
      (!told || engineNumber(told))
    )
      return {
        kind: 'measure',
        numeric: true,
        reading: readings[index],
        grain: null,
        compact: false,
      };
    const dimension = dimensionOf(label);
    if (dimension?.time_grain) {
      return { kind: 'time', numeric: false, reading: 'number', grain: dimension.time_grain };
    }
    const type = told || (dimension && knownType(snapshot, dimension.table, dimension.column));
    return { ...TEXT, numeric: engineNumber(type) };
  });
}

/** Keep a returned YYYY-MM label; localize full dates according to their grain. */
export function timeText(value: string | null, grain: string | null | undefined): string {
  if (!value) return '';
  if (grain === 'month' && /^\d{4}-(0[1-9]|1[0-2])$/.test(value)) return value;
  const [y, m, d] = value.slice(0, 10).split('-');
  if (grain === 'month') return i18n.t('project:answer.month', { y, m: Number(m) });
  if (grain === 'year') return i18n.t('project:answer.year', { y });
  return i18n.t('project:answer.day', { m: Number(m), d: Number(d) });
}

/** A figure's value as a number, only in a column of figures; null for anything else. */
export function figure(value: string | null, format: ColumnFormat): number | null {
  return format.kind === 'measure' && format.numeric ? toNumber(value) : null;
}

/**
 * A cell as the screen writes it. `full`: every digit (a table), else short (a card).
 * A figure that is not a number is written as it came, never as 0.
 */
/** A group of no value in the reader's language. */
export const noValueText = (language?: string) =>
  `(${i18n.t('project:answer.noValue', { lng: language })})`;

/** What the server shows a group of no value as (core/query/shown_values.NO_VALUE): the
 * Korean words, as the server writes them. */
export const isNoValue = (value: string) => value === noValueText('ko');

export function cellText(value: string | null, format: ColumnFormat, full = false): string {
  if (value === null) return '-';
  if (isNoValue(value)) return noValueText();
  if (format.kind === 'time') return timeText(value, format.grain);
  const number = figure(value, format);
  if (number === null) return value;
  return answerNumber(value, format.reading, format.decimals, full || format.compact === false);
}

const collator = () => new Intl.Collator(i18n.language, { numeric: true });

/**
 * Two cells of one column in order: numbers as numbers in a column of numbers, anything
 * else as words whose digits count as numbers ('item 2' before 'item 10'). An empty cell
 * comes last either way.
 */
export function compareCells(a: string | null, b: string | null, format: ColumnFormat): number {
  if (a === null || b === null) return a === b ? 0 : a === null ? 1 : -1;
  if (format.numeric) {
    const [x, y] = [toNumber(a), toNumber(b)];
    if (x !== null && y !== null) return x - y;
  }
  return collator().compare(a, b);
}

/**
 * A cell for a spreadsheet. A value that starts like a formula (=, +, -, @, a tab or a
 * return) is run by Excel when opened, so it is kept as words behind an apostrophe; only a
 * number in a column of numbers is left as it is.
 */
export function csvCell(value: string | null, format: ColumnFormat): string {
  let text = value ?? '';
  const number = format.numeric && toNumber(text) !== null;
  if (!number && /^[=+\-@\t\r]/.test(text)) text = `'${text}`;
  return /[",\n\r]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}
