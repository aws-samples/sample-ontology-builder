import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useLayoutEffect, useMemo, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { locale } from '../../i18n';
import { isAbsent, LoadError } from '../../components/LoadError';
import { KnowledgeMark } from '../../components/KnowledgeMark';
import { ToEndButton, useStickToBottom } from '../../components/StickToBottom';
import type { AnalysisRun } from '../../lib/analyses';
import { answerTables } from '../../lib/answer-basis';
import { agentChat, turnActive } from '../../lib/agentChat';
import { useDraft } from '../../lib/draft';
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
import { exchangesOf } from './agent-thread';
import { useConversationInUrl } from './conversation-url';
import { ConversationMenu } from './ConversationMenu';
import { examples, stoppableOf } from './question-thread';
import { QuestionComposer } from './QuestionComposer';
import { StartPath, type StartWith } from './StartPath';
import { useSteward } from './StewardDock';
import { useQuestionLifecycle } from './useQuestionLifecycle';
import { useAnswerDesk, useArrivalNews } from './useThreadScreen';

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
  } = useQuestionLifecycle({ projectId, enabled, current, setCurrent, model, setText, useAgent });
  const availability = useAgentAvailability(projectId, current, useAgent && enabled);
  const last = thread.at(-1);
  const exchanges = useMemo(() => exchangesOf(thread, turns), [thread, turns]);
  const answered = thread.filter((q) => q.status === 'answered' && q.answer);
  const { onDesk, deskOpen, closeDesk, pick, openDesk } = useAnswerDesk(answered, follow, unfollow);
  const told = useArrivalNews(
    exchanges.map((exchange) => exchange.question),
    follow,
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
  // Resolve the remembered model before the first send, including quick Enter or a
  // suggestion click while MCP is still loading the available models.
  const ready =
    enabled &&
    ((knowledge.isSuccess && (!hasDocuments || Boolean(knowledge.data?.snapshot.tables.length))) ||
      (useAgent && (knowledge.isSuccess || documentReady))) &&
    routeReady;
  // No source yet, or no knowledge applied from them yet.
  const starting = !hasDocuments && (!enabled || (knowledge.isError && isAbsent(knowledge.error)));
  // One question at a time: the next waits for this one's answer.
  const localAgentBusy = turns.some(turnActive);
  const answering =
    availability.busy ||
    ask.isPending ||
    reply.isPending ||
    thread.some((q) => q.status === 'running');
  // Child queries can continue after orchestration ends. They must not block a
  // clarification, but another active agent still owns this user's one agent slot.
  const clarificationBusy = availability.busy || ask.isPending || reply.isPending || localAgentBusy;
  const stoppable = stoppableOf(thread, options.data?.stop);
  const send = (question: string) => {
    if (ready && question.trim() && !answering) {
      toEnd();
      ask.mutate(question.trim());
    }
  };
  // What a card does, through one stable object: a card is drawn again only when its own
  // question changes, not on every keystroke in the box or every poll of another answer.
  const replyWhenReady = (id: string, answer: ClarifyReply) => {
    if (routeReady && !clarificationBusy) reply.mutate({ id, answer });
  };
  const replyBatchWhenReady = (batch: ClarificationBatchItem[]) => {
    const first = batch[0];
    if (first && useAgent && routeReady && !clarificationBusy) {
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
    };
  });
  const act = useMemo<SlotActions>(
    () => ({
      trace: (question) => latest.current.trace(question),
      untrace: () => onTrace(null),
      openDesk: (id) => latest.current.openDesk(id),
      reply: (id, answer) => latest.current.reply(id, answer),
      replyBatch: (items) => latest.current.replyBatch(items),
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
  return (
    <>
      <section
        className="question-main"
        aria-label={t('page.conversation')}
        data-desk={deskOpen || undefined}
      >
        {current && questions.isError && !pending && !unread ? (
          <div className="question-thread">
            <LoadError error={questions.error} onRetry={() => void questions.refetch()} />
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
          <div ref={followThread} className="question-thread">
            {exchanges.map((exchange) => (
              <AgentExchange
                key={cards[exchange.question.id] ?? exchange.question.id}
                exchange={exchange}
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
            ))}
            <ToEndButton shown={!atEnd} onClick={toEnd} />
          </div>
        )}
        <p className="visually-hidden" role="status">
          {told}
        </p>
        <div className="question-compose-area" data-conversation={Boolean(current) || undefined}>
          {options.isError && (
            <LoadError error={options.error} onRetry={() => void options.refetch()} compact />
          )}
          <QuestionComposer
            arriving={arriving}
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
      <ConversationMenu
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
    </>
  );
}
