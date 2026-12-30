import { ArrowDownUp } from 'lucide-react';
import { motion } from 'motion/react';
import { useMemo, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { spring } from '../../components/motion';
import { useScrollEdges } from '../../components/useScrollEdges';
import { cellText, figure, isNoValue, type ColumnFormat } from '../../lib/answer-columns';
import { lacking } from '../../lib/decimal-point';
import type { Answer } from '../../lib/questions';
import { exactColumns } from './drawn-tables';
import { WholeDates } from './WholeDates';
import './result-table.css';

// Up to this many rows move to their places when sorted; more are simply laid again.
const MOVING = 60;

export type Sort = { at: number; up: boolean };
export type ShownRow = { cells: (string | null)[]; at: number };

const isBlank = (value: string | null) => value === null || isNoValue(value);

/** Whether a column stands to the right, its digits under one another (result-table.css). */
const stands = (format: ColumnFormat) =>
  Boolean(format.amount) || (format.kind === 'measure' && format.numeric);

/**
 * An answer's rows as a table, the one table an answer is shown in (its card and its
 * desk). What a row is about reads first; figures are in even columns of digits, their
 * points under one another, each with a thin line under it, its share of its column's
 * largest, where a column has figures none below zero, so the eye finds the large and the
 * small without reading every digit.
 *
 * `full`: every digit (the desk), else short with every digit on hover (the card).
 * `bars`: false where a chart beside it already draws the figures.
 * `onSort`: given, each column can be sorted from its head, and the rows move there.
 */
export function ResultTable({
  className,
  id,
  labelledBy,
  answer,
  formats,
  rows,
  full,
  respectPrecision,
  bars = true,
  grown,
  sort,
  onSort,
  selectedRow,
  onSelectRow,
}: {
  /** The host's own frame (how tall it may be). */
  className: string;
  /** The frame's, for what changes the columns in it. */
  id?: string;
  labelledBy?: string;
  answer: Answer;
  formats: ColumnFormat[];
  rows?: ShownRow[];
  full: boolean;
  /** In a report keep the user's requested scale. The desk retains every digit. */
  respectPrecision?: boolean;
  bars?: boolean;
  /** Already shown once in this tab: drawn as it is, not grown in again. */
  grown: boolean;
  sort?: Sort | null;
  onSort?: (at: number) => void;
  selectedRow?: number | null;
  onSelectRow?: (at: number) => void;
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
  // Each cell as it is written, and what it lacks for the points of its column to line up.
  const exact = exactColumns(formats, full, respectPrecision);
  const written = shown.map(({ cells }) => cells.map((v, i) => cellText(v, formats[i], exact[i])));
  const lacks = formats.map((format, i) =>
    stands(format)
      ? lacking(shown.map(({ cells }, r) => (isBlank(cells[i]) ? null : written[r][i])))
      : null,
  );
  const moving = Boolean(onSort) && shown.length <= MOVING;
  const Row = moving ? motion.tr : 'tr';
  const frame = useRef<HTMLDivElement>(null);
  // Wider than its frame, the edge with more beyond it fades, so a cut column says so.
  const more = useScrollEdges(frame);
  return (
    // Reachable by Tab and scrolled by the arrow keys, its bar hidden or not.
    <div
      ref={frame}
      id={id}
      className={`result-scroll ${className}`}
      tabIndex={0}
      role="region"
      aria-label={t('answer.table')}
      data-more-left={more.left || undefined}
      data-more-right={more.right || undefined}
    >
      <table className="result-table" data-grown={grown || undefined} aria-labelledby={labelledBy}>
        <thead>
          <tr>
            {answer.columns.map((column, i) => (
              <th
                key={column}
                data-numeric={formats[i].numeric || undefined}
                data-kind={formats[i].kind}
                data-amount={formats[i].amount}
                aria-sort={sort?.at === i ? (sort.up ? 'ascending' : 'descending') : undefined}
              >
                {onSort ? (
                  <button
                    type="button"
                    aria-label={t('desk.sortBy', { column })}
                    onClick={() => onSort(i)}
                  >
                    {column}
                    <ArrowDownUp
                      size={11}
                      aria-hidden="true"
                      data-on={sort?.at === i || undefined}
                    />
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
              data-selected={selectedRow === at || undefined}
              onClick={
                onSelectRow
                  ? (event) => {
                      if (
                        (event.target as HTMLElement).closest('button') ||
                        window.getSelection()?.toString()
                      )
                        return;
                      onSelectRow(at);
                    }
                  : undefined
              }
            >
              {cells.map((value, i) => {
                const format = formats[i];
                const top = largest[i];
                const share = top === null ? null : (figure(value, format) ?? 0) / top;
                const text = written[r][i];
                const every = exact[i] ? text : cellText(value, format, true);
                // Only what a row is about goes on to a second line (result-table.css).
                const said = i === 0 ? <WholeDates text={text} /> : text;
                return (
                  <td
                    key={i}
                    data-numeric={format.numeric || undefined}
                    data-kind={format.kind}
                    data-amount={format.amount}
                    data-lacks={lacks[i]?.[r] || undefined}
                    title={every !== text ? every : undefined}
                  >
                    {i === 0 && onSelectRow ? (
                      <button
                        type="button"
                        className="result-row-select"
                        aria-label={t('explorer.selectRow', { value: text })}
                        aria-pressed={selectedRow === at}
                        onClick={() => onSelectRow(at)}
                      >
                        {said}
                      </button>
                    ) : (
                      said
                    )}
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
    </div>
  );
}
