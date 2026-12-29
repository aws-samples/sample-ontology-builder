import { useState, type ComponentProps, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { locale } from '../../i18n';
import { outcomeOfAnswer } from '../../lib/answer-quality';
import { ChevronDown, MessageSquareReply } from 'lucide-react';
import type { Question } from '../../lib/questions';
import type { LiveTurn } from '../../lib/agentProgress';
import type { AgentConnection, AgentTurn } from '../../lib/agentChat';
import type { Exchange } from './agent-thread';
import { needsWording } from './AnswerWording';
import { ReportResults, ReportSource } from './AnswerReport';
import { AnswerCopy } from './AnswerCopy';
import type { AnswerParts } from './answer-copy';
import { AnswerSlot } from './AnswerSlot';
import { hasAnswerDetails } from './answer-details';
import { AgentCalculationContext, AgentTurnPanel } from './AgentTurnPanel';
import { ClarificationGroup } from './ClarificationGroup';
import { clarificationOffer, isPendingClarification } from './clarification-batch';
import { questionLabels } from './question-labels';
import { repeatedNotice } from './host-reply';
import { emptyResultItems } from './result-summary';
import { EmptyResults } from './EmptyResults';
import type { RequestResultsPlan } from './request-results';
import { certifiedResults } from './certified-results';
import { useResponseTiming } from './useResponseTiming';
import { calculationPreviews } from './calculation-previews';
import { CalculationPreview } from './CalculationPreview';
import { cardTable, type DrawnTable } from './drawn-tables';
import { DrawnTables } from './RepeatedTables';
import { reportTables, StoredReport } from './StoredReport';
import { CalculationResults } from './CalculationResults';
import { usePreviewClock } from './usePreviewClock';
import { draftIsConsumed, publicNarration } from './AgentResponse';
import { documentAnswerPassages } from './document-references';
import { CompletedCalculation } from './CurrentCalculation';

type Shared = Pick<
  ComponentProps<typeof AnswerSlot>,
  'replying' | 'canEdit' | 'suggestions' | 'snapshot' | 'act' | 'connection'
>;

/**
 * Progress and earlier narration keep their places. New prose follows results,
 * so explaining a visible number cannot push that number down the page.
 */
export function AgentExchange({
  exchange: { question, turn, results: children },
  summaryResults,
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
  ownsRequestProgress = false,
  requestChoosing = false,
  requestWork,
  responseHost,
  groupAnswer,
  consolidated,
  questionOrder,
  ...shared
}: Shared & {
  exchange: Exchange;
  summaryResults?: Question[];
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
  ownsRequestProgress?: boolean;
  /** The request this exchange owns waits on the person's choice, not on results. */
  requestChoosing?: boolean;
  requestWork?: {
    turn?: AgentTurn;
    question?: Question;
    live?: LiveTurn;
    connection?: AgentConnection;
  };
  /** Consolidated requests place each reply after the shared result cards. */
  responseHost?: HTMLElement | null;
  /** The whole answer of a consolidated request, on the last exchange it was asked in. */
  groupAnswer?: AnswerParts;
  consolidated?: Pick<RequestResultsPlan, 'resultIds' | 'conditionIds'>;
  questionOrder?: ReadonlyMap<string, number>;
}) {
  const { t } = useTranslation('project');
  const results = summaryResults ?? children;
  const { t: agentText } = useTranslation('agent');
  const [groupedIds, setGroupedIds] = useState<string[]>([]);
  const runningTurn =
    turn &&
    (requestWork || question.status === 'running' || ['queued', 'running'].includes(turn.status))
      ? turn.id
      : null;
  const [observedTurn, setObservedTurn] = useState(runningTurn);
  if (runningTurn && runningTurn !== observedTurn) setObservedTurn(runningTurn);
  const persistentProgress = Boolean(
    turn && (!holdResults || ownsRequestProgress) && !question.withheld && !turn.withheld,
  );
  // Resolve the selected ID from current stored answers, never a cached result-ready event.
  const evidence =
    !holdResults && !question.withheld && !turn?.withheld
      ? [...new Map([question, ...results].map((item) => [item.id, item])).values()].filter(
          hasAnswerDetails,
        )
      : [];
  // Its steps are read in an answer's 자세히 보기: the first calculation with details, or
  // the reply itself when it answered from documents.
  const progressOn =
    evidence[0]?.id ??
    (!question.withheld && documentAnswerPassages(question, turn).length ? question.id : undefined);
  const openProgress = progressOn ? () => shared.act.openDesk(progressOn, 'process') : undefined;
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
  const awaitingResults =
    holdResults &&
    settled &&
    turn?.status !== 'waiting' &&
    !needsChoice &&
    !requestChoosing &&
    !requestWork;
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
  const repeated = readable ? repeatedNotice(question, turn, results) : {};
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
    shown.some(
      (result) => result.answer && ['answered', 'not_answerable'].includes(result.status),
    ) || responseHost !== undefined;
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
  // Only a restored reply lacks an observed pre-result boundary. A turn watched
  // live keeps its preface even when the first result arrives with completion.
  const boundary =
    prefaceThrough ??
    (completedDataReply && !holdReply
      ? observedTurn === turn?.id
        ? latestPreface
        : 0
      : hasResult
        ? latestPreface
        : undefined);
  if (boundary !== undefined && prefaceThrough === undefined && !(completedDataReply && holdReply))
    setPrefaceThrough(boundary);
  const responseBelow =
    readable && ['running', 'chat'].includes(question.status) && boundary !== undefined;
  const pendingIds = shown
    .filter((result) => isPendingClarification(result) && clarificationOffer(result))
    .map((result) => result.id);
  // Several are answered together, reviewed once. One alone is answered in its own card: there
  // is nothing to step through or to look over again. A group stays one while the server
  // acknowledges its answers one by one.
  const groupIds =
    batchReplies && shared.act.replyBatch && (pendingIds.length >= 2 || groupedIds.length)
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
  const compact = empties.length > 1 && early.length === 0;
  const emptyIds = new Set(compact ? empties.map((item) => item.question.id) : []);
  // The final prose the reply shows under its results, once it is settled.
  const proseBelow =
    responseBelow && !holdReply && turn?.status === 'completed' && question.status === 'chat'
      ? (question.answer?.message ?? '')
      : '';
  const fold = Boolean(
    summaryResults &&
    proseBelow.trim() &&
    !holdResults &&
    !requestWork &&
    !requestChoosing &&
    responseHost === undefined &&
    shown.length === results.length &&
    shown.every((item) => results.includes(item)),
  );
  // When there is no readable summary, keep each answer attached to its
  // question. The same column labels can stand for different conditions.
  const originalTables =
    fold &&
    Boolean(
      !proseBelow.includes('|') ||
      needsWording(question, locale()) ||
      (question.response_language && question.response_language !== locale()) ||
      turn?.published_sections?.length ||
      repeated.hostNote ||
      repeated.hostRefusal,
    );
  // The results shown one by one, each in a card of its own.
  const cards = shown.filter(
    (result) =>
      !groupIds.includes(result.id) &&
      !consolidated?.resultIds.has(result.id) &&
      (!holdResults ||
        certifiedIds.has(result.id) ||
        ['needs_clarification', 'clarified'].includes(result.status)),
  );
  // What stands above the reply as a table already: a table it writes again waits folded. A
  // report the reply itself is drawn as (AnswerReport) knows what it draws.
  const drawn: DrawnTable[] = !fold
    ? cards.flatMap((result) =>
        emptyIds.has(result.id) ? [] : (cardTable(result, shared.snapshot, locale()) ?? []),
      )
    : originalTables
      ? reportTables(results, shared.snapshot)
      : [];
  const labelResults =
    fold ||
    (readable &&
      proseBelow.trim() &&
      !holdResults &&
      responseHost === undefined &&
      shown.length > 1 &&
      shown.every(
        (q) =>
          q.status === 'answered' &&
          q.answer?.status === 'answered' &&
          outcomeOfAnswer(q.answer) === 'answered' &&
          !q.withheld &&
          !q.projection_scope &&
          !q.cancel_requested,
      ));
  const resultSlot = (result: Question) => (
    <AnswerSlot
      {...shared}
      question={result}
      proseBelow={proseBelow}
      choiceHost={choiceHost}
      showAppliedAnswer={!applied.size && !consolidated?.conditionIds.has(result.id)}
      canReply={canSubmitChoice}
      embedded
      picked={result.id === pickedId}
      replyFailed={replyFailedFor === result.id}
      // Beside other results, which of them it asks about.
      askedAbout={results.length > 1 ? questionLabels(result.question, shared.snapshot) : undefined}
    />
  );
  // An answer can be copied once it is whole. A consolidated request's is whole only with
  // its last reply, after the shared results.
  const whole: AnswerParts | undefined =
    groupAnswer ??
    (responseHost === undefined && settled && !holdResults && !requestWork
      ? {
          exchanges: [{ question, turn, results }],
          results: [question, ...shown],
          snapshot: shared.snapshot,
        }
      : undefined);
  const copy = whole &&
    turn?.status !== 'waiting' &&
    question.status !== 'running' &&
    !question.withheld &&
    !turn?.withheld && <AnswerCopy {...whole} />;
  const response = (
    <DrawnTables.Provider value={drawn}>
      {responseBelow && !holdReply && (
        <AnswerSlot
          {...shared}
          question={question}
          {...repeated}
          turn={responseTurn}
          live={turn?.withheld ? undefined : live}
          embedded
          responseMode="answer"
          prefaceThrough={fold ? 0 : boundary}
          showAppliedAnswer={false}
          showHistory={false}
          showProgress={
            !persistentProgress && !holdResults && !(turn?.status === 'completed' && needsChoice)
          }
          canReply={canSubmitChoice}
          picked={question.id === pickedId}
          replyFailed={replyFailedFor === question.id}
        />
      )}
      {settled &&
        !persistentProgress &&
        turn &&
        !(holdResults && ['queued', 'running', 'waiting'].includes(turn.status)) &&
        !question.withheld &&
        !turn.withheld && (
          <AgentTurnPanel
            turn={turn}
            live={live}
            connection={shared.connection}
            onResume={() => shared.act.resume(question.id)}
            onOpenProgress={openProgress}
          />
        )}
    </DrawnTables.Provider>
  );
  // The work comes last, under all it has shown (its words, the results as they arrive, the
  // reply): read top to bottom, in the order it happened. Settled, its one line stays there,
  // under the reply, and what can be done with the answer comes with it.
  const end = (
    <>
      {persistentProgress && turn && (
        <AgentTurnPanel
          persistent
          turn={
            question.cancel_requested
              ? { ...(requestWork?.turn ?? turn), cancel_requested: true }
              : requestChoosing && !requestWork && turn.status === 'completed'
                ? // Said as waiting for the choice, never as loading or done.
                  { ...turn, status: 'waiting' }
                : (requestWork?.turn ?? turn)
          }
          forceActive={
            awaitingResults ||
            Boolean(requestWork) ||
            (question.status === 'running' && turn.status === 'completed' && !needsChoice)
          }
          awaitingResults={awaitingResults}
          workQuestion={requestWork?.question}
          previewContent={
            previews.length > 0 &&
            previews.map((preview) => (
              <CalculationPreview
                key={`${preview.id}:${preview.calculation_preview!.id}`}
                question={preview}
                snapshot={shared.snapshot}
              />
            ))
          }
          live={requestWork ? requestWork.live : live}
          connection={requestWork ? requestWork.connection : shared.connection}
          onResume={() => shared.act.resume(requestWork?.turn?.id ?? question.id)}
          onOpenProgress={openProgress}
          beside={copy}
        />
      )}
      {!(persistentProgress && turn) && copy}
    </>
  );
  return (
    <div ref={timingRef} className="agent-exchange" data-turn={turn ? question.id : undefined}>
      <AnswerSlot
        {...shared}
        question={question}
        {...repeated}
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
        prefaceThrough={fold ? 0 : boundary}
        canReply={canSubmitChoice}
        showProgress={
          !persistentProgress &&
          !responseBelow &&
          !holdResults &&
          !(turn?.status === 'completed' && needsChoice)
        }
        picked={question.id === pickedId}
        replyFailed={replyFailedFor === question.id}
        live={turn?.withheld ? undefined : live}
      />

      {!fold && persistentProgress && turn && readable && (
        <AgentCalculationContext
          turn={requestWork?.turn ?? turn}
          active={awaitingResults || Boolean(requestWork) || question.status === 'running'}
          results={shown}
          snapshot={shared.snapshot}
        />
      )}
      {!fold && !persistentProgress && turn?.status === 'completed' && readable && !holdResults && (
        <CompletedCalculation questions={shown} snapshot={shared.snapshot} />
      )}
      {requestHeader}
      {!persistentProgress && !responseBelow && requestProgress}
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
      {fold &&
        (originalTables ? (
          <>
            <StoredReport results={results} snapshot={shared.snapshot} />
            {response}
          </>
        ) : (
          <ReportSource.Provider value={{ snapshot: shared.snapshot }}>
            <ReportResults.Provider value={results}>{response}</ReportResults.Provider>
          </ReportSource.Provider>
        ))}
      {shown.length > 0 && (
        <CalculationResults
          fold={fold}
          snapshot={shared.snapshot}
          results={shown}
          basis={<CompletedCalculation questions={shown} snapshot={shared.snapshot} />}
        >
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
            {cards.map((result) => {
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
                  {labelResults && (
                    <h3 className="request-result-title">
                      {questionLabels(result.question, shared.snapshot)}
                    </h3>
                  )}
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
        </CalculationResults>
      )}
      {!persistentProgress && responseBelow && requestProgress}
      {responseHost === undefined
        ? !fold && response
        : responseHost && createPortal(response, responseHost, question.id)}
      {groupAnswer ? responseHost && createPortal(end, responseHost, `${question.id}:end`) : end}
    </div>
  );
}
