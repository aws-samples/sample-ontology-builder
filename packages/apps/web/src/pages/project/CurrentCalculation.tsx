import { useTranslation } from 'react-i18next';
import { ChevronDown } from 'lucide-react';
import { useState } from 'react';
import type { CurrentCalculation as Calculation } from '../../lib/agentChat';
import type { Question } from '../../lib/questions';
import { locale } from '../../i18n';
import { answerLanguage } from '../../lib/answer-language';
import { besidePeriod, conditionWords } from '../../lib/condition-words';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { countedPeriod } from './CalculationAvailability';

type CalculationFields = Pick<
  Calculation,
  'question_id' | 'measures' | 'groups' | 'filters' | 'relationships' | 'period'
> &
  Partial<Pick<Calculation, 'revision' | 'attempt'>>;

/** Where a plan's result stands among those of its answer, and what it is headed by there. */
export type PlanHeading = { place: string; text?: string };

// A condition longer than this is counted in the folded line, not written out.
const SHORT_CONDITION = 40;
const SAID_CONDITIONS = 3;
// More results than this are counted, not named by their numbers.
const SAID_PLACES = 4;

/** What the figures are read with, in one line: the days and conditions all of them share,
 * and how many conditions belong to single results. `of`: the answer's results, some of which
 * may have no plan to tell of; it is said then which of them the line is about. */
function useSharedBasis(
  plans: CalculationFields[],
  of: number,
  headings?: ReadonlyMap<string, PlanHeading>,
): string {
  const { t } = useTranslation('agent');
  if (!plans.length) return '';
  const count = plans.length;
  const places = plans.flatMap((plan) => headings?.get(plan.question_id)?.place ?? []);
  const named = places.length === count && count <= SAID_PLACES;
  const [first] = plans;
  const periods = new Set(plans.map((plan) => plan.period));
  const shared = first.filters.filter((one) => plans.every((plan) => plan.filters.includes(one)));
  const said = shared.filter((one) => one.length <= SHORT_CONDITION).slice(0, SAID_CONDITIONS);
  const own = new Set(plans.flatMap((plan) => plan.filters)).size - new Set(shared).size;
  return [
    count < of &&
      (named
        ? t('calculation.these', { count, places: places.join('·') })
        : t('calculation.some', { count })),
    periods.size > 1 ? t('calculation.periods') : first.period,
    ...said,
    shared.length > said.length &&
      t(said.length ? 'calculation.more' : 'calculation.conditions', {
        count: shared.length - said.length,
      }),
    own > 0 && t('calculation.own', { count: own }),
  ]
    .filter(Boolean)
    .join(' · ');
}

/**
 * Current intent, separate from both the answer and the append-only narration. It is open
 * while there is nothing else to read, and folds to one line under the first result
 * (`folds`), unless its reader has opened or folded it: from then on that is theirs.
 */
export function CurrentCalculation({
  plans,
  completed = false,
  folds = completed,
  running,
  headings,
  of = plans.length,
  empty,
  description,
}: {
  plans: CalculationFields[];
  completed?: boolean;
  folds?: boolean;
  /** Those still being calculated. */
  running?: ReadonlySet<string>;
  /** Told apart by their places where the answer has several. */
  headings?: ReadonlyMap<string, PlanHeading>;
  /** How many results the answer has. */
  of?: number;
  empty?: string;
  description?: string;
}) {
  const { t } = useTranslation('agent');
  const [chosen, setChosen] = useState<boolean | null>(null);
  const open = chosen ?? !folds;
  // A calculation under way tells its conditions in words of its own (the names of the
  // defaults it keeps to), so it is never compared with one that has ended.
  const ended = plans.filter((plan) => !running?.has(plan.question_id));
  const shared = useSharedBasis(ended.length ? ended : plans, of, headings);
  if (!plans.length && !empty) return null;
  const fields = ['measures', 'groups', 'filters', 'relationships'] as const;
  return (
    <section aria-label={t(completed ? 'calculation.completedTitle' : 'calculation.title')}>
      <details
        className={`current-calculation${completed ? ' current-calculation-completed' : ''}`}
        open={open}
        // Opened by the browser itself (a word found in it), it stays so.
        onToggle={({ currentTarget }) =>
          currentTarget.open !== open && setChosen(currentTarget.open)
        }
      >
        <summary
          onClick={(event) => {
            event.preventDefault();
            setChosen(!open);
          }}
        >
          {t('calculation.completedTitle')}
          <ChevronDown size={14} aria-hidden="true" />
          {!open && shared && <span className="current-calculation-folded">{shared}</span>}
        </summary>
        <div className="current-calculation-content">
          {description && <p className="agent-work-note">{description}</p>}
          {plans.map((plan) => {
            const heading = headings?.get(plan.question_id);
            return (
              <div className="current-calculation-part" key={plan.question_id}>
                {heading && (
                  <p>
                    <span>{heading.place}</span>
                    {heading.text}
                    {running?.has(plan.question_id) && <small>{t('calculation.running')}</small>}
                  </p>
                )}
                <dl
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
              </div>
            );
          })}
          {!plans.length && empty && <p className="current-calculation-empty">{empty}</p>}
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
    const span = countedPeriod(answer);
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
  headings,
}: {
  questions: Question[];
  snapshot?: KnowledgeSnapshot;
  headings?: ReadonlyMap<string, PlanHeading>;
}) {
  useTranslation('agent');
  return (
    <CurrentCalculation
      plans={completedCalculationPlans(questions, snapshot)}
      headings={headings}
      of={headings?.size}
      completed
    />
  );
}
