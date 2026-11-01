import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Fragment,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { useTranslation } from 'react-i18next';
import { locale } from '../../i18n';
import { useSession } from '../../app/auth';
import { isAbsent, LoadError } from '../../components/LoadError';
import { KnowledgeMark } from '../../components/KnowledgeMark';
import { ThinkingIndicator } from '../../components/ThinkingIndicator';
import { AgentTurnPanel } from './AgentTurnPanel';
import { QuestionProgress } from './QuestionProgress';
import {
  RequestSelectionSummary,
  type SubmittedSelection,
  type SelectionDraft,
} from './RequestSelectionSummary';
import { ToEndButton, useStickToBottom } from '../../components/StickToBottom';
import type { AnalysisRun } from '../../lib/analyses';
import { answerTables } from '../../lib/answer-basis';
import { agentChat, turnActive } from '../../lib/agentChat';
import { useDraft } from '../../lib/draft';
import { transientConversationError } from '../../lib/conversation-read';
import { useModelChoice } from '../../lib/model-choice';
import { keys } from '../../lib/query-keys';
import {
  questionsApi,
  type ClarificationBatchItem,
  type ClarifyReply,
  type Question,
} from '../../lib/questions';
import type { AnswerTrace } from '../source/knowledge-search';
import { useKnowledge } from '../../lib/useKnowledge';
import { useAgentAvailability } from '../../lib/useAgentAvailability';
import { AnswerDesk } from './AnswerDesk';
import type { SlotActions } from './AnswerSlot';
import { AgentExchange } from './AgentExchange';
import { RequestResults } from './RequestResults';
import { orderRequestResults, requestResultGroups } from './request-results';
import { exchangesOf } from './agent-thread';
import { acknowledgedChoices } from './acknowledged-choices';
import { clarificationOffer, isPendingClarification } from './clarification-batch';
import { createConversationProgressIndex } from './conversation-progress';
import { requestFamilies } from './request-families';
import { useRequestChoiceHosts } from './useRequestChoiceHosts';
import { ChoiceDrafts, type DiscardedChoiceDraft } from './ChoiceDrafts';
import { ConversationProgress } from './ConversationProgress';
import { ConversationActivity, HistoryHost } from './ConversationActivity';
import { useConversationInUrl } from './conversation-url';
import { ConversationMenu } from './ConversationMenu';
import { examples, stoppableOf } from './question-thread';
import { QuestionComposer } from './QuestionComposer';
import { StartPath, type StartWith } from './StartPath';
import { useSteward } from './StewardDock';
import { useQuestionLifecycle } from './useQuestionLifecycle';
import { useAnswerDesk, useArrivalNews } from './useThreadScreen';
import './conversation-refresh.css';

/**
 * The conversation on the project page: its thread of answers (or, before one, the way to
 * begin), the box a question is written in, the desk an answer opens on, and the menu of
 * conversations. The questions' lifecycle is useQuestionLifecycle; this draws them.
 */
export function Conversation({
  arriving,
  projectId,
  enabled,
  documentReady = false,
  hasDocuments = false,
  sourceCount,
  sourcesKnown,
  running,
  canEdit,
  canConnect,
  onStart,
  onAskReady,
  onOpenKnowledge,
  onTrace,
}: {
  /** The page is still being read: it is in its places, not yet shown. */
  arriving: boolean;
  projectId: string;
  enabled: boolean;
  documentReady?: boolean;
  hasDocuments?: boolean;
  /** How many sources the project has, and an analysis under way: for its first steps. */
  sourceCount: number;
  /** Whether its sources have been read yet: until then, nothing is said of what it lacks. */
  sourcesKnown: boolean;
  running: AnalysisRun | undefined;
  /** Who may join data to the project (an editor). */
  canConnect: boolean;
  onStart: (how: StartWith) => void;
  /** Given the way to ask a question here, for what asks from elsewhere on the page. */
  onAskReady?: (ask: (question: string) => void) => void;
  /** The tables an answer was counted from, while it is pointed at or focused (null after). */
  onTrace: (tables: Set<string> | null) => void;
  /** Editors confirm answers into examples. */
  canEdit: boolean;
  /** Opens the knowledge graph, lit with what an answer was counted from when given. */
  onOpenKnowledge: (trace?: AnswerTrace) => void;
}) {
  const { t } = useTranslation('project');
  const choiceOwnerKey = useSession().name;
  const language = locale();
  const queryClient = useQueryClient();
  const knowledge = useKnowledge(projectId);
  const [current, setCurrent] = useConversationInUrl();
  // What is being written is kept for this tab, per conversation (lib/draft).
  const [text, setText] = useDraft(`knoria-draft:${projectId}:${current ?? 'new'}`);
  const openSteward = useSteward();
  // The models a question may be answered with, and whether one may be stopped: the API's.
  const options = useQuery({
    queryKey: [
      ...keys.questionOptions(projectId),
      documentReady,
      knowledge.data?.snapshot.tables.length === 0,
    ],
    queryFn: ({ signal }) => questionsApi.options(projectId, signal),
    enabled,
    staleTime: Infinity,
    retry: false,
  });
  const [model, chooseModel] = useModelChoice(options.data);
  // Only a successful old API response may use the compatibility setting.
  // An unavailable routing decision must never fall back to a guessed route.
  const routeReady = options.isSuccess;
  const useAgent = routeReady && (options.data.agent_chat ?? agentChat());
  const {
    conversations,
    questions,
    thread,
    pending,
    cards,
    follow,
    unfollow,
    forgetSent,
    ask,
    reply,
    stop,
    remember,
    compare,
    verify,
    turns,
    resume,
    connections,
    live,
    readUnavailable,
    readError,
    accessEpoch,
  } = useQuestionLifecycle({ projectId, enabled, current, setCurrent, model, setText, useAgent });
  const availability = useAgentAvailability(projectId, current, useAgent && enabled);
  const { hosts: choiceHosts, refFor: choiceHostRef } = useRequestChoiceHosts();
  const [historyHost, setHistoryHost] = useState<HTMLDivElement | null>(null);
  const last = thread.at(-1);
  const shownThread = useMemo(() => acknowledgedChoices(thread, turns), [thread, turns]);
  const [submittedSelections, setSubmittedSelections] = useState<
    Record<string, SubmittedSelection[]>
  >({});
  const [draftSelections, setDraftSelections] = useState<Record<string, SelectionDraft[]>>({});
  const selectionBucket = JSON.stringify([choiceOwnerKey, projectId, current]);
  const discardChoiceDrafts = useCallback(
    (entries: DiscardedChoiceDraft[]) => {
      setDraftSelections((previous) => {
        let next = previous;
        for (const entry of entries) {
          const bucket = JSON.stringify([choiceOwnerKey, entry.projectId, entry.conversationId]);
          const kept = (next[bucket] ?? []).filter(
            (draft) => draft.questionId !== entry.questionId || draft.signature !== entry.signature,
          );
          if (kept.length !== (next[bucket]?.length ?? 0)) next = { ...next, [bucket]: kept };
        }
        return next;
      });
    },
    [choiceOwnerKey],
  );
  const exchanges = useMemo(() => exchangesOf(shownThread, turns), [shownThread, turns]);
  const progressIndex = useMemo(
    () => createConversationProgressIndex(shownThread, turns),
    [shownThread, turns],
  );
  const progress = useMemo(() => progressIndex.read(), [progressIndex]);
  const familyLayout = useMemo(
    () => requestFamilies(shownThread, exchanges, progressIndex),
    [shownThread, exchanges, progressIndex],
  );
  const activeFamily = progress?.requestIds
    ?.map((id) => familyLayout.byQuestion.get(id))
    .find((family) => family !== undefined);
  const revealFamily = activeFamily?.progress?.pending.length
    ? activeFamily
    : familyLayout.families.findLast((family) => family.progress?.pending.length);
  const choiceHost = choiceHosts.get((revealFamily ?? activeFamily)?.owner.id ?? '') ?? null;
  const choiceFamily = familyLayout.families
    .filter((family) => family.progress?.pending.length)
    .flatMap((family) => family.requestIds)
    .join('\0');
  const questionOrder = useMemo(() => {
    const ids = new Set(choiceFamily ? choiceFamily.split('\0') : []);
    const choices = shownThread.filter(
      (question) =>
        ids.has(question.id) && ['needs_clarification', 'clarified'].includes(question.status),
    );
    return new Map(
      orderRequestResults(choices, shownThread).map((question, index) => [question.id, index]),
    );
  }, [shownThread, choiceFamily]);
  const heldRequestIds = familyLayout.heldIds;
  const hasPendingChoices = shownThread.some(isPendingClarification);
  const localAgentBusy = turns.some(turnActive);
  const requestWorking = Boolean(
    progress?.running.length ||
    progress?.preparing ||
    localAgentBusy ||
    ask.isPending ||
    reply.isPending,
  );
  const clarificationBusy = readUnavailable || availability.busy || requestWorking;
  const resultGroups = useMemo(
    () =>
      requestResultGroups(shownThread, turns, exchanges, progress, requestWorking, progressIndex),
    [shownThread, turns, exchanges, progress, requestWorking, progressIndex],
  );
  const consolidated = useMemo(
    () => ({
      resultIds: new Set(resultGroups.flatMap((group) => [...group.plan.resultIds])),
      conditionIds: new Set(resultGroups.flatMap((group) => [...group.plan.conditionIds])),
    }),
    [resultGroups],
  );
  const activeProgressTurn = turns.findLast(
    (turn) => progress?.requestIds?.includes(turn.id) && turnActive(turn),
  );
  const activeProgressQuestion = progress?.running[0];
  const answered = thread.filter(
    (q) => q.status === 'answered' && q.answer && !heldRequestIds.has(q.id),
  );
  const { onDesk, deskOpen, closeDesk, pick, openDesk } = useAnswerDesk(answered, follow, unfollow);
  const arrivalBoundary = useMemo(
    () => [projectId, current, accessEpoch],
    [projectId, current, accessEpoch],
  );
  const told = useArrivalNews(
    exchanges.map((exchange) => exchange.question),
    follow,
    arrivalBoundary,
  );
  const trace = (question: Question) =>
    question.answer && question.status === 'answered'
      ? onTrace(new Set(answerTables(question.answer)))
      : undefined;
  // Followed while the reader is at the end; scrolled up, it stays where they read.
  const {
    attach: followThread,
    atEnd,
    toEnd,
  } = useStickToBottom<HTMLDivElement>([
    choiceHost,
    historyHost,
    thread.length,
    last?.status,
    last?.answer,
    turns.map((turn) => `${turn.id}:${turn.revision}:${turn.draft ?? ''}`).join('|'),
    Object.entries(live)
      .map(
        ([id, turn]) =>
          `${id}:${turn.progress?.sequence ?? 0}:${turn.ready.length}:${turn.narration?.at(-1)?.sequence ?? 0}:${turn.narration?.at(-1)?.text ?? ''}`,
      )
      .join('|'),
  ]);
  const pendingChoiceKey = shownThread
    .filter(isPendingClarification)
    .map((question) => question.id)
    .sort()
    .join('|');
  const revealedChoices = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (!hasPendingChoices) {
      revealedChoices.current = undefined;
      return;
    }
    if (clarificationBusy || !choiceHost?.childElementCount) return;
    const key = `${current}:${pendingChoiceKey}`;
    if (revealedChoices.current === key) return;
    const reveal = revealedChoices.current === undefined || atEnd;
    revealedChoices.current = key;
    if (!reveal) return;
    const scroller = choiceHost.closest<HTMLElement>('.question-thread');
    if (!scroller) return;
    const inset = parseFloat(getComputedStyle(scroller).scrollPaddingTop) || 0;
    scroller.scrollTop +=
      choiceHost.getBoundingClientRect().top - scroller.getBoundingClientRect().top - inset;
  }, [choiceHost, current, pendingChoiceKey, hasPendingChoices, clarificationBusy, atEnd]);
  // Resolve the remembered model before the first send, including quick Enter or a
  // suggestion click while MCP is still loading the available models.
  const ready =
    enabled &&
    !readUnavailable &&
    ((knowledge.isSuccess && (!hasDocuments || Boolean(knowledge.data?.snapshot.tables.length))) ||
      (useAgent && (knowledge.isSuccess || documentReady))) &&
    routeReady;
  // No source yet, or no knowledge applied from them yet.
  const starting = !hasDocuments && (!enabled || (knowledge.isError && isAbsent(knowledge.error)));
  // One question at a time: the next waits for this one's answer.
  const answering =
    availability.busy ||
    ask.isPending ||
    reply.isPending ||
    thread.some((q) => q.status === 'running');
  // Gather all outstanding questions before opening the next selection step.
  const stoppable = stoppableOf(thread, options.data?.stop);
  const send = (question: string) => {
    if (ready && question.trim() && !answering) {
      toEnd();
      ask.mutate(question.trim());
    }
  };
  // What a card does, through one stable object: a card is drawn again only when its own
  // question changes, not on every keystroke in the box or every poll of another answer.
  const previewSelection = (id: string, answer: ClarifyReply | undefined) => {
    if (!routeReady || clarificationBusy) return;
    const source = shownThread.find(
      (question) => question.id === id && question.conversation_id === current,
    );
    const offer = source && clarificationOffer(source);
    if (!source || !offer) return;
    setDraftSelections((previous) => {
      const next = new Map(
        (previous[selectionBucket] ?? []).map((item) => [item.questionId, item]),
      );
      next.set(id, {
        questionId: id,
        conversationId: source.conversation_id,
        reply: answer,
        signature: offer.signature,
      });
      return { ...previous, [selectionBucket]: [...next.values()] };
    });
  };
  const captureSubmittedSelections = (replies: { id: string; answer: ClarifyReply }[]) => {
    const sentIds = new Set(replies.map((item) => item.id));
    setDraftSelections((previous) => ({
      ...previous,
      [selectionBucket]: (previous[selectionBucket] ?? []).filter(
        (item) => !sentIds.has(item.questionId),
      ),
    }));
    const submittedAt = new Date().toISOString();
    const selections = replies.flatMap(({ id, answer }) => {
      const source = shownThread.find(
        (question) => question.id === id && question.conversation_id === current,
      );
      const offer = source && clarificationOffer(source);
      return source && offer
        ? [
            {
              questionId: source.id,
              conversationId: source.conversation_id,
              reply: answer,
              submittedAt,
              signature: offer.signature,
            },
          ]
        : [];
    });
    if (!selections.length) return;
    setSubmittedSelections((previous) => {
      const latest = new Map(
        (previous[selectionBucket] ?? []).map((selection) => [selection.questionId, selection]),
      );
      for (const selection of selections) latest.set(selection.questionId, selection);
      return { ...previous, [selectionBucket]: [...latest.values()] };
    });
  };
  const replyWhenReady = (id: string, answer: ClarifyReply) => {
    if (routeReady && !clarificationBusy) {
      captureSubmittedSelections([{ id, answer }]);
      reply.mutate({ id, answer });
    }
  };
  const replyBatchWhenReady = (batch: ClarificationBatchItem[]) => {
    const first = batch[0];
    if (first && useAgent && routeReady && !clarificationBusy) {
      captureSubmittedSelections(
        batch.map((item) => ({ id: item.question_id, answer: item.reply })),
      );
      reply.mutate({ id: first.question_id, answer: first.reply, batch });
    }
  };
  const resumeWhenReady = (id: string) => {
    if (routeReady) resume(id);
  };
  const latest = useRef({
    trace,
    openDesk,
    send,
    onOpenKnowledge,
    resume: resumeWhenReady,
    reply: replyWhenReady,
    replyBatch: replyBatchWhenReady,
    preview: previewSelection,
  });
  useLayoutEffect(() => {
    latest.current = {
      trace,
      openDesk,
      send,
      onOpenKnowledge,
      resume: resumeWhenReady,
      reply: replyWhenReady,
      replyBatch: replyBatchWhenReady,
      preview: previewSelection,
    };
  });
  const act = useMemo<SlotActions>(
    () => ({
      trace: (question) => latest.current.trace(question),
      untrace: () => onTrace(null),
      openDesk: (id) => latest.current.openDesk(id),
      reply: (id, answer) => latest.current.reply(id, answer),
      replyBatch: (items) => latest.current.replyBatch(items),
      preview: (id, answer) => latest.current.preview(id, answer),
      remember: (id, index) => remember.mutate({ id, index }),
      compare: (id) => compare.mutate(id),
      verify: (id) => verify.mutate(id),
      openKnowledge: (trace) => latest.current.onOpenKnowledge(trace),
      ask: (question) => latest.current.send(question),
      resume: (id) => latest.current.resume(id),
      discuss: (question, seed) =>
        openSteward({
          about: { kind: 'question', id: question.id, title: question.question },
          seed,
        }),
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- mutate and the callers are stable
    [],
  );
  const suggestions = useMemo(
    () => examples(knowledge.data?.snapshot, language),
    [knowledge.data?.snapshot, language],
  );
  // What asks from elsewhere on the page (a table explored in the sources) asks here.
  useEffect(() => {
    onAskReady?.(send);
  });

  // Not read yet, the page or this conversation: neither the way to begin nor a greeting,
  // only that it comes.
  const unread =
    arriving ||
    (!sourcesKnown && !documentReady) ||
    (enabled && knowledge.isPending && !documentReady) ||
    Boolean(current && questions.isPending && !pending);
  const showRefreshFailure = Boolean(
    current &&
    questions.isError &&
    !readUnavailable &&
    thread.length &&
    transientConversationError(questions.error),
  );
  const showReadError = Boolean(
    current &&
    !unread &&
    (readUnavailable || (questions.isError && !showRefreshFailure && !pending)),
  );
  return (
    <ChoiceDrafts
      key={choiceOwnerKey}
      projectId={projectId}
      questions={shownThread}
      onDiscard={discardChoiceDrafts}
    >
      <HistoryHost.Provider value={historyHost}>
        <section
          className="question-main"
          aria-label={t('page.conversation')}
          data-desk={deskOpen || undefined}
        >
          {showReadError ? (
            <div className="question-thread">
              <LoadError error={readError} onRetry={() => void questions.refetch()} />
            </div>
          ) : unread || thread.length === 0 ? (
            <div className="question-welcome" data-unread={unread || undefined}>
              {conversations.isError && (
                <LoadError
                  error={conversations.error}
                  compact
                  onRetry={() => void conversations.refetch()}
                />
              )}
              {unread || !starting ? (
                // While it is read, the mark draws itself where it will rest, the words of the
                // greeting already in their places for when it settles.
                <>
                  <KnowledgeMark className="question-mark" drawing={unread} />
                  <h1 aria-hidden={unread || undefined}>{t('page.welcome')}</h1>
                  <p aria-hidden={unread || undefined}>{t('page.welcomeCaption')}</p>
                  {unread && (
                    <p className="visually-hidden" role="status">
                      {t('page.loadingProject')}
                    </p>
                  )}
                </>
              ) : (
                // Nothing known yet: the way to a first answer, not a greeting.
                <StartPath
                  sources={sourceCount}
                  running={running}
                  canEdit={canConnect}
                  onStart={onStart}
                />
              )}
              {/* Its row kept while the page is read, so the chips coming do not move the mark. */}
              {(unread || !starting || ready) && (
                <div className="question-examples">
                  {ready &&
                    !unread &&
                    suggestions.map((example, i) => (
                      <button
                        key={example}
                        type="button"
                        className="glass"
                        style={{ ['--i' as string]: i }}
                        onClick={() => send(example)}
                      >
                        {example}
                      </button>
                    ))}
                </div>
              )}
            </div>
          ) : (
            <div
              ref={followThread}
              className="question-thread"
              data-has-choices={hasPendingChoices || undefined}
              data-compact-history
            >
              {exchanges.map((exchange) => {
                const family = familyLayout.byQuestion.get(exchange.question.id);
                const ownsFamily = family?.owner.id === exchange.question.id;
                return (
                  <Fragment key={cards[exchange.question.id] ?? exchange.question.id}>
                    <AgentExchange
                      exchange={exchange}
                      holdResults={heldRequestIds.has(exchange.question.id)}
                      consolidated={consolidated}
                      questionOrder={questionOrder}
                      choiceHost={family ? (choiceHosts.get(family.owner.id) ?? null) : null}
                      choiceHostRef={ownsFamily ? choiceHostRef(family.owner.id) : undefined}
                      choicesHidden={clarificationBusy}
                      requestHeader={
                        ownsFamily ? (
                          <>
                            {!turns.some(
                              (turn) => turn.withheld && family.requestIds.includes(turn.id),
                            ) && (
                              <RequestSelectionSummary
                                questions={family.questions}
                                requestIds={family.requestIds}
                                submitted={submittedSelections[selectionBucket]}
                                drafts={draftSelections[selectionBucket]}
                                snapshot={knowledge.data?.snapshot}
                              />
                            )}
                            {family === activeFamily && requestWorking && (
                              <div className="request-work">
                                {activeProgressTurn ? (
                                  <AgentTurnPanel
                                    turn={activeProgressTurn}
                                    live={live[activeProgressTurn.id]}
                                    connection={connections[activeProgressTurn.id]}
                                    forceActive
                                    onResume={() => resume(activeProgressTurn.id)}
                                  />
                                ) : activeProgressQuestion ? (
                                  <QuestionProgress
                                    since={activeProgressQuestion.asked_at}
                                    stage={activeProgressQuestion.stage}
                                    step={activeProgressQuestion.step}
                                  />
                                ) : (
                                  <ThinkingIndicator activity={t('progress.working')} />
                                )}
                              </div>
                            )}
                          </>
                        ) : undefined
                      }
                      connection={connections[exchange.question.id]}
                      live={live[exchange.question.id]}
                      pickedId={onDesk?.id}
                      replying={clarificationBusy}
                      batchReplies={useAgent}
                      replyFailedFor={reply.isError ? reply.variables?.id : undefined}
                      canEdit={canEdit}
                      suggestions={suggestions}
                      snapshot={knowledge.data?.snapshot}
                      act={act}
                    />
                    {resultGroups
                      .filter((group) => group.afterId === exchange.question.id)
                      .map((group) => (
                        <RequestResults
                          key={group.id}
                          plan={group.plan}
                          pickedId={onDesk?.id}
                          replying={clarificationBusy}
                          canEdit={canEdit}
                          suggestions={suggestions}
                          snapshot={knowledge.data?.snapshot}
                          act={act}
                        />
                      ))}
                  </Fragment>
                );
              })}
              <ConversationActivity key={current} onHost={setHistoryHost} />
              <ToEndButton shown={!atEnd && !hasPendingChoices} onClick={toEnd} />
            </div>
          )}
          <p className="visually-hidden" role="status">
            {readUnavailable ? '' : told}
          </p>
          <div className="question-compose-area" data-conversation={Boolean(current) || undefined}>
            {showRefreshFailure && (
              <div className="conversation-refresh" role="status">
                <span>{t('page.refreshFailed')}</span>
                <button
                  type="button"
                  disabled={questions.isFetching}
                  onClick={() => void questions.refetch()}
                >
                  {t(questions.isFetching ? 'page.refreshing' : 'page.refreshRetry')}
                </button>
              </div>
            )}
            {options.isError && (
              <LoadError error={options.error} onRetry={() => void options.refetch()} compact />
            )}
            {!unread && !readUnavailable && (
              <ConversationProgress
                progress={progress}
                onViewAnswer={openDesk}
                canChoose={routeReady && !clarificationBusy}
              />
            )}
            <QuestionComposer
              arriving={arriving}
              ready={ready}
              answering={answering}
              followUp={Boolean(current)}
              busyNotice={
                availability.busy && !localAgentBusy ? t('page.otherResponse') : undefined
              }
              text={text}
              onText={setText}
              onSend={send}
              error={ask.isError || reply.isError ? (ask.error ?? reply.error) : null}
              models={options.data?.models ?? []}
              model={model}
              onChooseModel={chooseModel}
              stoppable={stoppable}
              stopping={stop.isPending}
              onStop={(id) => stop.mutate(id)}
            />
          </div>
        </section>
      </HistoryHost.Provider>
      {!readUnavailable && (
        <AnswerDesk
          answered={answered}
          picked={onDesk}
          snapshot={knowledge.data?.snapshot}
          onPick={pick}
          onAsk={send}
          onOpenKnowledge={onOpenKnowledge}
          open={deskOpen}
          onClose={closeDesk}
        />
      )}
      <ConversationMenu
        key={readUnavailable ? 'blocked' : 'readable'}
        projectId={projectId}
        ready={!arriving && (!enabled || !conversations.isPending)}
        conversations={conversations.data?.conversations ?? []}
        current={current}
        onPick={setCurrent}
        onNew={() => {
          setCurrent(null);
          forgetSent();
          setText('');
        }}
        onDeleted={({ id }) => {
          // The one open now gone: a new, empty conversation in its place.
          if (id === current) {
            setCurrent(null);
            forgetSent();
            setText('');
          }
          queryClient.removeQueries({ queryKey: keys.conversation(projectId, id) });
          queryClient.removeQueries({ queryKey: keys.agentTurns(projectId, id) });
          void queryClient.invalidateQueries({
            queryKey: keys.conversations(projectId),
            exact: true,
          });
        }}
      />
    </ChoiceDrafts>
  );
}
