import { ChartNoAxesCombined, ChartSpline, Table2 } from 'lucide-react';
import { memo, useId, useState, type UIEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { answerColumns, cellText, engineNumber, type ColumnFormat } from '../../lib/answer-columns';
import { answerTrend, pairedTrends } from '../../lib/answer-trend';
import { returnedRole } from '../../lib/answer-values';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer, Question } from '../../lib/questions';
import { exactColumns, type DrawnTable } from './drawn-tables';
import { questionLabels } from './question-labels';
import { resultForm } from './result-form';
import { ResultTable } from './ResultTable';
import { TrendChart } from './TrendChart';
import './stored-report.css';

/** Align only plain, typed measures in this table. Use the engine's decimal
 * strings, never the type's scale or a conversion to a binary number. */
function tableFormats(answer: Answer, formats: ColumnFormat[]): ColumnFormat[] {
  const { columns, column_types: types, rows, spec } = answer;
  if (!spec || answer.engine !== 'queryspec' || types?.length !== columns.length || rows.length < 2)
    return formats;
  return formats.map((format, i) => {
    const label = columns[i];
    if (
      format.decimals != null ||
      format.kind !== 'measure' ||
      !format.numeric ||
      format.reading !== 'number' ||
      !engineNumber(types[i]) ||
      returnedRole(answer, i) !== 'measure' ||
      columns.indexOf(label) !== columns.lastIndexOf(label) ||
      spec.dimensions.some((d) => d.label === label) ||
      answer.read?.ratios?.some((ratio) => ratio.position == null || ratio.position === i) ||
      /%\s*[)\]]?\s*$/u.test(label.normalize('NFKC'))
    )
      return format;
    const named = spec.measures.filter((m) => m.label === label);
    if (named.length !== 1 || named[0].decimals != null || named[0].divide_by || named[0].derive)
      return format;

    let places = 0;
    for (const row of rows) {
      const value = row[i];
      if (value === null) continue;
      const decimal = /^-?(?:0|[1-9]\d*)(?:\.(\d{1,6}))?$/.exec(value);
      if (!decimal) return format;
      places = Math.max(places, decimal[1]?.length ?? 0);
    }
    return places ? { ...format, decimals: places } : format;
  });
}

const placeOf = (index: number) => String(index + 1).padStart(2, '0');

/** What the report draws as tables, each cell as it is written there. Two trends stand in place
 * of their tables until a reader asks for those. */
export function reportTables(results: Question[], snapshot?: KnowledgeSnapshot): DrawnTable[] {
  if (pairedTrends(results.map((q) => q.answer))) return [];
  return results.flatMap(({ answer }, index) => {
    if (!answer) return [];
    const formats = answerColumns(answer, snapshot);
    if (['figure', 'figures'].includes(resultForm(answer, formats))) return [];
    const drawn = tableFormats(answer, formats);
    const exact = exactColumns(drawn, true, true);
    const rows = answer.rows.map((row) => row.map((v, i) => cellText(v, drawn[i], exact[i])));
    return [{ columns: answer.columns, rows, place: placeOf(index) }];
  });
}

// A programmatic scroll arrives on the next frame, when the initiating table
// may already be farther along. Never feed the old offset back into it.
const mirrored = new WeakMap<HTMLElement, number>();

/** Keep the same dates in view without coupling the horizontal scroll of
 * different measures. Leave unequal frames alone, including during resize. */
function followDates({ currentTarget, target }: UIEvent<HTMLDivElement>) {
  if (!(target instanceof HTMLElement) || !target.matches('.answer-table-wrap')) return;
  const applied = mirrored.get(target);
  mirrored.delete(target);
  if (applied === target.scrollTop) return;
  const frames = currentTarget.querySelectorAll<HTMLElement>('.answer-table-wrap');
  if (frames.length !== 2) return;
  const other = target === frames[0] ? frames[1] : frames[0];
  if (
    other.scrollTop !== target.scrollTop &&
    other.scrollHeight === target.scrollHeight &&
    other.clientHeight === target.clientHeight
  ) {
    other.scrollTop = target.scrollTop;
    mirrored.set(other, other.scrollTop);
  }
}

/** A report is a presentation of the completed results. Never infer a relationship
 * from matching headings, merge equal rows or rewrite the numbers in the prose. */
export const StoredReport = memo(function StoredReport({
  results,
  snapshot,
}: {
  results: Question[];
  snapshot?: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('agent');
  const id = useId();
  const paired = pairedTrends(results.map((q) => q.answer));
  const [table, setTable] = useState(false);
  const cursor = useState<number | null>(null);
  const [at, setAt] = cursor;
  const charts = paired && !table;
  return (
    <div className="answer-report stored-report" data-paired={paired || undefined}>
      <div className="report-toolbar">
        <span>
          <ChartNoAxesCombined aria-hidden size={18} />
          {t('report.title')}
        </span>
        {paired && (
          <div role="group" aria-label={t('report.title')} className="report-switch">
            <button
              type="button"
              aria-pressed={!table}
              aria-controls={id}
              onClick={() => setTable(false)}
            >
              <ChartSpline size={14} aria-hidden />
              {t('report.trends')}
            </button>
            <button
              type="button"
              aria-pressed={table}
              aria-controls={id}
              onClick={() => {
                setAt(null);
                setTable(true);
              }}
            >
              <Table2 size={14} aria-hidden />
              {t('report.table')}
            </button>
          </div>
        )}
      </div>
      <div
        className="stored-report-grid"
        id={id}
        onScrollCapture={paired && table ? followDates : undefined}
        onBlur={(event) => {
          // A tap selects a point before the other plot blurs. Clear the shared
          // date only when focus leaves this pair, including for another report.
          if (charts && !event.currentTarget.contains(event.relatedTarget)) setAt(null);
        }}
      >
        {results.map((question, index) => {
          const { answer } = question;
          if (!answer) return null;
          const formats = answerColumns(answer, snapshot);
          const form = resultForm(answer, formats);
          const figure = form === 'figure' || form === 'figures';
          const measureAt = formats.findIndex((f) => f.kind === 'measure');
          const trend = !figure && answerTrend(answer, formats, measureAt);
          const displayed = tableFormats(answer, formats);
          const title = questionLabels(question.question, snapshot);
          const metric = answer.columns[measureAt];
          const ambiguous =
            paired &&
            results.some(
              (q) =>
                q.id !== question.id &&
                questionLabels(q.question, snapshot).trim() === title.trim(),
            );
          const narrow = !trend && answer.columns.length <= 2 && answer.rows.length <= 10;
          return (
            <section
              className={figure ? 'stored-report-result report-figures' : 'stored-report-result'}
              aria-labelledby={`${id}-${index}`}
              key={question.id}
              data-wide={(!paired && !narrow) || undefined}
            >
              <h3 id={`${id}-${index}`}>
                <span aria-hidden="true">{placeOf(index)}</span>
                {paired && (!title.includes(metric) || (ambiguous && title.trim() !== metric))
                  ? [title, metric].filter(Boolean).join(' · ')
                  : title}
              </h3>
              {figure ? (
                <dl className="report-counts">
                  {answer.columns.map((column, i) => (
                    <div key={column}>
                      <dt>{column}</dt>
                      <dd>
                        {cellText(answer.rows[0][i], formats[i], formats[i].decimals == null)}
                      </dd>
                    </div>
                  ))}
                </dl>
              ) : (
                <>
                  {trend && (!paired || charts) && (
                    <TrendChart
                      linked={
                        charts
                          ? {
                              cursor,
                              values: answer.rows.map((row) =>
                                cellText(
                                  row[measureAt],
                                  displayed[measureAt],
                                  displayed[measureAt].decimals == null,
                                ),
                              ),
                            }
                          : undefined
                      }
                      xs={trend.xs}
                      series={trend.series}
                      label={answer.columns[measureAt]}
                      reading={formats[measureAt].reading}
                      decimals={formats[measureAt].decimals}
                    />
                  )}
                  {!charts && (
                    <ResultTable
                      className="answer-table-wrap"
                      labelledBy={paired ? `${id}-${index}` : undefined}
                      answer={answer}
                      formats={displayed}
                      full
                      respectPrecision
                      bars={!trend}
                      grown
                    />
                  )}
                </>
              )}
            </section>
          );
        })}
      </div>
      {charts && (
        <span className="visually-hidden" aria-live="polite" aria-atomic="true">
          {at !== null &&
            results
              .map(({ answer }) => {
                if (!answer || !answer.rows[at]) return '';
                const formats = tableFormats(answer, answerColumns(answer, snapshot));
                return answer.rows[at]
                  .map(
                    (value, i) =>
                      answer.columns[i] +
                      ' ' +
                      cellText(value, formats[i], formats[i].decimals == null),
                  )
                  .join(' ');
              })
              .join(', ')}
        </span>
      )}
    </div>
  );
});
