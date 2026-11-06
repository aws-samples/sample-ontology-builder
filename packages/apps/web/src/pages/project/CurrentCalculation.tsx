import { useTranslation } from 'react-i18next';
import type { CurrentCalculation as Calculation } from '../../lib/agentChat';

/** Current intent, separate from both the answer and the append-only narration. */
export function CurrentCalculation({ plans }: { plans: Calculation[] }) {
  const { t } = useTranslation('agent');
  if (!plans.length) return null;
  const fields = ['measures', 'groups', 'filters', 'relationships'] as const;
  return (
    <section className="current-calculation" aria-label={t('calculation.title')}>
      <p className="current-calculation-title">{t('calculation.title')}</p>
      {plans.map((plan) => (
        <dl
          key={plan.question_id}
          data-current-calculation
          data-plan-revision={plan.revision}
          data-plan-attempt={plan.attempt}
        >
          {fields.map((field) =>
            plan[field].length ? (
              <div key={field}>
                <dt>{t(`calculation.${field}`)}</dt>
                <dd>{plan[field].join(' · ')}</dd>
              </div>
            ) : null,
          )}
          {plan.period && (
            <div>
              <dt>{t('calculation.period')}</dt>
              <dd>{plan.period}</dd>
            </div>
          )}
        </dl>
      ))}
    </section>
  );
}
