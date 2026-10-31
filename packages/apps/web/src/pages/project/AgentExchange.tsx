import { useState, type ComponentProps } from 'react';
import type { LiveTurn } from '../../lib/agentProgress';
import type { Exchange } from './agent-thread';
import { AnswerSlot } from './AnswerSlot';
import { AgentTurnPanel } from './AgentTurnPanel';
import { ClarificationGroup } from './ClarificationGroup';
import { clarificationOffer, isPendingClarification } from './clarification-batch';
import { questionLabels } from './question-labels';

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
  ...shared
}: Shared & {
  exchange: Exchange;
  pickedId?: string;
  replyFailedFor?: string;
  live?: LiveTurn;
  batchReplies?: boolean;
}) {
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
  const groupIds =
    batchReplies && shared.act.replyBatch && (pendingIds.length >= 2 || groupedIds.length)
      ? [...new Set([...groupedIds, ...pendingIds])].filter((id) =>
          shown.some((result) => result.id === id && clarificationOffer(result)),
        )
      : [];
  if (groupIds.join('|') !== groupedIds.join('|')) setGroupedIds(groupIds);
  const grouped = shown.filter((result) => groupIds.includes(result.id));
  return (
    <div className="agent-exchange" data-turn={turn ? question.id : undefined}>
      <AnswerSlot
        {...shared}
        question={question}
        turn={turn}
        showHistory={false}
        canReply={canSubmitChoice}
        showProgress={!(turn?.status === 'completed' && needsChoice)}
        picked={question.id === pickedId}
        replyFailed={replyFailedFor === question.id}
        live={turn?.withheld ? undefined : live}
      />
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
            />
          )}
          {shown
            .filter((result) => !groupIds.includes(result.id))
            .map((result) => (
              <div className="agent-result" key={result.id} data-result-id={result.id}>
                {result.status === 'running' && !result.withheld && (
                  <p className="agent-result-pending-subject">
                    {questionLabels(result.question, shared.snapshot)}
                  </p>
                )}
                <AnswerSlot
                  {...shared}
                  question={result}
                  canReply={canSubmitChoice}
                  embedded
                  picked={result.id === pickedId}
                  replyFailed={replyFailedFor === result.id}
                />
              </div>
            ))}
        </div>
      )}
      {settled && turn && !question.withheld && !turn.withheld && (
        <AgentTurnPanel
          turn={turn}
          live={live}
          connection={shared.connection}
          onResume={() => shared.act.resume(question.id)}
        />
      )}
    </div>
  );
}
