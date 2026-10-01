import { ArrowDownUp } from 'lucide-react';
import { motion } from 'motion/react';
import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { spring } from '../../components/motion';
import { cellText, figure, type ColumnFormat } from '../../lib/answer-columns';
import type { Answer } from '../../lib/questions';
import './result-table.css';

// Up to this many rows move to their places when sorted; more are simply laid again.
const MOVING = 60;

export type Sort = { at: number; up: boolean };
export type ShownRow = { cells: (string | null)[]; at: number };

/**
 * An answer's rows as a table, the one table an answer is shown in (its card and its
 * desk). What a row is about reads first; figures are in even columns of digits, each
 * with a thin line under it, its share of its column's largest, where a column has
 * figures none below zero, so the eye finds the large and the small without reading
 * every digit.
 *
 * `full`: every digit (the desk), else short with every digit on hover (the card).
 * `bars`: false where a chart beside it already draws the figures.
 * `onSort`: given, each column can be sorted from its head, and the rows move there.
 */
export function ResultTable({
  answer,
  formats,
  rows,
  full,
  bars = true,
  grown,
  sort,
  onSort,
}: {
  answer: Answer;
  formats: ColumnFormat[];
  rows?: ShownRow[];
  full: boolean;
  bars?: boolean;
  /** Already shown once in this tab: drawn as it is, not grown in again. */
  grown: boolean;
  sort?: Sort | null;
  onSort?: (at: number) => void;
}) {
  const { t } = useTranslation('project');
  const shown = useMemo(
    () => rows ?? answer.rows.map((cells, at) => ({ cells, at })),
    [rows, answer.rows],
  );
  const largest = useMemo(
    () =>
      formats.map((format, i) => {
        if (!bars || answer.rows.length < 2) return null;
        const values = answer.rows.map((r) => figure(r[i], format));
        if (values.every((v) => v === null) || values.some((v) => v !== null && v < 0)) return null;
        const top = Math.max(...values.map((v) => v ?? 0));
        return top > 0 ? top : null;
      }),
    [answer.rows, formats, bars],
  );
  const moving = Boolean(onSort) && shown.length <= MOVING;
  const Row = moving ? motion.tr : 'tr';
  return (
    <table className="result-table" data-grown={grown || undefined}>
      <thead>
        <tr>
          {answer.columns.map((column, i) => (
            <th
              key={column}
              data-numeric={formats[i].numeric || undefined}
              aria-sort={sort?.at === i ? (sort.up ? 'ascending' : 'descending') : undefined}
            >
              {onSort ? (
                <button
                  type="button"
                  aria-label={t('desk.sortBy', { column })}
                  onClick={() => onSort(i)}
                >
                  {column}
                  <ArrowDownUp size={11} aria-hidden="true" data-on={sort?.at === i || undefined} />
                </button>
              ) : (
                <span>{column}</span>
              )}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {shown.map(({ cells, at }, r) => (
          <Row
            key={at}
            {...(moving ? { layout: 'position' as const, transition: spring.gentle } : {})}
            style={{ ['--r' as string]: Math.min(r, 16) }}
          >
            {cells.map((value, i) => {
              const format = formats[i];
              const top = largest[i];
              const share = top === null ? null : (figure(value, format) ?? 0) / top;
              const text = cellText(value, format, full);
              const every = full ? text : cellText(value, format, true);
              return (
                <td
                  key={i}
                  data-numeric={format.numeric || undefined}
                  data-kind={format.kind}
                  title={every !== text ? every : undefined}
                >
                  {text}
                  {share !== null && (
                    <span
                      className="result-bar"
                      aria-hidden="true"
                      style={{ ['--share' as string]: share.toFixed(4) }}
                    />
                  )}
                </td>
              );
            })}
          </Row>
        ))}
      </tbody>
    </table>
  );
}
