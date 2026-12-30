import { useTranslation } from 'react-i18next';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';
import { answerBasis } from '../../lib/answer-basis';
import { CalculationResult } from './CalculationResult';
import { CalculationAvailability } from './CalculationAvailability';
import { AnswerNotes } from './AnswerNotes';
import { AnswerPopulation } from './AnswerPopulation';
import { AnswerAssumptions } from './AnswerAssumptions';

/** The checked answer's recorded reads, never the in-flight plan or today's knowledge.
 * The full basis dialog may show technical fallbacks; this compact explanation uses
 * recorded human labels only and does not expose raw table/column identifiers. */
function PreviewBasis({ question }: { question: Question }) {
  const { t } = useTranslation('project');
  const { t: agent } = useTranslation('agent');
  const answer = question.calculation_preview!.answer;
  const read = answer.read;
  const readable = (label: string | undefined, id?: string) =>
    Boolean(label?.trim() && label !== id && !/table_[0-9a-f]{32}/.test(label));
  const recorded = read
    ? {
        ...read,
        periods: read.periods.filter((period) => {
          const table = read.tables.find((table) => table.id === period.table);
          return readable(table?.label, table?.id);
        }),
        filters: read.filters.filter((filter) => readable(filter.column_label, filter.column)),
        rules: read.rules?.filter(
          (rule) =>
            rule.how === 'hidden' ||
            (readable(rule.table_label, rule.table) && readable(rule.column_label, rule.column)),
        ),
      }
    : null;
  const basis = answerBasis({ ...answer, read: recorded }, undefined);
  const groups = [
    { key: 'period', values: basis.read?.periods ?? [] },
    { key: 'filters', values: basis.read?.conditions ?? [] },
    { key: 'rules', values: basis.read?.rules ?? [] },
    {
      key: 'dimensions',
      // A fallback SQL path can retain the unsuccessful QuerySpec for diagnostics.
      values:
        !answer.engine || answer.engine === 'queryspec'
          ? (answer.spec?.dimensions ?? [])
              .filter((dimension) => readable(dimension.label, dimension.column))
              .map((dimension) => dimension.label)
          : [],
    },
  ].filter((group) => group.values.length);
  if (!groups.length) return null;
  return (
    <div className="calculation-preview-basis" aria-label={agent('calculation.title')}>
      <p>{agent('calculation.title')}</p>
      <dl>
        {groups.map(({ key, values }) => (
          <div key={key}>
            <dt>{t(`desk.basis.${key}` as never)}</dt>
            <dd>{[...new Set(values)].join(' · ')}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

/** Read-only calculation, without the final answer's save/verify/discuss actions. */
export function CalculationPreview({
  question,
  snapshot,
}: {
  question: Question;
  snapshot?: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('agent');
  const preview = question.calculation_preview;
  if (!preview) return null;
  return (
    <section
      className="calculation-preview"
      data-calculation-preview
      data-result-id={question.id}
      data-preview-id={preview.id}
      aria-label={t('preview.title')}
    >
      <p className="calculation-preview-title">{t('preview.title')}</p>
      <p className="calculation-preview-status" role="status">
        {t('preview.waiting')}
      </p>
      <PreviewBasis question={question} />
      <div className="calculation-preview-result">
        <AnswerPopulation answer={preview.answer} snapshot={snapshot} />
        <CalculationAvailability answer={preview.answer} />
        <AnswerAssumptions answer={preview.answer} />
        <CalculationResult answer={preview.answer} snapshot={snapshot} />
      </div>
      <AnswerNotes notes={preview.answer.notes} />
    </section>
  );
}
