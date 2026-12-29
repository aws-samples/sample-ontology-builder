import { memo, type ComponentProps } from 'react';
import { ChevronDown, MessageSquareReply } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { outcomeOfAnswer } from '../../lib/answer-quality';
import type { Question } from '../../lib/questions';
import { AnswerSlot } from './AnswerSlot';
import { EmptyResults } from './EmptyResults';
import { questionLabels } from './question-labels';
import { emptyResultItems, resultTitle } from './result-summary';
import type { RequestResultsPlan } from './request-results';
import './request-results.css';

/** Saved cards retain selected order; only adjacent empty results share an overview. */
function RequestResultsContent({
  plan,
  pickedId,
  proseByResult,
  ...shared
}: Pick<
  ComponentProps<typeof AnswerSlot>,
  'replying' | 'canEdit' | 'suggestions' | 'snapshot' | 'act'
> & {
  plan: RequestResultsPlan;
  pickedId?: string;
  proseByResult?: ReadonlyMap<string, string>;
}) {
  const { t } = useTranslation('project');
  const empty = new Map(
    emptyResultItems(plan.questions, shared.snapshot).map((item) => [item.question.id, item]),
  );
  // Two queries on the same table often differ only in their conditions.
  // Keep both scopes visible when the catalogue would give them the same title.
  const titles = plan.questions.map((q) =>
    q.withheld || q.cancel_requested || (q.answer && outcomeOfAnswer(q.answer) === 'unconfirmed')
      ? null
      : resultTitle(q, shared.snapshot),
  );
  const card = (question: Question) => (
    <AnswerSlot
      {...shared}
      question={question}
      proseBelow={proseByResult?.get(question.id)}
      embedded
      picked={question.id === pickedId}
      replyFailed={false}
      showAppliedAnswer={!plan.conditionIds.has(question.id)}
    />
  );
  return (
    <div className="request-results">
      {plan.conditions.length > 0 && (
        <details className="applied-answer-note applied-conditions">
          <summary>
            <MessageSquareReply size={13} aria-hidden="true" />
            <span>{t('answer.appliedConditions')}</span>
            <ChevronDown size={12} className="applied-answer-chevron" aria-hidden="true" />
          </summary>
          <div className="applied-answer-detail">
            {plan.conditions.map(({ term, meaning, targets }) => (
              <p key={JSON.stringify([term, meaning])}>
                <strong>{term}</strong> · {meaning}
                <span className="applied-condition-targets">
                  {t('answer.appliedConditionTargets', {
                    targets: [
                      ...new Set(
                        targets.map((item) => questionLabels(item.question, shared.snapshot)),
                      ),
                    ].join(' · '),
                  })}
                </span>
              </p>
            ))}
            <small>{t('answer.appliedAnswerNote')}</small>
          </div>
        </details>
      )}
      {plan.questions.map((question, index) => {
        const first = empty.get(question.id);
        if (first) {
          if (index > 0 && empty.has(plan.questions[index - 1].id)) return null;
          const items = [first];
          for (let next = index + 1; next < plan.questions.length; next++) {
            const item = empty.get(plan.questions[next].id);
            if (!item) break;
            items.push(item);
          }
          if (items.length > 1)
            return (
              <EmptyResults
                key={question.id}
                items={items}
                renderDetails={card}
                onTrace={shared.act.trace}
                onUntrace={shared.act.untrace}
              />
            );
        }
        return (
          <section className="request-result" data-result-id={question.id} key={question.id}>
            {titles[index] && (
              <h3 className="request-result-title">
                {titles.indexOf(titles[index]) !== titles.lastIndexOf(titles[index]) &&
                !question.projection_scope &&
                question.question.trim()
                  ? questionLabels(question.question, shared.snapshot)
                  : titles[index]}
              </h3>
            )}
            {card(question)}
          </section>
        );
      })}
    </div>
  );
}

export const RequestResults = memo(
  RequestResultsContent,
  // Polling rebuilds plan containers even when a completed result is unchanged.
  // Compare every displayed input, including permission and action props.
  (before, after) => {
    if (
      before.pickedId !== after.pickedId ||
      before.proseByResult !== after.proseByResult ||
      before.replying !== after.replying ||
      before.canEdit !== after.canEdit ||
      before.suggestions !== after.suggestions ||
      before.snapshot !== after.snapshot ||
      before.act !== after.act
    )
      return false;
    if (before.plan === after.plan) return true;
    const left = before.plan,
      right = after.plan;
    return (
      left.questions.length === right.questions.length &&
      left.questions.every((question, index) => question === right.questions[index]) &&
      left.resultIds.size === right.resultIds.size &&
      [...left.resultIds].every((id) => right.resultIds.has(id)) &&
      left.conditionIds.size === right.conditionIds.size &&
      [...left.conditionIds].every((id) => right.conditionIds.has(id)) &&
      left.conditions.length === right.conditions.length &&
      left.conditions.every((condition, index) => {
        const other = right.conditions[index];
        return (
          condition.term === other.term &&
          condition.meaning === other.meaning &&
          condition.targets.length === other.targets.length &&
          condition.targets.every((target, targetIndex) => target === other.targets[targetIndex])
        );
      })
    );
  },
);
