import { useState, type ComponentProps, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { locale } from '../../i18n';
import { ChevronDown, MessageSquareReply } from 'lucide-react';
import type { Question } from '../../lib/questions';
import type { LiveTurn } from '../../lib/agentProgress';
import type { Exchange } from './agent-thread';
import { AnswerSlot } from './AnswerSlot';
import { AnswerDetailsDialog, hasAnswerDetails } from './AnswerDetailsDialog';
import { AgentTurnPanel } from './AgentTurnPanel';
import { ClarificationGroup } from './ClarificationGroup';
import { clarificationOffer, isPendingClarification } from './clarification-batch';
import { questionLabels } from './question-labels';
import { emptyResultItems } from './result-summary';
import { EmptyResults } from './EmptyResults';
import type { RequestResultsPlan } from './request-results';
import { certifiedResults } from './certified-results';
import { useResponseTiming } from './useResponseTiming';
import { calculationPreviews } from './calculation-previews';
import { CalculationPreview } from './CalculationPreview';
import { usePreviewClock } from './usePreviewClock';
import { draftIsConsumed, isCompletedResultUpdate, publicNarration } from './AgentResponse';

type Shared = Pick<
  ComponentProps<typeof AnswerSlot>,
  'replying' | 'canEdit' | 'suggestions' | 'snapshot' | 'act' | 'connection'
>;

/**
 * Once a result arrives, new prose and progress follow it. Earlier narration keeps
 * its place, so explaining a visible number cannot push that number down the page.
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
  requestProgress,
  responseHost,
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
  requestProgress?: ReactNode;
  /** Consolidated requests place each reply after the shared result cards. */
  responseHost?: HTMLElement | null;
  consolidated?: Pick<RequestResultsPlan, 'resultIds' | 'conditionIds'>;
  questionOrder?: ReadonlyMap<string, number>;
}) {
  const { t } = useTranslation('project');
  const { t: agentText } = useTranslation('agent');
  const [groupedIds, setGroupedIds] = useState<string[]>([]);
  const [evidenceId, setEvidenceId] = useState<string | null>(null);
  // Resolve the selected ID from current stored answers, never a cached result-ready event.
  const evidence =
    !holdResults && !question.withheld && !turn?.withheld
      ? [...new Map([question, ...results].map((item) => [item.id, item])).values()].filter(
          hasAnswerDetails,
        )
      : [];
  const selectedEvidence = evidence.find((item) => item.id === evidenceId);
  if (evidenceId && !selectedEvidence) setEvidenceId(null);
  const timingRef = useResponseTiming(
    question.id,
    question.status === 'running',
    Boolean(
      turn &&
      ['completed', 'cancelled', 'failed'].includes(turn.status) &&
      question.status !== 'running',
    ),
    question.project_id,
    turn?.id,
  );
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
  // Completion can clear the draft before the final Question arrives. The prose
  // moves below newly revealed results at that point, so retain only the current
  // call's already-public draft across that handoff. Revocation clears it too.
  const prefaces = publicNarration(question, turn, live, locale());
  const latestPreface = Math.max(0, ...prefaces.map((line) => line.sequence));
  const [lastDraft, setLastDraft] = useState({ call: -1, text: '', before: 0 });
  const retainDraft =
    readable &&
    question.status === 'running' &&
    (!question.response_language || question.response_language === locale());
  const nextDraft = !retainDraft || turn?.model_calls !== lastDraft.call ? '' : lastDraft.text;
  const draft = retainDraft ? turn?.draft || nextDraft : '';
  const newResponse =
    turn?.model_calls !== lastDraft.call ||
    !lastDraft.text ||
    Boolean(turn?.draft && !turn.draft.startsWith(lastDraft.text));
  const draftBefore = newResponse ? latestPreface : lastDraft.before;
  if (
    lastDraft.call !== (turn?.model_calls ?? -1) ||
    lastDraft.text !== draft ||
    lastDraft.before !== draftBefore
  )
    setLastDraft({ call: turn?.model_calls ?? -1, text: draft, before: draftBefore });
  const responseTurn =
    turn?.status === 'completed' &&
    question.status === 'running' &&
    !turn.draft &&
    draft &&
    !draftIsConsumed(prefaces, draft, draftBefore)
      ? { ...turn, draft }
      : turn;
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
  const early = certifiedResults(question, turn, results, live);
  const previewKey = JSON.stringify([
    turn?.calculation_previews,
    results.map((item) => [item.id, item.revision, item.calculation_preview?.expires_at]),
    live?.previews?.map((event) => [event.preview_id, event.question.revision]),
  ]);
  const now = usePreviewClock(previewKey, Boolean(turn?.calculation_previews?.length));
  const previews = now === null ? [] : calculationPreviews(question, turn, results, live, now);
  const certifiedIds = new Set(early.map((result) => result.id));
  const later = results.filter((result) => !early.some((part) => part.id === result.id));
  const batchReply = (turn?.calls.filter((call) => call.name === 'reply').length ?? 0) >= 2;
  const shown =
    !question.withheld && !turn?.withheld && (settled || ((needsChoice || batchReply) && readable))
      ? [...early, ...later]
      : early;
  const hasResult =
    previews.length > 0 ||
    shown.some(
      (result) => result.answer && ['answered', 'not_answerable'].includes(result.status),
    ) ||
    responseHost !== undefined;
  // Keep the existing request barrier when moving the reply below its results.
  const holdReply = Boolean(
    holdResults && (question.status === 'chat' || results.length > 1 || question.term_answer),
  );
  const completedDataReply = Boolean(
    question.status === 'chat' &&
    question.answer &&
    turn?.status === 'completed' &&
    (hasResult || question.parts?.length || turn.question_ids.length),
  );
  const [prefaceThrough, setPrefaceThrough] = useState<number>();
  // A restored completed reply has no observed pre-result boundary. Put its
  // explicit prefaces in history instead of inventing their original placement.
  const boundary =
    prefaceThrough ??
    (completedDataReply && !holdReply ? 0 : hasResult ? latestPreface : undefined);
  if (boundary !== undefined && prefaceThrough === undefined && !(completedDataReply && holdReply))
    setPrefaceThrough(boundary);
  const responseBelow =
    readable && ['running', 'chat'].includes(question.status) && boundary !== undefined;
  const completedUpdates =
    responseBelow && !holdReply
      ? prefaces.filter((line) => isCompletedResultUpdate(line, question, turn, boundary))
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
  const response = (
    <>
      {responseBelow && !holdReply && (
        <AnswerSlot
          {...shared}
          question={question}
          hostNote={hostNote}
          hostRefusal={hostRefusal}
          turn={responseTurn}
          live={turn?.withheld ? undefined : live}
          embedded
          responseMode="answer"
          prefaceThrough={boundary}
          showAppliedAnswer={false}
          showHistory={false}
          showProgress={!holdResults && !(turn?.status === 'completed' && needsChoice)}
          canReply={canSubmitChoice}
          picked={question.id === pickedId}
          replyFailed={replyFailedFor === question.id}
        />
      )}
      {settled &&
        turn &&
        !(holdResults && ['queued', 'running', 'waiting'].includes(turn.status)) &&
        !question.withheld &&
        !turn.withheld && (
          <AgentTurnPanel
            turn={turn}
            completedUpdates={completedUpdates}
            subject={questionLabels(question.question, shared.snapshot)}
            live={live}
            connection={shared.connection}
            onResume={() => shared.act.resume(question.id)}
            evidence={evidence.map((item) => ({
              id: item.id,
              label: questionLabels(item.question, shared.snapshot),
            }))}
            onEvidence={setEvidenceId}
          />
        )}
    </>
  );
  return (
    <div ref={timingRef} className="agent-exchange" data-turn={turn ? question.id : undefined}>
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
          (responseBelow && !turn) ||
          consolidated?.resultIds.has(question.id) ||
          (holdResults &&
            ['answered', 'not_answerable', 'failed', 'cancelled'].includes(question.status))
        }
        responseMode={responseBelow || holdReply ? 'preface' : 'all'}
        prefaceThrough={boundary}
        canReply={canSubmitChoice}
        showProgress={
          !responseBelow && !holdResults && !(turn?.status === 'completed' && needsChoice)
        }
        picked={question.id === pickedId}
        replyFailed={replyFailedFor === question.id}
        live={turn?.withheld ? undefined : live}
      />
      {requestHeader}
      {!responseBelow && requestProgress}
      {previews.map((preview) => (
        <CalculationPreview
          key={`${preview.id}:${preview.calculation_preview!.id}`}
          question={preview}
          snapshot={shared.snapshot}
        />
      ))}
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
                (!holdResults ||
                  certifiedIds.has(result.id) ||
                  ['needs_clarification', 'clarified'].includes(result.status)),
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
                <div
                  className="agent-result"
                  key={result.id}
                  data-result-id={result.id}
                  data-certified-result={certifiedIds.has(result.id) || undefined}
                >
                  {result.status === 'running' && !result.withheld && (
                    <p className="agent-result-pending-subject">
                      {questionLabels(result.question, shared.snapshot)}
                    </p>
                  )}
                  {resultSlot(result)}
                </div>
              );
            })}
          {!settled && early.length > 0 && (
            <p className="agent-results-status" role="status">
              {agentText('readyResults')}
            </p>
          )}
        </div>
      )}
      {responseBelow && requestProgress}
      {responseHost === undefined
        ? response
        : responseHost && createPortal(response, responseHost, question.id)}
      {selectedEvidence && (
        <AnswerDetailsDialog
          question={selectedEvidence}
          snapshot={shared.snapshot}
          initialTab="process"
          onAsk={shared.act.ask}
          onOpenKnowledge={shared.act.openKnowledge}
          onVerify={shared.canEdit ? () => shared.act.verify(selectedEvidence.id) : undefined}
          open
          onClose={() => setEvidenceId(null)}
          onCompare={() => shared.act.compare(selectedEvidence.id)}
        />
      )}
    </div>
  );
}
