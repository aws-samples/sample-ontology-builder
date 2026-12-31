import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Fragment,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { useTranslation } from 'react-i18next';
import { locale } from '../../i18n';
import { useSession } from '../../app/auth';
import { isAbsent, LoadError } from '../../components/LoadError';
import { KnowledgeMark } from '../../components/KnowledgeMark';
import { ThinkingIndicator } from '../../components/ThinkingIndicator';
import { AgentTurnPanel } from './AgentTurnPanel';
import { QuestionProgress } from './QuestionProgress';
import { RequestSelectionSummary, type SubmittedSelection } from './RequestSelectionSummary';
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
import { useAgentWake } from '../../lib/useAgentWake';
import { AnswerExplorer, DESK_COVERS_PX, type AnswerExplorerTab } from './AnswerExplorer';
import { documentAnswerPassages } from './document-references';
import type { SlotActions } from './AnswerSlot';
import { AgentExchange } from './AgentExchange';
import { canSummarize, reportsAll } from './CalculationResults';
import { RequestResults } from './RequestResults';
import { inQuestionOrder, orderRequestResults, requestResultGroups } from './request-results';
import { exchangesOf } from './agent-thread';
import { acknowledgedChoices } from './acknowledged-choices';
import { clarificationOffer, isPendingClarification } from './clarification-batch';
import { createConversationProgressIndex } from './conversation-progress';
import { requestFamilies } from './request-families';
import { certifiedResults } from './certified-results';
import { detailedResults, severalResults, shownResults } from './report-results';
import { ResultsExplorer, useResultItems } from './ResultsExplorer';
import { useAnswerKnowledge } from './useAnswerKnowledge';
import { useRequestHosts } from './useRequestHosts';
import { ChoiceDrafts } from './ChoiceDrafts';
import { ConversationProgress } from './ConversationProgress';
import { useConversationInUrl } from './conversation-url';
import { ConversationMenu } from './ConversationMenu';
import { examples, stoppableOf } from './question-thread';
import { QuestionComposer } from './QuestionComposer';
import { PendingKnowledge } from './PendingKnowledge';
import { StartPath, type StartWith } from './StartPath';
import { useSteward } from './StewardDock';
import { useQuestionLifecycle } from './useQuestionLifecycle';
import { useAnswerDesk, useArrivalNews } from './useThreadScreen';
import './conversation-refresh.css';

// What of a result is read: its table, its figures or its line.
const RESULT_VALUES =
  '.answer-table-wrap, .report-counts, .answer-figures-box, .answer-figure, .trend';

/**
 * The conversation on the project page: its thread of answers (or, before one, the way to
 * begin), the box a question is written in, the desk an answer opens on, and the menu of
 * conversations. The questions' lifecycle is useQuestionLifecycle; this draws them.
 */
export function Conversation({
  knowledgePanel,
  arriving,
  projectId,
  enabled,
  documentReady = false,
  hasDocuments = false,
  sourceCount,
  setupKnown,
  running,
  canEdit,
  canConnect,
  onStart,
  onAskReady,
  onOpenKnowledge,
  onTrace,
}: {
  knowledgePanel?: ReactNode;
  /** The page is still being read: it is in its places, not yet shown. */
  arriving: boolean;
  projectId: string;
  enabled: boolean;
  documentReady?: boolean;
  hasDocuments?: boolean;
  /** How many sources the project has, and an analysis under way: for its first steps. */
  sourceCount: number;
  /** Only offer setup once the project’s sources and document libraries establish it is needed. */
  setupKnown: boolean;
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
  useAgentWake(projectId, useAgent && enabled, text !== '');
  const { hosts: choiceHosts, refFor: choiceHostRef } = useRequestHosts();
  const { hosts: responseHosts, refFor: responseHostRef } = useRequestHosts();
  const last = thread.at(-1);
  const shownThread = useMemo(() => acknowledgedChoices(thread, turns), [thread, turns]);
  const [submittedSelections, setSubmittedSelections] = useState<
    Record<string, SubmittedSelection[]>
  >({});
  const selectionBucket = JSON.stringify([choiceOwnerKey, projectId, current]);
  const exchanges = useMemo(
    () => exchangesOf(shownThread, turns).map((exchange) => inQuestionOrder(exchange, shownThread)),
    [shownThread, turns],
  );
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
  // Placement is retained, never answer bytes. Current access/revision checks still
  // decide which cards exist; a result seen live must not move to a new React tree.
  const [placedFamilies, setPlacedFamilies] = useState({
    scope: selectionBucket,
    ids: new Set<string>(),
  });
  const inlineFamilies = new Set(
    placedFamilies.scope === selectionBucket ? placedFamilies.ids : [],
  );
  for (const { question, turn, results } of exchanges) {
    if (!certifiedResults(question, turn, results, live[question.id]).length) continue;
    const family = progressIndex.familyKey(question);
    if (family) inlineFamilies.add(family);
  }
  if (placedFamilies.scope !== selectionBucket || inlineFamilies.size !== placedFamilies.ids.size)
    setPlacedFamilies({ scope: selectionBucket, ids: inlineFamilies });
  const placementKey = [...inlineFamilies].sort().join('\0');
  const { resultGroups, reported, explaining } = useMemo(() => {
    const byId = new Map(exchanges.map((exchange) => [exchange.question.id, exchange]));
    // What was asked and answered in one exchange has its report there, watched or read again.
    // Only a request that went on over several (a choice, a continuation) is put together
    // under the last of them.
    const resultGroups = requestResultGroups(
      shownThread,
      turns,
      exchanges,
      progress,
      requestWorking,
      progressIndex,
    ).filter(({ id, afterId, plan }) => {
      const own = byId.get(id);
      return (
        !inlineFamilies.has(progressIndex.familyKey(plan.questions[0]) ?? '') &&
        !(
          own?.turn &&
          id === afterId &&
          plan.questions.every((q) => own.results.some((result) => result.id === q.id))
        )
      );
    });
    const grouped = new Set(resultGroups.map(({ id }) => id));
    const reports = exchanges.flatMap((exchange) => {
      const { id } = exchange.question;
      const family = familyLayout.byQuestion.get(id);
      return family?.owner.id === id && !grouped.has(id) && reportsAll(exchange, family.progress)
        ? [{ id, explains: canSummarize(exchange, family.progress) }]
        : [];
    });
    // Whose own report says that all of it is in, and how many results that is.
    const reported = new Set(reports.map(({ id }) => id));
    // Whose reply may draw the figures it explains (AnswerReport).
    const explaining = new Set(reports.flatMap(({ id, explains }) => (explains ? [id] : [])));
    return { resultGroups, reported, explaining };
    // The key changes only when another family receives a visible certified result.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    shownThread,
    turns,
    exchanges,
    progress,
    requestWorking,
    progressIndex,
    familyLayout,
    placementKey,
  ]);
  const consolidated = useMemo(
    () => ({
      resultIds: new Set(resultGroups.flatMap((group) => [...group.plan.resultIds])),
      conditionIds: new Set(resultGroups.flatMap((group) => [...group.plan.conditionIds])),
    }),
    [resultGroups],
  );
  const resultProse = useMemo(() => {
    const prose = new Map<string, string>();
    for (const { question, turn, results } of exchanges) {
      if (
        question.status !== 'chat' ||
        turn?.status !== 'completed' ||
        question.withheld ||
        question.cancel_requested ||
        turn.withheld ||
        turn.cancel_requested ||
        !question.answer?.message
      )
        continue;
      for (const result of results) prose.set(result.id, question.answer.message);
    }
    return prose;
  }, [exchanges]);
  const responseGroups = useMemo(() => {
    const byId = new Map(exchanges.map((exchange) => [exchange.question.id, exchange.question]));
    const groups = new Map<string, string>();
    for (const group of resultGroups) {
      const question = byId.get(group.id);
      const family = question && progressIndex.familyKey(question);
      if (family) groups.set(family, group.id);
    }
    return groups;
  }, [exchanges, resultGroups, progressIndex]);
  const activeProgressTurn = turns.findLast(
    (turn) => progress?.requestIds?.includes(turn.id) && turnActive(turn),
  );
  const activeProgressQuestion = progress?.running[0];
  const showingResults = exchanges.some(
    ({ question, turn, results }) =>
      progress?.requestIds?.includes(question.id) &&
      certifiedResults(question, turn, results, live[question.id]).length > 0,
  );
  const documentAnswers = new Map(
    exchanges.map(
      ({ question, turn }) => [question.id, documentAnswerPassages(question, turn)] as const,
    ),
  );
  const answered = thread.filter(
    (q) =>
      q.answer &&
      !heldRequestIds.has(q.id) &&
      (q.status === 'answered' || Boolean(documentAnswers.get(q.id)?.length)),
  );
  // An answer made of several results is read one result at a time, and only by those its own
  // exchange shows now: never another answer's, nor one still to be confirmed.
  const exchangeOf = (id: string) =>
    exchanges.find(
      ({ question, turn, results }) =>
        question.id === id ||
        results.some((result) => result.id === id) ||
        live[question.id]?.ready.some(
          (event) => event.turn_id === turn?.id && event.part_id === id,
        ),
    );
  const resultsOf = (owner: string) => {
    const exchange = exchanges.find(({ question }) => question.id === owner);
    return exchange
      ? detailedResults(
          shownResults(exchange, live[owner], heldRequestIds.has(owner)).listed,
        ).filter(({ id }) => !consolidated.resultIds.has(id))
      : [];
  };
  const {
    onDesk,
    results: deskResults,
    current: deskResult,
    desk,
    closeDesk,
    showResult,
    showChecks,
    ...onDeskAct
  } = useAnswerDesk({ answered, follow, unfollow, resultsOf });
  // What was pressed to open it: put away, the desk gives it the focus, and the thread, wider
  // or narrower, keeps it where it was. (A press does not focus a button in every browser.)
  const pressed = useRef<HTMLElement | null>(null);
  const openDesk = (id: string, tab?: AnswerExplorerTab, row?: number) => {
    look(pressed.current);
    const exchange = exchangeOf(id);
    const owner = exchange?.question.id;
    if (
      exchange &&
      owner &&
      owner !== id &&
      (severalResults(exchange, live[owner]) || heldRequestIds.has(id)) &&
      resultsOf(owner).some((result) => result.id === id)
    )
      onDeskAct.openResults(owner, { id, tab, row });
    else onDeskAct.openDesk(id, tab, row);
  };
  const openResults: NonNullable<SlotActions['openResults']> = (owner, how) => {
    look(pressed.current);
    onDeskAct.openResults(owner, how);
  };
  const putAway = () => {
    look(pressed.current);
    closeDesk();
  };
  // The turn whose work made the answer on the desk: its own, or the one it was asked in.
  const deskTurn = onDesk
    ? turns.find(
        (turn) =>
          turn.id === onDesk.id ||
          turn.id === onDesk.agent_turn_id ||
          turn.question_ids.includes(onDesk.id),
      )
    : undefined;
  const answerKnowledge = useAnswerKnowledge({
    projectId,
    question: onDesk,
    current: knowledge.data?.snapshot,
    open: enabled && desk.open && !readUnavailable,
    accessEpoch,
  });
  const deskExchange =
    deskResults && !readUnavailable
      ? exchanges.find(({ question }) => question.id === desk.owner)
      : undefined;
  const read = useResultItems(
    deskExchange,
    deskResults,
    deskExchange && live[deskExchange.question.id],
    Boolean(deskExchange && heldRequestIds.has(deskExchange.question.id)),
    knowledge.data?.snapshot,
  );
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
  // The answer whose results come in one by one, from when each of them has its place: they are
  // read where they stand until it is complete.
  const underWay = exchanges.find(({ question }) => question.status === 'running');
  const underWayId = underWay?.question.id ?? '';
  const coming =
    underWay &&
    severalResults(underWay, live[underWayId]) &&
    shownResults(underWay, live[underWayId], heldRequestIds.has(underWayId));
  const reporting = coming && coming.certified.length + coming.waiting.length > 0;
  // Followed while the reader is at the end; scrolled up, it stays where they read.
  const {
    attach: followThread,
    atEnd,
    toEnd,
    spacer,
    look,
  } = useStickToBottom<HTMLDivElement>(
    [
      choiceHost,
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
    ],
    // A question back that ends the thread is read from its first line, however long it is.
    () => (clarificationBusy || familyLayout.families.at(-1) !== revealFamily ? null : choiceHost),
    {
      thread: current,
      rows: 'data-result-id',
      values: RESULT_VALUES,
      report: reporting ? underWayId : undefined,
      lead: () => {
        const from = document.querySelector(`[data-turn="${CSS.escape(underWayId)}"]`);
        const to = from?.querySelector('.stored-report');
        return from && to ? { from, to } : null;
      },
      live: underWay !== undefined,
      aside: desk.open,
    },
  );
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
  const preparing = enabled && (knowledge.isPending || options.isPending);
  const canDraft =
    enabled && knowledge.isPending && !readUnavailable && (!current || questions.isSuccess);
  const starting =
    setupKnown && !hasDocuments && (!enabled || (knowledge.isError && isAbsent(knowledge.error)));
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
      return true;
    }
    return false;
  };
  // On a phone the desk covers the conversation that the question goes to.
  const sendFromDesk = (question: string) => {
    if (send(question) && window.innerWidth <= DESK_COVERS_PX) closeDesk();
  };
  // What a card does, through one stable object: a card is drawn again only when its own
  // question changes, not on every keystroke in the box or every poll of another answer.
  const captureSubmittedSelections = (replies: { id: string; answer: ClarifyReply }[]) => {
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
    openResults,
    send,
    onOpenKnowledge,
    resume: resumeWhenReady,
    reply: replyWhenReady,
    replyBatch: replyBatchWhenReady,
  });
  useLayoutEffect(() => {
    latest.current = {
      trace,
      openDesk,
      openResults,
      send,
      onOpenKnowledge,
      resume: resumeWhenReady,
      reply: replyWhenReady,
      replyBatch: replyBatchWhenReady,
    };
  });
  const act = useMemo<SlotActions>(
    () => ({
      trace: (question) => latest.current.trace(question),
      untrace: () => onTrace(null),
      openDesk: (id, tab, row) => latest.current.openDesk(id, tab, row),
      openResults: (owner, how) => latest.current.openResults(owner, how),
      reply: (id, answer) => latest.current.reply(id, answer),
      replyBatch: (items) => latest.current.replyBatch(items),
      remember: (id, index) => remember.mutate({ id, index }),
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

  // A new conversation has no history to wait for. A selected thread waits for its own read.
  const unread =
    arriving || Boolean(current && !pending && questions.isPending && (enabled || !setupKnown));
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
    <ChoiceDrafts key={choiceOwnerKey} projectId={projectId} questions={shownThread}>
      <ConversationMenu
        knowledgePanel={knowledgePanel}
        key={readUnavailable ? 'blocked' : 'readable'}
        projectId={projectId}
        ready={!arriving && (enabled ? conversations.isSuccess : setupKnown)}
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
          queryClient.setQueryData<typeof conversations.data>(
            keys.conversations(projectId),
            (data) =>
              data && {
                ...data,
                conversations: data.conversations.filter((item) => item.id !== id),
              },
          );
          void queryClient.invalidateQueries({
            queryKey: keys.conversations(projectId),
            exact: true,
          });
        }}
      />
      <section
        className="question-main"
        aria-label={t('page.conversation')}
        onClickCapture={({ target }) => {
          pressed.current = (target as Element).closest<HTMLElement>('button, summary, a, tr');
        }}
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
                {unread ? (
                  <p className="question-loading-status" role="status">
                    {t('page.loadingProject')}
                  </p>
                ) : (
                  <p>{t('page.welcomeCaption')}</p>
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
              const responseGroup = responseGroups.get(
                progressIndex.familyKey(exchange.question) ?? '',
              );
              const ownsFamily = family?.owner.id === exchange.question.id;
              const endedGroup = resultGroups.find(
                (group) => group.afterId === exchange.question.id,
              );
              const selectionFamily =
                ownsFamily &&
                !turns.some((turn) => turn.withheld && family.requestIds.includes(turn.id))
                  ? family
                  : undefined;
              return (
                <Fragment key={cards[exchange.question.id] ?? exchange.question.id}>
                  <AgentExchange
                    exchange={exchange}
                    explains={explaining.has(exchange.question.id)}
                    holdResults={heldRequestIds.has(exchange.question.id)}
                    ownsRequestProgress={ownsFamily}
                    requestChoosing={ownsFamily && Boolean(family?.progress?.pending.length)}
                    requestWork={
                      ownsFamily &&
                      family === activeFamily &&
                      requestWorking &&
                      (activeProgressTurn || activeProgressQuestion)
                        ? {
                            turn: activeProgressTurn,
                            question: activeProgressTurn ? undefined : activeProgressQuestion,
                            live: activeProgressTurn ? live[activeProgressTurn.id] : undefined,
                            connection: activeProgressTurn
                              ? connections[activeProgressTurn.id]
                              : undefined,
                          }
                        : undefined
                    }
                    consolidated={consolidated}
                    questionOrder={questionOrder}
                    choiceHost={family ? (choiceHosts.get(family.owner.id) ?? null) : null}
                    choiceHostRef={ownsFamily ? choiceHostRef(family.owner.id) : undefined}
                    choicesHidden={clarificationBusy}
                    responseHost={
                      responseGroup ? (responseHosts.get(responseGroup) ?? null) : undefined
                    }
                    groupAnswer={
                      endedGroup && {
                        exchanges: exchanges.filter(
                          ({ question }) =>
                            responseGroups.get(progressIndex.familyKey(question) ?? '') ===
                            endedGroup.id,
                        ),
                        results: endedGroup.plan.questions,
                        snapshot: knowledge.data?.snapshot,
                      }
                    }
                    requestHeader={
                      ownsFamily ? (
                        <>
                          {selectionFamily && (
                            <RequestSelectionSummary
                              questions={family.questions}
                              requestIds={family.requestIds}
                              submitted={submittedSelections[selectionBucket]}
                              snapshot={knowledge.data?.snapshot}
                            />
                          )}
                        </>
                      ) : undefined
                    }
                    requestProgress={
                      ownsFamily && family === activeFamily && requestWorking ? (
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
                      ) : undefined
                    }
                    connection={connections[exchange.question.id]}
                    live={live[exchange.question.id]}
                    pickedId={onDesk?.id ?? deskResult}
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
                      <Fragment key={group.id}>
                        <RequestResults
                          plan={group.plan}
                          proseByResult={resultProse}
                          pickedId={onDesk?.id ?? deskResult}
                          replying={clarificationBusy}
                          canEdit={canEdit}
                          suggestions={suggestions}
                          snapshot={knowledge.data?.snapshot}
                          act={act}
                        />
                        <div className="request-replies" ref={responseHostRef(group.id)} />
                      </Fragment>
                    ))}
                </Fragment>
              );
            })}
            <div className="thread-room" aria-hidden="true" ref={spacer} />
            <ToEndButton shown={!atEnd && !hasPendingChoices} onClick={toEnd} />
          </div>
        )}
        <p className="visually-hidden" role="status">
          {readUnavailable ? '' : told}
        </p>
        <div className="question-compose-area" data-conversation={Boolean(current) || undefined}>
          <PendingKnowledge projectId={projectId} enabled={enabled && !readUnavailable} />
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
          <QuestionComposer
            status={
              !unread &&
              !readUnavailable &&
              !(activeFamily && reported.has(activeFamily.owner.id)) &&
              !(reporting && !progress?.pending.length) ? (
                <ConversationProgress
                  progress={progress}
                  onViewAnswer={(id) => openDesk(id)}
                  canChoose={routeReady && !clarificationBusy}
                  showingResults={showingResults}
                />
              ) : undefined
            }
            arriving={arriving}
            canDraft={canDraft}
            loading={(!setupKnown && !enabled) || preparing}
            ready={ready}
            answering={answering}
            followUp={Boolean(current)}
            busyNotice={availability.busy && !localAgentBusy ? t('page.otherResponse') : undefined}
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
      {read && (
        <ResultsExplorer
          key={desk.owner}
          {...read}
          current={deskResult}
          view={desk.view}
          opened={desk}
          checksFrom={desk.from}
          opener={pressed}
          onShow={showResult}
          onShowChecks={showChecks}
          onClose={putAway}
          projectId={projectId}
          snapshot={knowledge.data?.snapshot}
          accessEpoch={accessEpoch}
          progress={
            deskExchange?.turn && !deskExchange.turn.withheld
              ? { turn: deskExchange.turn, live: live[deskExchange.question.id] }
              : undefined
          }
          canEdit={canEdit}
          onAsk={sendFromDesk}
          onOpenKnowledge={onOpenKnowledge}
          onCompare={(id) => compare.mutate(id)}
          onVerify={(id) => verify.mutate(id)}
          onDiscuss={act.discuss}
        />
      )}
      {!readUnavailable && onDesk && (
        <AnswerExplorer
          question={onDesk}
          projectId={projectId}
          documentPassages={documentAnswers.get(onDesk.id)}
          {...answerKnowledge}
          onAsk={sendFromDesk}
          onOpenKnowledge={onOpenKnowledge}
          onCompare={() => compare.mutate(onDesk.id)}
          onVerify={canEdit ? () => verify.mutate(onDesk.id) : undefined}
          open={desk.open}
          initialTab={desk.tab}
          opening={desk.opening}
          initialRow={desk.row}
          opener={pressed}
          onClose={putAway}
          progress={
            deskTurn && !deskTurn.withheld ? { turn: deskTurn, live: live[deskTurn.id] } : undefined
          }
        />
      )}
    </ChoiceDrafts>
  );
}
