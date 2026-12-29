import { ChartNoAxesCombined } from 'lucide-react';
import { memo, useId } from 'react';
import { useTranslation } from 'react-i18next';
import { answerColumns, cellText, engineNumber, type ColumnFormat } from '../../lib/answer-columns';
import { answerTrend } from '../../lib/answer-trend';
import { returnedRole } from '../../lib/answer-values';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer, Question } from '../../lib/questions';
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
  return (
    <div className="answer-report stored-report">
      <div className="report-toolbar">
        <span>
          <ChartNoAxesCombined aria-hidden size={18} />
          {t('report.title')}
        </span>
      </div>
      <div className="stored-report-grid">
        {results.map((question, index) => {
          const { answer } = question;
          if (!answer) return null;
          const formats = answerColumns(answer, snapshot);
          const form = resultForm(answer, formats);
          const figure = form === 'figure' || form === 'figures';
          const measureAt = formats.findIndex((f) => f.kind === 'measure');
          const trend = !figure && answerTrend(answer, formats, measureAt);
          const narrow = !trend && answer.columns.length <= 2 && answer.rows.length <= 10;
          return (
            <section
              className={figure ? 'stored-report-result report-figures' : 'stored-report-result'}
              aria-labelledby={`${id}-${index}`}
              key={question.id}
              data-wide={!narrow || undefined}
            >
              <h3 id={`${id}-${index}`}>
                <span aria-hidden="true">{String(index + 1).padStart(2, '0')}</span>
                {questionLabels(question.question, snapshot)}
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
                  {trend && (
                    <TrendChart
                      xs={trend.xs}
                      series={trend.series}
                      label={answer.columns[measureAt]}
                      reading={formats[measureAt].reading}
                      decimals={formats[measureAt].decimals}
                    />
                  )}
                  <ResultTable
                    className="answer-table-wrap"
                    answer={answer}
                    formats={tableFormats(answer, formats)}
                    full
                    respectPrecision
                    bars={!trend}
                    grown
                  />
                </>
              )}
            </section>
          );
        })}
      </div>
    </div>
  );
});
