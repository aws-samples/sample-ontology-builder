import { useState, type ComponentProps, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronDown, MessageSquareReply } from 'lucide-react';
import type { Question } from '../../lib/questions';
import type { LiveTurn } from '../../lib/agentProgress';
import type { Exchange } from './agent-thread';
import { AnswerSlot } from './AnswerSlot';
import { AgentTurnPanel } from './AgentTurnPanel';
import { ClarificationGroup } from './ClarificationGroup';
import { clarificationOffer, isPendingClarification } from './clarification-batch';
import { questionLabels } from './question-labels';
import { emptyResultItems } from './result-summary';
import { EmptyResults } from './EmptyResults';
import type { RequestResultsPlan } from './request-results';

type Shared = Pick<
  ComponentProps<typeof AnswerSlot>,
  'replying' | 'canEdit' | 'suggestions' | 'snapshot' | 'act' | 'connection'
>;

/**
 * Model prose stays in one place while thinking. Results append below the final
 * response, followed by the folded process history.
 */
export function AgentExchange({
  exchange: { question, turn, results },
  pickedId,
  replyFailedFor,
  live,
  batchReplies = true,
  holdResults = false,
  choiceHost,
  choiceHostRef,
  choicesHidden = false,
  requestHeader,
  consolidated,
  questionOrder,
  ...shared
}: Shared & {
  exchange: Exchange;
  pickedId?: string;
  replyFailedFor?: string;
  live?: LiveTurn;
  batchReplies?: boolean;
  holdResults?: boolean;
  choiceHost?: HTMLElement | null;
  choiceHostRef?: (host: HTMLDivElement | null) => void;
  choicesHidden?: boolean;
  requestHeader?: ReactNode;
  consolidated?: Pick<RequestResultsPlan, 'resultIds' | 'conditionIds'>;
  questionOrder?: ReadonlyMap<string, number>;
}) {
  const { t } = useTranslation('project');
  const [groupedIds, setGroupedIds] = useState<string[]>([]);
  // A clarification is actionable immediately, even while sibling queries finish.
  // The completed turn can arrive just before its public Question projection.
  const needsChoice = results.some(
    (result) =>
      result.status === 'needs_clarification' &&
      !result.withheld &&
      !result.cancel_requested &&
      Boolean(result.answer?.clarification),
  );
  const settled =
    turn?.status === 'waiting' ||
    turn?.status === 'completed' ||
    (question.status !== 'running' && turn?.status !== 'running' && turn?.status !== 'queued');
  // The parent still holds the orchestration slot until completion; reveal a
  // choice now but wait to accept its continuation. Waiting turns keep prior behavior.
  const canSubmitChoice = settled && !['queued', 'running'].includes(turn?.status ?? '');
  const readable =
    !question.withheld &&
    !turn?.withheld &&
    !question.cancel_requested &&
    !turn?.cancel_requested &&
    !['failed', 'cancelled'].includes(turn?.status ?? '');
  // A direct reply can repeat a child engine's host notice as its final prose.
  // Keep the original records; only a whole, structured notice is localized.
  const hostNote =
    readable && question.status === 'chat' && (!turn || turn.status === 'completed')
      ? results
          .filter((result) => !result.withheld && !result.cancel_requested)
          .flatMap((result) => result.answer?.notes ?? [])
          .find(
            (note) =>
              note.code !== 'text' &&
              !note.code.startsWith('text.') &&
              note.text === question.answer?.message,
          )
      : undefined;
  const refusedChild =
    readable && question.status === 'chat' && (!turn || turn.status === 'completed')
      ? results.find(
          (result) =>
            !result.withheld &&
            !result.cancel_requested &&
            result.answer?.refusal &&
            (result.answer.message === question.answer?.message ||
              result.error === question.answer?.message),
        )
      : undefined;
  const hostRefusal =
    refusedChild?.answer?.refusal && question.answer?.message
      ? { ...refusedChild.answer.refusal, text: question.answer.message }
      : undefined;
  // Current stored children win over every cached result, including a new pending,
  // clarified or withheld state. Retain the prior arrival order for settled results.
  const early =
    turn && readable
      ? (live?.ready ?? []).map(
          (part) => results.find((result) => result.id === part.part_id) ?? part.question,
        )
      : [];
  const later = results.filter((result) => !early.some((part) => part.id === result.id));
  const batchReply = (turn?.calls.filter((call) => call.name === 'reply').length ?? 0) >= 2;
  const shown =
    !question.withheld && !turn?.withheld && (settled || ((needsChoice || batchReply) && readable))
      ? [...early, ...later]
      : [];
  const pendingIds = shown
    .filter((result) => isPendingClarification(result) && clarificationOffer(result))
    .map((result) => result.id);
  // Keep an accepted item in its group while the server acknowledges its siblings.
  const ordinaryChoice = shown.some(
    (result) => pendingIds.includes(result.id) && !result.answer?.scope_selection,
  );
  const groupIds =
    batchReplies &&
    shared.act.replyBatch &&
    (pendingIds.length >= 2 || groupedIds.length || ordinaryChoice)
      ? [...new Set([...groupedIds, ...pendingIds])].filter((id) =>
          shown.some((result) => result.id === id && clarificationOffer(result)),
        )
      : [];
  if (groupIds.join('|') !== groupedIds.join('|')) setGroupedIds(groupIds);
  const grouped = shown
    .filter((result) => groupIds.includes(result.id))
    .sort(
      (left, right) =>
        (questionOrder?.get(left.id) ?? Number.MAX_SAFE_INTEGER) -
        (questionOrder?.get(right.id) ?? Number.MAX_SAFE_INTEGER),
    );
  const applied = new Map<string, { term: string; meaning: string; targets: Set<string> }>();
  for (const item of [...(readable ? [question] : []), ...shown]) {
    if (
      item.withheld ||
      item.cancel_requested ||
      !item.applied_answer ||
      consolidated?.conditionIds.has(item.id)
    )
      continue;
    const { term, meaning } = item.applied_answer;
    const key = JSON.stringify([term, meaning]);
    const condition = applied.get(key) ?? { term, meaning, targets: new Set<string>() };
    condition.targets.add(questionLabels(item.question, shared.snapshot));
    applied.set(key, condition);
  }
  const empties =
    !holdResults && settled && !shown.some((item) => item.status === 'running')
      ? emptyResultItems(
          shown.filter((item) => !consolidated?.resultIds.has(item.id)),
          shared.snapshot,
        )
      : [];
  const compact = empties.length > 1;
  const emptyIds = new Set(compact ? empties.map((item) => item.question.id) : []);
  const resultSlot = (result: Question) => (
    <AnswerSlot
      {...shared}
      question={result}
      choiceHost={choiceHost}
      showAppliedAnswer={!applied.size && !consolidated?.conditionIds.has(result.id)}
      canReply={canSubmitChoice}
      embedded
      picked={result.id === pickedId}
      replyFailed={replyFailedFor === result.id}
    />
  );
  return (
    <div className="agent-exchange" data-turn={turn ? question.id : undefined}>
      <AnswerSlot
        {...shared}
        question={question}
        hostNote={hostNote}
        hostRefusal={hostRefusal}
        showAppliedAnswer={!applied.size && !consolidated?.conditionIds.has(question.id)}
        choiceHost={choiceHost}
        turn={turn}
        showHistory={false}
        hideAnswer={
          consolidated?.resultIds.has(question.id) ||
          (holdResults &&
            ['answered', 'not_answerable', 'failed', 'cancelled'].includes(question.status))
        }
        responseMode={
          holdResults && (question.status === 'chat' || results.length > 1 || question.term_answer)
            ? 'preface'
            : 'all'
        }
        canReply={canSubmitChoice}
        showProgress={!holdResults && !(turn?.status === 'completed' && needsChoice)}
        picked={question.id === pickedId}
        replyFailed={replyFailedFor === question.id}
        live={turn?.withheld ? undefined : live}
      />
      {requestHeader}
      {choiceHostRef && (
        <div
          className="conversation-choices"
          ref={choiceHostRef}
          hidden={choicesHidden}
          style={choicesHidden ? { display: 'none' } : undefined}
        />
      )}
      {!holdResults && applied.size > 0 && (
        <details className="applied-answer-note applied-conditions">
          <summary>
            <MessageSquareReply size={13} aria-hidden="true" />
            <span>{t('answer.appliedConditions')}</span>
            <ChevronDown size={12} className="applied-answer-chevron" aria-hidden="true" />
          </summary>
          <div className="applied-answer-detail">
            {[...applied].map(([key, item]) => (
              <p key={key}>
                <strong>{item.term}</strong> · {item.meaning}
                {applied.size > 1 && (
                  <span className="applied-condition-targets">
                    {t('answer.appliedConditionTargets', {
                      targets: [...item.targets].join(' · '),
                    })}
                  </span>
                )}
              </p>
            ))}
            <small>{t('answer.appliedAnswerNote')}</small>
          </div>
        </details>
      )}
      {shown.length > 0 && (
        <div className="agent-results">
          {grouped.length > 0 && shared.act.replyBatch && (
            <ClarificationGroup
              questions={grouped}
              snapshot={shared.snapshot}
              canReply={canSubmitChoice}
              busy={shared.replying}
              failed={groupIds.includes(replyFailedFor ?? '')}
              onReply={shared.act.reply}
              onReplyBatch={shared.act.replyBatch}
              choiceHost={choiceHost}
              historyId={`group-${question.id}`}
              historyLabel={question.question}
            />
          )}
          {shown
            .filter(
              (result) =>
                !groupIds.includes(result.id) &&
                !consolidated?.resultIds.has(result.id) &&
                (!holdResults || ['needs_clarification', 'clarified'].includes(result.status)),
            )
            .map((result) => {
              if (emptyIds.has(result.id))
                return result.id === empties[0]?.question.id ? (
                  <EmptyResults
                    key="empty-results"
                    items={empties}
                    renderDetails={resultSlot}
                    onTrace={shared.act.trace}
                    onUntrace={shared.act.untrace}
                  />
                ) : null;
              return (
                <div className="agent-result" key={result.id} data-result-id={result.id}>
                  {result.status === 'running' && !result.withheld && (
                    <p className="agent-result-pending-subject">
                      {questionLabels(result.question, shared.snapshot)}
                    </p>
                  )}
                  {resultSlot(result)}
                </div>
              );
            })}
        </div>
      )}
      {settled &&
        turn &&
        !(holdResults && ['queued', 'running', 'waiting'].includes(turn.status)) &&
        !question.withheld &&
        !turn.withheld && (
          <AgentTurnPanel
            turn={turn}
            historyLabel={results.length ? t('progress.history') : undefined}
            live={live}
            connection={shared.connection}
            onResume={() => shared.act.resume(question.id)}
          />
        )}
    </div>
  );
}
