import { useTranslation } from 'react-i18next';
import { ChevronDown } from 'lucide-react';
import { useLayoutEffect, useRef, useState } from 'react';
import type { CurrentCalculation as Calculation } from '../../lib/agentChat';
import type { Question } from '../../lib/questions';
import { locale } from '../../i18n';
import { answerLanguage } from '../../lib/answer-language';
import { besidePeriod, conditionWords } from '../../lib/condition-words';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { recountNote } from './CalculationAvailability';

type CalculationFields = Pick<
  Calculation,
  'question_id' | 'measures' | 'groups' | 'filters' | 'relationships' | 'period'
> &
  Partial<Pick<Calculation, 'revision' | 'attempt'>>;

/** Current intent, separate from both the answer and the append-only narration. */
export function CurrentCalculation({
  plans,
  completed = false,
  empty,
  description,
}: {
  plans: CalculationFields[];
  completed?: boolean;
  empty?: string;
  description?: string;
}) {
  const { t } = useTranslation('agent');
  const visible = Boolean(plans.length || empty);
  const [open, setOpen] = useState(!completed);
  const contentRef = useRef<HTMLDivElement>(null);
  const [height, setHeight] = useState(0);
  useLayoutEffect(() => {
    const content = contentRef.current;
    if (!content || typeof ResizeObserver === 'undefined') return;
    let width = content.getBoundingClientRect().width;
    const observer = new ResizeObserver(([entry]) => {
      const nextWidth = entry.contentRect.width;
      const nextHeight = entry.contentRect.height;
      if (!nextWidth || !nextHeight) return;
      const resized = nextWidth !== width;
      width = nextWidth;
      setHeight((previous) => (resized ? nextHeight : Math.max(previous, nextHeight)));
    });
    observer.observe(content);
    return () => observer.disconnect();
  }, [visible]);
  if (!visible) return null;
  // Folded, it still says when and under how many conditions: what a figure is read with.
  const periods = [...new Set(plans.map((plan) => plan.period).filter(Boolean))];
  const conditions = new Set(plans.flatMap((plan) => plan.filters)).size;
  const folded = [
    periods.length === 1 ? periods[0] : '',
    conditions ? t('calculation.conditions', { count: conditions }) : '',
  ].filter(Boolean);
  const fields = ['measures', 'groups', 'filters', 'relationships'] as const;
  const content = plans.map((plan) => (
    <dl
      key={plan.question_id}
      data-current-calculation
      data-plan-revision={plan.revision}
      data-plan-attempt={plan.attempt}
    >
      {fields.map((field) =>
        plan[field].length ? (
          <div key={field} data-calculation-field={field}>
            <dt>{t(`calculation.${field}`)}</dt>
            <dd>{plan[field].join(' · ')}</dd>
          </div>
        ) : null,
      )}
      {plan.period && (
        <div data-calculation-field="period">
          <dt>{t('calculation.period')}</dt>
          <dd>{plan.period}</dd>
        </div>
      )}
    </dl>
  ));
  return (
    <section aria-label={t(completed ? 'calculation.completedTitle' : 'calculation.title')}>
      <details
        className={`current-calculation${completed ? ' current-calculation-completed' : ''}`}
        open={open}
        onToggle={(event) => setOpen(event.currentTarget.open)}
      >
        <summary>
          {t('calculation.completedTitle')}
          <ChevronDown size={14} aria-hidden="true" />
          {!open && folded.length > 0 && (
            <span className="current-calculation-folded">{folded.join(' · ')}</span>
          )}
        </summary>
        <div className="current-calculation-content" style={{ minHeight: height || undefined }}>
          <div ref={contentRef}>
            {description && <p className="agent-work-note">{description}</p>}
            {content}
            {!plans.length && empty && <p className="current-calculation-empty">{empty}</p>}
          </div>
        </div>
      </details>
    </section>
  );
}

/** Completed context comes from the stored calculation, never a retained live draft. */
export function completedCalculationPlans(
  questions: Question[],
  snapshot?: KnowledgeSnapshot,
): CalculationFields[] {
  const readable = (label: string | undefined, identifier?: string | null) =>
    Boolean(label?.trim() && label !== identifier && !/^[\w]+_[\w]+$/.test(label));
  return questions.flatMap((question): CalculationFields[] => {
    const answer = question.answer && answerLanguage(question.answer, snapshot);
    if (
      question.withheld ||
      question.cancel_requested ||
      !['answered', 'not_answerable'].includes(question.status) ||
      (question.response_language &&
        question.response_language !== locale() &&
        snapshot?.version !== answer?.knowledge_version) ||
      !answer?.spec ||
      (answer.engine && answer.engine !== 'queryspec') ||
      (!answer.sql && !answer.read)
    )
      return [];
    const recounted = recountNote(answer);
    const period = recounted?.params ?? answer.spec.period;
    const span =
      period && typeof period.start === 'string' && typeof period.end === 'string'
        ? { start: period.start, end: period.end }
        : null;
    const plan: CalculationFields = {
      question_id: question.id,
      measures: answer.spec.measures
        .filter((measure) => readable(measure.label, measure.metric))
        .map((measure) => measure.label),
      groups: answer.spec.dimensions
        .filter((dimension) => readable(dimension.label, dimension.column))
        .map((dimension) => dimension.label),
      filters: besidePeriod(answer.read?.filters ?? [], span)
        .filter((filter) => readable(filter.column_label, filter.column))
        .map((filter) => conditionWords(filter.column_label, filter.op, filter.values)),
      relationships: [],
      period: !span ? '' : span.start === span.end ? span.start : `${span.start} ~ ${span.end}`,
    };
    return plan.measures.length || plan.groups.length || plan.filters.length || plan.period
      ? [plan]
      : [];
  });
}

export function CompletedCalculation({
  questions,
  snapshot,
}: {
  questions: Question[];
  snapshot?: KnowledgeSnapshot;
}) {
  useTranslation('agent');
  return <CurrentCalculation plans={completedCalculationPlans(questions, snapshot)} completed />;
}
