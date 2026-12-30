import { createContext, useContext, useId, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { answerColumns, cellText, figure, type ColumnFormat } from '../../lib/answer-columns';
import { answerTrend } from '../../lib/answer-trend';
import { useGrownOnce } from '../../lib/grown-once';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer } from '../../lib/questions';
import { askedColumns } from './asked-columns';
import { opensOnTable } from './drawn-tables';
import { REPORT_ROWS, tableFormats, withColumns } from './report-format';
import { resultForm } from './result-form';
import { ResultTable } from './ResultTable';
import { TrendChart, type TrendCursor } from './TrendChart';
import './trend.css';

/** How a report shows this one of its results beside the others. */
export type ReportPlace = {
  /** Two trends along the same days: both as lines with one cursor, or both as tables. */
  paired?: 'trends' | 'tables';
  cursor?: TrendCursor;
  /** The heading that names it. */
  labelledBy?: string;
  /** The questions it answers, whose own words say which of its columns were asked for. */
  said?: string[];
};
/** Given, the result is drawn as part of a report; null, it is a card of its own. */
export const ReportResult = createContext<ReportPlace | null>(null);
/** Whether a report's heading names the result already, drawn or not: its card does not again. */
export const ReportHeading = createContext(false);

/** A few measures share a row, but that alone establishes neither a scale nor a part–whole relation. */
function Figures({ answer, formats }: { answer: Answer; formats: ColumnFormat[] }) {
  const values = answer.rows[0].map((value, i) => figure(value, formats[i]));
  const short = answer.rows[0].map((value, i) => cellText(value, formats[i]));
  const full = answer.rows[0].map((value, i) => cellText(value, formats[i], true));
  return (
    <div className="answer-figures-box">
      <div className="answer-figures" data-count={values.length}>
        {answer.columns.map((column, i) => (
          <div key={column} className="answer-figure" style={{ ['--i' as string]: i }}>
            <span className="answer-figure-label">{column}</span>
            <strong>{short[i]}</strong>
            {values[i] !== null && full[i] !== short[i] && <small>{full[i]}</small>}
          </div>
        ))}
      </div>
    </div>
  );
}

/** In a report every figure is written out, its name above it, all of a result on one line
 * where they fit (stored-report.css). */
function Counts({ answer, formats }: { answer: Answer; formats: ColumnFormat[] }) {
  return (
    <dl className="report-counts">
      {answer.columns.map((column, i) => (
        <div key={i}>
          <dt>{column}</dt>
          <dd>{cellText(answer.rows[0][i], formats[i], formats[i].decimals == null)}</dd>
        </div>
      ))}
    </dl>
  );
}

/**
 * One result, in the form its answer has (result-form): the same on its card, in a report
 * while the others are still counted, and in that report once it is complete. The place it is
 * drawn in changes what stands around its rows, not the rows.
 */
export function CalculationResult({
  answer,
  snapshot,
  onSelectRow,
}: {
  answer: Answer;
  snapshot?: KnowledgeSnapshot;
  onSelectRow?: (row: number) => void;
}) {
  const { t } = useTranslation('project');
  const { t: agent } = useTranslation('agent');
  const place = useContext(ReportResult);
  const frame = useId();
  // What each column is, from the spec, the knowledge and the engine: never from its values.
  const formats = useMemo(() => answerColumns(answer, snapshot), [answer, snapshot]);
  const measureAt = formats.findIndex((f) => f.kind === 'measure');
  const chart = answerTrend(answer, formats, measureAt);
  // Under a chart the table can be folded or opened, either way.
  const [table, setTable] = useState(() => opensOnTable(answer, formats, Boolean(chart)));
  // Drawn grown once in this tab: the thread read again does not grow its bars again.
  const grown = useGrownOnce(`card-data:${answer.question}:${answer.sql ?? ''}`);
  // The columns the question listed, until the reader wants all that was calculated.
  const [every, setEvery] = useState(false);
  const said = place?.said;
  const asked = useMemo(
    () => (said ? askedColumns(answer, formats, said, snapshot) : null),
    [answer, formats, said, snapshot],
  );
  const shown = useMemo(() => {
    const displayed = place ? tableFormats(answer, formats) : formats;
    return asked && !every
      ? { answer: withColumns(answer, asked), formats: asked.map((i) => displayed[i]) }
      : { answer, formats: displayed };
  }, [answer, formats, asked, every, place]);
  const form = resultForm(answer, formats);
  if (form === 'unconfirmed')
    return (
      <p className="answer-empty" data-quality="unconfirmed">
        {t('answer.unconfirmedEmpty')}
      </p>
    );
  if (form === 'beside') return null;
  if (form === 'empty') return <p className="answer-empty">{t('answer.empty')}</p>;
  if (place && (form === 'figure' || form === 'figures'))
    return <Counts answer={answer} formats={formats} />;
  // Add the exact value only when the large figure abbreviates or rounds it.
  if (form === 'figure') {
    const [value] = answer.rows[0];
    const short = cellText(value, formats[0]);
    const full = cellText(value, formats[0], true);
    return (
      <div className="answer-figure">
        <span className="answer-figure-label">{answer.columns[0]}</span>
        <strong>{short}</strong>
        {figure(value, formats[0]) !== null && full !== short && <small>{full}</small>}
      </div>
    );
  }
  if (form === 'figures') return <Figures answer={answer} formats={formats} />;

  // A report writes a short trend's rows out under its line; a long one folds them, as a card.
  const folds = Boolean(chart) && !place?.paired && (!place || answer.rows.length > REPORT_ROWS);
  const lines = place?.paired === 'trends';
  const values = shown.formats[measureAt];
  return (
    <>
      {chart && place?.paired !== 'tables' && (
        <TrendChart
          linked={
            lines && place?.cursor
              ? {
                  cursor: place.cursor,
                  values: answer.rows.map((row) =>
                    cellText(row[measureAt], values, values.decimals == null),
                  ),
                }
              : undefined
          }
          xs={chart.xs}
          series={chart.series}
          label={answer.columns[measureAt]}
          reading={formats[measureAt].reading}
          decimals={formats[measureAt].decimals}
        />
      )}
      {folds && (
        <button type="button" className="answer-toggle" onClick={() => setTable((v) => !v)}>
          {table ? t('answer.collapseTable') : t('answer.showTable', { count: answer.rows.length })}
        </button>
      )}
      {!lines && (!folds || table) && (
        <ResultTable
          className="answer-table-wrap"
          id={frame}
          labelledBy={place?.paired ? place.labelledBy : undefined}
          answer={shown.answer}
          formats={shown.formats}
          full={Boolean(place)}
          respectPrecision={Boolean(place)}
          bars={!chart}
          // What a report shows is there to read at once.
          grown={Boolean(place) || grown}
          onSelectRow={onSelectRow}
        />
      )}
      {asked && (
        <button
          type="button"
          className="report-columns"
          aria-pressed={every}
          aria-controls={frame}
          onClick={() => setEvery(!every)}
        >
          {agent('report.allColumns', { count: answer.columns.length })}
        </button>
      )}
    </>
  );
}
