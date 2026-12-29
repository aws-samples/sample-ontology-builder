import { ChartNoAxesCombined } from 'lucide-react';
import { memo, useId } from 'react';
import { useTranslation } from 'react-i18next';
import { answerColumns, cellText } from '../../lib/answer-columns';
import { answerTrend } from '../../lib/answer-trend';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';
import { questionLabels } from './question-labels';
import { resultForm } from './result-form';
import { ResultTable } from './ResultTable';
import { TrendChart } from './TrendChart';
import './stored-report.css';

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
                    formats={formats}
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
