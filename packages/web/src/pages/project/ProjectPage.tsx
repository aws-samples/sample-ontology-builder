import { setAnswerTrace } from '../../lib/answer-trace';
import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowUp, Square } from 'lucide-react';
import {
  memo,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from 'react';
import { useTranslation } from 'react-i18next';
import { useParams, useSearchParams } from 'react-router';
import i18n from '../../i18n';
import { NotFound } from '../../app/RouteError';
import { isAbsent, LoadError } from '../../components/LoadError';
import { useProjectActivity } from '../../lib/activity';
import type { AnalysisRun } from '../../lib/analyses';
import { ApiError } from '../../lib/api';
import { answerTables } from '../../lib/answer-basis';
import {
  answersStream,
  askStreamed,
  streamed,
  type AnswerEvent,
  type Following,
} from '../../lib/answerStream';
import { useDraft } from '../../lib/draft';
import { useModelChoice } from '../../lib/model-choice';
import { fallthroughsApi } from '../../lib/fallthroughs';
import { knowledgeApi, type KnowledgeSnapshot } from '../../lib/knowledge';
import { projectsApi } from '../../lib/projects';
import {
  isRunning,
  pollEvery,
  questionsApi,
  sending,
  type ClarifyReply,
  type Question,
} from '../../lib/questions';
import { sourcesApi } from '../../lib/sources';
import { currentDocuments, useDocuments } from '../documents/DocumentsView';
import type { View } from '../source/knowledge-focus';
import { useKnowledge } from '../source/KnowledgeView';
import { AnswerCard } from './AnswerCard';
import type { AnswerTrace } from '../source/knowledge-search';
import { AnswerDesk } from './AnswerDesk';
import { StewardDock, useSteward } from './StewardDock';
import { ToEndButton, useStickToBottom } from '../../components/StickToBottom';
import { ConnectDatabaseDialog } from './ConnectDatabaseDialog';
import { ConversationMenu } from './ConversationMenu';
import { ModelPicker } from './ModelPicker';
import { CsvUploadDialog } from './CsvUploadDialog';
import { FallthroughDialog } from './FallthroughDialog';
import { StartPath, type StartWith } from './StartPath';
import { KnowledgeMark } from '../../components/KnowledgeMark';
import { OverlapReview } from './OverlapReview';
import { PendingReview } from './PendingReview';
import { ProposalReview } from './ProposalReview';
import { KnowledgePanel, summaries } from './KnowledgePanel';
import { SourcesModal, type ModalView } from './SourcesModal';
import { useWindowInUrl } from './window-url';
import './project.css';
import { keys } from '../../lib/query-keys';

/** The modal grows out of whatever was clicked. */
function originOf(rect: DOMRect): CSSProperties {
  return {
    '--source-entry-x': `${rect.x + rect.width / 2 - window.innerWidth / 2}px`,
    '--source-entry-y': `${rect.y + rect.height / 2 - window.innerHeight / 2}px`,
  } as CSSProperties;
}

/** A few questions the active knowledge can answer, from its most asked-about metrics. */
function examples(snapshot: KnowledgeSnapshot | undefined): string[] {
  if (!snapshot) return [];
  const role = new Map(snapshot.tables.map((t) => [t.id, t.role]));
  const valid = snapshot.metrics.filter((m) => m.status === 'valid');
  const events = valid.filter((m) => role.get(m.table) === 'event' && m.time_column);
  const states = valid.filter((m) => role.get(m.table) === 'snapshot');
  return [
    ...events.slice(0, 1).map((m) => i18n.t('project:page.exampleLastMonth', { metric: m.label })),
    ...events.slice(1, 2).map((m) => i18n.t('project:page.exampleDaily', { metric: m.label })),
    ...states.slice(0, 1).map((m) => m.label),
  ];
}

type SlotActions = {
  trace: (question: Question) => void;
  untrace: () => void;
  openDesk: (id: string) => void;
  reply: (id: string, answer: ClarifyReply) => void;
  remember: (id: string, index: number) => void;
  compare: (id: string) => void;
  verify: (id: string) => void;
  openKnowledge: (trace?: AnswerTrace) => void;
  ask: (question: string) => void;
  discuss: (question: Question, seed?: string) => void;
};

/** One answer in the thread, drawn again only when what it shows changes. */
const AnswerSlot = memo(function AnswerSlot({
  question,
  picked,
  replying,
  replyFailed,
  canEdit,
  suggestions,
  snapshot,
  act,
}: {
  question: Question;
  picked: boolean;
  replying: boolean;
  replyFailed: boolean;
  canEdit: boolean;
  suggestions: string[];
  snapshot: KnowledgeSnapshot | undefined;
  act: SlotActions;
}) {
  const answered = question.status === 'answered' && Boolean(question.answer);
  return (
    <div
      className="answer-slot"
      data-picked={picked || undefined}
      // Pointed at or focused, an answer lights what it was counted from in the
      // knowledge beside it.
      onPointerEnter={() => act.trace(question)}
      onPointerLeave={act.untrace}
      onFocus={() => act.trace(question)}
      onBlur={act.untrace}
      onClick={(event) => {
        // A click on the card, not on what it holds, puts it on the desk.
        const target = event.target as HTMLElement;
        if (target.closest('button, a, input, textarea, select, summary, label')) return;
        if (answered) act.openDesk(question.id);
      }}
    >
      <AnswerCard
        question={question}
        canReply
        replying={replying}
        replyFailed={replyFailed}
        onReply={(answer) => act.reply(question.id, answer)}
        onRemember={(index) => act.remember(question.id, index)}
        onCompare={() => act.compare(question.id)}
        onVerify={canEdit ? () => act.verify(question.id) : undefined}
        onOpenKnowledge={act.openKnowledge}
        onOpenDesk={answered ? () => act.openDesk(question.id) : undefined}
        suggestions={suggestions}
        onAsk={act.ask}
        snapshot={snapshot}
        onDiscuss={(seed) => act.discuss(question, seed)}
      />
    </div>
  );
});

function Questions({
  arriving,
  projectId,
  name,
  enabled,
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
  name: string;
  enabled: boolean;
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
  const queryClient = useQueryClient();
  const knowledge = useKnowledge(projectId);
  // The conversation open is part of the address: a link, a reload or a sign-in begun
  // again opens it; switching conversations moves through history like pages.
  const [params, setParams] = useSearchParams();
  const current = params.get('conversation');
  const setCurrent = (id: string | null) =>
    setParams((previous) => {
      const next = new URLSearchParams(previous);
      if (id) next.set('conversation', id);
      else next.delete('conversation');
      return next;
    });
  // What is being written is kept for this tab, per conversation (lib/draft).
  const [text, setText] = useDraft(`knoria-draft:${projectId}:${current ?? 'new'}`);
  // The box grows with what is written, up to a few lines, then scrolls.
  const grow = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const box = grow.current;
    if (!box) return;
    box.style.height = 'auto';
    box.style.height = `${Math.min(box.scrollHeight, 168)}px`;
  }, [text]);
  const openSteward = useSteward();
  // The models a question may be answered with, and whether one may be stopped: the API's.
  const options = useQuery({
    queryKey: keys.questionOptions(projectId),
    queryFn: () => questionsApi.options(projectId),
    enabled,
    staleTime: Infinity,
  });
  const [model, chooseModel] = useModelChoice(options.data);
  const conversations = useQuery({
    queryKey: keys.conversations(projectId),
    queryFn: () => questionsApi.conversations(projectId),
    enabled,
  });
  const questions = useQuery({
    queryKey: keys.conversation(projectId, current),
    queryFn: () => questionsApi.inConversation(projectId, current!),
    enabled: enabled && current !== null,
  });
  // The questions the answerer is streaming to this screen: their steps and their answer
  // come as they happen, so they are not read again while the stream lasts.
  const [streaming, setStreaming] = useState<ReadonlySet<string>>(() => new Set());
  // While a question runs, it alone is read again, every two seconds, not the whole
  // conversation with every answer's rows; each reading takes its place in the
  // conversation, and a question settled is read no more.
  const runningQuestions = (questions.data?.questions ?? []).filter(
    (q) => isRunning(q) && !streaming.has(q.id),
  );
  useQueries({
    queries: runningQuestions.map((running) => ({
      queryKey: keys.question(projectId, running.conversation_id, running.id),
      queryFn: async () => {
        const read = await questionsApi.question(projectId, running.id);
        queryClient.setQueryData<{ questions: Question[] }>(
          keys.conversation(projectId, read.conversation_id),
          (held) => held && { questions: held.questions.map((q) => (q.id === read.id ? read : q)) },
        );
        return read;
      },
      initialData: running,
      initialDataUpdatedAt: questions.dataUpdatedAt,
      staleTime: 0,
      refetchInterval: () => pollEvery(running.asked_at),
    })),
  });
  const compare = useMutation({
    mutationFn: (id: string) => questionsApi.compare(projectId, id),
    onSuccess: (question) => refresh(question.conversation_id),
  });
  const verify = useMutation({
    mutationFn: (id: string) => questionsApi.verify(projectId, id),
    onSuccess: (question) => refresh(question.conversation_id),
  });
  const refresh = (conversationId: string) => {
    void queryClient.invalidateQueries({ queryKey: keys.conversation(projectId, conversationId) });
    void queryClient.invalidateQueries({ queryKey: keys.conversations(projectId) });
  };
  // The question just sent, shown at once until the conversation read back holds it.
  const [sent, setSent] = useState<Question | null>(null);
  // The question just asked: its answer goes on the desk when it comes.
  const [follow, setFollow] = useState<string | null>(null);
  // A question sent keeps the card it was shown in once the API names it.
  const [cards, setCards] = useState<Record<string, string>>({});
  // A question streamed by the answerer: each step and its answer put where the screen
  // reads the question (its conversation, the one just sent); once the stream ends, from
  // the API again, read as any other.
  const following: Following = {
    accepted: (taken) => setStreaming((held) => new Set(held).add(taken.id)),
    changed: (taken, event: AnswerEvent) => {
      const step = (q: Question) => (q.id === taken.id ? streamed(q, event) : q);
      queryClient.setQueryData<{ questions: Question[] }>(
        keys.conversation(projectId, taken.conversation_id),
        (held) => held && { questions: held.questions.map(step) },
      );
      setSent((held) => held && step(held));
    },
    ended: (taken) => {
      setStreaming((held) => new Set([...held].filter((id) => id !== taken.id)));
      refresh(taken.conversation_id);
    },
  };
  const ask = useMutation({
    mutationFn: (question: string) =>
      answersStream()
        ? askStreamed({ projectId, question, conversationId: current, modelId: model }, following)
        : questionsApi.ask(projectId, question, current ?? undefined, model),
    onMutate: (question) => {
      setText('');
      const shown = sending(question, current);
      setSent(shown);
      return shown.id;
    },
    onSuccess: (asked, _, shown) => {
      if (shown) setCards((known) => ({ ...known, [asked.id]: shown }));
      setSent(asked);
      setFollow(asked.id);
      setCurrent(asked.conversation_id);
      refresh(asked.conversation_id);
    },
    onError: (_, question) => {
      setSent(null);
      // What was written comes back to be sent again, unless something new was begun.
      setText((written) => written || question);
    },
  });
  const reply = useMutation({
    mutationFn: ({ id, answer }: { id: string; answer: ClarifyReply }) =>
      answersStream()
        ? askStreamed({ projectId, replyTo: id, reply: answer }, following)
        : questionsApi.reply(projectId, id, answer),
    onSuccess: (asked) => {
      refresh(asked.conversation_id);
      void queryClient.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
    },
  });
  // A question stopped: held stopped on the screen at once (asShown), as the API records it;
  // its run ends at its next path or query. One that ended first comes back as it ended.
  const held = (id: string, change: (q: Question) => Question) => {
    const step = (q: Question) => (q.id === id ? change(q) : q);
    queryClient.setQueriesData<{ questions: Question[] }>(
      { queryKey: keys.conversations(projectId) },
      (kept) => (kept && 'questions' in kept ? { questions: kept.questions.map(step) } : kept),
    );
    setSent((kept) => kept && step(kept));
  };
  const stop = useMutation({
    mutationFn: (id: string) => questionsApi.cancel(projectId, id),
    onMutate: (id) =>
      held(id, (q) => ({ ...q, status: 'cancelled', cancel_requested: true, stage: '', step: '' })),
    onSuccess: (question) => held(question.id, () => question),
    onError: (_, id) => {
      const question = thread.find((q) => q.id === id);
      if (question) refresh(question.conversation_id);
    },
  });
  const remember = useMutation({
    mutationFn: ({ id, index }: { id: string; index: number }) =>
      questionsApi.remember(projectId, id, index),
    onSuccess: (question) => {
      refresh(question.conversation_id);
      void queryClient.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
    },
  });
  const fetched = current ? (questions.data?.questions ?? []) : [];
  const pending =
    // Sent in a new conversation, it stays shown while the address moves to the one made
    // (a navigation, which lands after the answer to the send).
    sent &&
    (sent.conversation_id === (current ?? '') || sent.conversation_id === '' || !current) &&
    !fetched.some((q) => q.id === sent.id)
      ? sent
      : null;
  const thread = pending ? [...fetched, pending] : fetched;
  const last = thread.at(-1);
  // One answer on the desk, the panel beside the thread opened from an answer: the one
  // just asked once answered, else the one picked, else the newest.
  const [picked, setPicked] = useState<string | null>(null);
  const [deskOpen, setDeskOpen] = useState(false);
  const answered = thread.filter((q) => q.status === 'answered' && q.answer);
  // What a screen reader is told: an answer that has just come, once, not the whole thread
  // again (nor a step's seconds). Only a question seen running, or the one just asked, is
  // news when it settles; the answers of a conversation opened are not.
  const waiting = thread.filter((q) => q.status === 'running').map((q) => q.id);
  const waitingKey = [...waiting, follow ?? ''].join(',');
  const [told, setTold] = useState(() => ({
    key: '',
    waited: new Set<string>(),
    said: new Set<string>(),
    text: '',
  }));
  if (told.key !== waitingKey) {
    const waited = new Set([...told.waited, ...waiting, ...(follow ? [follow] : [])]);
    setTold({ ...told, key: waitingKey, waited });
  }
  const fresh = thread.find(
    (q) => q.status !== 'running' && told.waited.has(q.id) && !told.said.has(q.id),
  );
  if (fresh) {
    setTold({
      ...told,
      said: new Set([...told.said, fresh.id]),
      text: t('page.arrived', { question: fresh.question }),
    });
  }
  const arrived = answered.find((q) => q.id === follow);
  const onDesk = arrived ?? answered.find((q) => q.id === picked) ?? answered.at(-1);
  const pick = (id: string) => {
    setPicked(id);
    setFollow(null);
  };
  const trace = (question: Question) =>
    question.answer && question.status === 'answered'
      ? onTrace(new Set(answerTables(question.answer)))
      : undefined;
  const openDesk = (id: string) => {
    pick(id);
    setDeskOpen(true);
  };
  // A reply's new knowledge version arrives when the repeated question finishes.
  const learned = thread.filter((q) => q.knowledge_added).length;
  useEffect(() => {
    if (learned) void queryClient.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
  }, [learned, projectId, queryClient]);
  // Followed while the reader is at the end; scrolled up, it stays where they read.
  const {
    attach: followThread,
    atEnd,
    toEnd,
  } = useStickToBottom<HTMLDivElement>([thread.length, last?.status, last?.answer]);
  const ready = enabled && knowledge.isSuccess;
  // No source yet, or no knowledge applied from them yet.
  const starting = !enabled || (knowledge.isError && isAbsent(knowledge.error));
  // One question at a time: the next waits for this one's answer.
  const answering = ask.isPending || thread.some((q) => q.status === 'running');
  // The question running now may be stopped once the API has named it (not while it is
  // being sent), where stopping is turned on.
  const stoppable = options.data?.stop
    ? thread.find((q) => q.status === 'running' && !q.id.startsWith('sending-'))
    : undefined;
  const send = (question: string) => {
    if (question.trim() && !answering) {
      toEnd();
      ask.mutate(question.trim());
    }
  };
  // What a card does, through one stable object: a card is drawn again only when its own
  // question changes, not on every keystroke in the box or every poll of another answer.
  const latest = useRef({ trace, openDesk, send, onOpenKnowledge });
  useLayoutEffect(() => {
    latest.current = { trace, openDesk, send, onOpenKnowledge };
  });
  const act = useMemo<SlotActions>(
    () => ({
      trace: (question) => latest.current.trace(question),
      untrace: () => onTrace(null),
      openDesk: (id) => latest.current.openDesk(id),
      reply: (id, answer) => reply.mutate({ id, answer }),
      remember: (id, index) => remember.mutate({ id, index }),
      compare: (id) => compare.mutate(id),
      verify: (id) => verify.mutate(id),
      openKnowledge: (trace) => latest.current.onOpenKnowledge(trace),
      ask: (question) => latest.current.send(question),
      discuss: (question, seed) =>
        openSteward({
          about: { kind: 'question', id: question.id, title: question.question },
          seed,
        }),
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- mutate and the callers are stable
    [],
  );
  const suggestions = useMemo(() => examples(knowledge.data?.snapshot), [knowledge.data?.snapshot]);
  // What asks from elsewhere on the page (a table explored in the sources) asks here.
  useEffect(() => {
    onAskReady?.(send);
  });

  // Not read yet, the page or this conversation: neither the way to begin nor a greeting,
  // only that it comes.
  const unread =
    arriving ||
    !sourcesKnown ||
    (enabled && knowledge.isPending) ||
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
                  examples(knowledge.data.snapshot).map((example, i) => (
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
            {thread.map((question) => (
              <AnswerSlot
                key={cards[question.id] ?? question.id}
                question={question}
                picked={question.id === onDesk?.id}
                replying={reply.isPending}
                replyFailed={reply.isError && reply.variables?.id === question.id}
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
          {told.text}
        </p>
        <form
          inert={arriving}
          className="question-composer"
          onSubmit={(event) => {
            event.preventDefault();
            send(text);
          }}
        >
          <label className="visually-hidden" htmlFor="question">
            {t('page.question')}
          </label>
          <textarea
            id="question"
            rows={1}
            ref={grow}
            // Not to be written in before the page has come in: what is sent then is lost.
            disabled={!ready || arriving}
            value={text}
            onChange={(event) => setText(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault();
                send(text);
              }
            }}
            placeholder={
              !ready
                ? t('page.notReady')
                : answering
                  ? t('page.answering')
                  : current
                    ? t('page.followUp')
                    : t('page.placeholder')
            }
          />
          {(ask.isError || reply.isError) && (
            <p className="form-error composer-error" role="alert">
              {(ask.error ?? reply.error)?.message}
            </p>
          )}
          <div className="composer-footer">
            <span className="composer-context">
              <img src="/brand-mark.svg" alt="" aria-hidden="true" />
              <span className="composer-project">{name}</span>
              {knowledge.data && (
                <span className="composer-chip">
                  {t('page.knowledgeVersion', { version: knowledge.data.version.version })}
                </span>
              )}
              {(knowledge.data?.snapshot.terms?.length ?? 0) > 0 && (
                <span className="composer-chip">
                  {t('page.learnedTerms', { count: knowledge.data?.snapshot.terms?.length ?? 0 })}
                </span>
              )}
            </span>
            <ModelPicker
              models={options.data?.models ?? []}
              chosen={model}
              onChoose={chooseModel}
              disabled={!ready}
            />
            <span className="composer-hint">{t('page.sendHint')}</span>
            {stoppable ? (
              <button
                type="button"
                className="send-button stop-button"
                aria-label={t('page.stop')}
                title={t('page.stop')}
                disabled={stop.isPending}
                onClick={() => stop.mutate(stoppable.id)}
              >
                <Square size={14} fill="currentColor" aria-hidden="true" />
              </button>
            ) : (
              <button
                type="submit"
                className="send-button"
                aria-label={t('page.send')}
                data-busy={answering || undefined}
                disabled={!ready || !text.trim() || answering}
              >
                {answering ? (
                  <span className="send-spinner" aria-hidden="true" />
                ) : (
                  <ArrowUp size={18} aria-hidden="true" />
                )}
              </button>
            )}
          </div>
        </form>
      </section>
      <AnswerDesk
        answered={answered}
        picked={onDesk}
        snapshot={knowledge.data?.snapshot}
        onPick={pick}
        onAsk={send}
        onOpenKnowledge={onOpenKnowledge}
        open={deskOpen}
        onClose={() => setDeskOpen(false)}
      />
      <ConversationMenu
        conversations={conversations.data?.conversations ?? []}
        current={current}
        onPick={setCurrent}
        onNew={() => {
          setCurrent(null);
          setSent(null);
          setText('');
        }}
      />
    </>
  );
}

type Modal = {
  selected?: ModalView;
  sourceId?: string;
  knowledgeAt?: View;
  knowledgeVersion?: number;
  knowledgeTrace?: AnswerTrace;
  origin: CSSProperties;
};

const MODAL_VIEWS = ['databases', 'documents', 'apis', 'knowledge'] as const;
/** How long a project, once read, waits for what shapes its page before coming in anyway. */
const ARRIVAL_WAIT_MS = 4000;
const blankModal = () => ({ origin: {} });

export function ProjectPage() {
  const { t } = useTranslation('project');
  const { projectId = '' } = useParams();
  const [modal, setModal] = useWindowInUrl<Modal>(MODAL_VIEWS, blankModal);
  const [connecting, setConnecting] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [arrivedAt, setArrivedAt] = useState<string | null>(null);
  const project = useQuery({
    queryKey: keys.projectDetail(projectId),
    queryFn: () => projectsApi.get(projectId),
  });
  const sources = useQuery({
    queryKey: keys.sources(projectId),
    queryFn: () => sourcesApi.list(projectId),
    enabled: project.isSuccess,
  });
  const knowledge = useKnowledge(projectId);
  const documents = useDocuments(projectId);
  const canImprove = project.data !== undefined && project.data.role !== 'viewer';
  // Questions the QuerySpec passed on: editors see what it should learn next.
  const passedOn = useQuery({
    queryKey: keys.fallthroughs(projectId),
    queryFn: () => fallthroughsApi.report(projectId),
    enabled: canImprove,
  });
  const [passedOnOpen, setPassedOnOpen] = useState(false);
  // The conversation's way to ask, for what asks from the sources window.
  const askHere = useRef<((question: string) => void) | null>(null);
  const [reviewing, setReviewing] = useState<'pending' | 'proposals' | 'overlaps' | null>(null);
  const changes = useQuery({
    queryKey: keys.knowledge.changes(projectId),
    queryFn: () => knowledgeApi.changes(projectId),
    enabled: project.isSuccess,
  });
  const recent = useQuery({
    queryKey: keys.knowledge.recent(projectId),
    queryFn: () => knowledgeApi.recent(projectId),
    enabled: project.isSuccess,
  });
  const versions = useQuery({
    queryKey: keys.knowledge.versions(projectId),
    queryFn: () => knowledgeApi.versions(projectId),
    enabled: project.isSuccess,
  });
  const activity = useProjectActivity(
    projectId,
    (sources.data?.sources ?? []).map((s) => s.id),
  );

  // The page is laid out at once, in its final places, and comes in whole once what
  // shapes it is read: shown piece by piece, the panel and the conversation would each
  // jump as their reads came in. Meanwhile only the mark at its head draws itself. Each
  // read once, answered or failed; one asked again (no knowledge yet, asked again) is
  // pending again, and must not take the page away. One that hangs is not waited for
  // past ARRIVAL_WAIT_MS: the page comes in, and that read fills in when it comes.
  const shaping =
    project.isSuccess &&
    ([sources, knowledge, documents, changes, versions, recent].some((q) => !q.isFetched) ||
      (canImprove && !passedOn.isFetched));
  const arriving = project.isPending || (arrivedAt !== projectId && shaping);
  if (project.isSuccess && !shaping && arrivedAt !== projectId) setArrivedAt(projectId);
  const waitingOn = project.isSuccess && arrivedAt !== projectId ? projectId : null;
  useEffect(() => {
    if (!waitingOn) return;
    const id = setTimeout(() => setArrivedAt(waitingOn), ARRIVAL_WAIT_MS);
    return () => clearTimeout(id);
  }, [waitingOn]);
  const role = project.data?.role ?? 'viewer';
  if (project.isError) {
    // A project not there, or not this person's, has no page; any other failure is said.
    const status = project.error instanceof ApiError ? project.error.status : 0;
    if (status === 404 || status === 403) return <NotFound />;
    return (
      <div className="page-status">
        <LoadError error={project.error} onRetry={() => void project.refetch()} />
      </div>
    );
  }
  // What the project is made of, when a read of it failed: said, with a way to read again,
  // rather than shown as a project with no data. No knowledge applied yet is not a failure.
  const failed: { error: Error | null; refetch: () => unknown }[] = [
    knowledge.isError && !isAbsent(knowledge.error) ? knowledge : null,
    ...[sources, documents, changes, versions, recent].filter((q) => q.isError),
  ].filter((q) => q !== null);

  const items = summaries(
    sources.data?.sources.length,
    documents.data ? currentDocuments(documents.data).length : undefined,
  );
  const openKnowledge = (
    knowledgeAt?: View,
    knowledgeVersion?: number,
    knowledgeTrace?: AnswerTrace,
  ) =>
    setModal({ selected: 'knowledge', knowledgeAt, knowledgeVersion, knowledgeTrace, origin: {} });
  // A saved source opens in the sources window, where its analysis shows progress.
  const openSource = (sourceId: string) =>
    setModal({ selected: 'databases', sourceId, origin: {} });
  return (
    <StewardDock projectId={projectId} canEdit={role !== 'viewer'}>
      <div className="project-canvas">
        {failed.length > 0 && (
          <div className="project-load-error">
            <LoadError
              error={failed[0].error}
              compact
              onRetry={() => failed.forEach((q) => void q.refetch())}
            />
          </div>
        )}
        <div className="glass-workspace" data-arriving={arriving || undefined}>
          <div className="arrival-part" inert={arriving}>
            <KnowledgePanel
              snapshot={knowledge.data?.snapshot}
              changes={changes.data?.changes ?? []}
              versions={versions.data?.versions ?? []}
              sources={items}
              running={activity.running}
              recent={recent.data?.reached}
              onOpenKnowledge={openKnowledge}
              onOpenSources={(selected, rect) => setModal({ selected, origin: originOf(rect) })}
              passedOn={passedOn.data?.passed_on ?? 0}
              onOpenPassedOn={() => setPassedOnOpen(true)}
              onOpenPending={() => setReviewing('pending')}
              onOpenProposals={() => setReviewing('proposals')}
              onOpenOverlaps={() => setReviewing('overlaps')}
            />
          </div>
          <Questions
            arriving={arriving}
            onTrace={setAnswerTrace}
            projectId={projectId}
            name={project.data?.name ?? ''}
            enabled={(sources.data?.sources.length ?? 0) > 0}
            sourceCount={sources.data?.sources.length ?? 0}
            sourcesKnown={sources.isSuccess}
            running={activity.running[0]}
            canConnect={role !== 'viewer'}
            onAskReady={(send) => {
              askHere.current = send;
            }}
            onStart={(how) => {
              if (how === 'database') setConnecting(true);
              else if (how === 'csv') setUploading(true);
              else
                setModal({ selected: how === 'documents' ? 'documents' : 'databases', origin: {} });
            }}
            canEdit={canImprove}
            onOpenKnowledge={(trace) => openKnowledge(undefined, undefined, trace)}
          />
        </div>

        <SourcesModal
          projectId={projectId}
          open={modal !== null}
          selected={modal?.selected}
          knowledgeAt={modal?.knowledgeAt}
          knowledgeVersion={modal?.knowledgeVersion}
          knowledgeTrace={modal?.knowledgeTrace}
          sourceId={modal?.sourceId}
          origin={modal?.origin ?? {}}
          items={items}
          sources={sources.data?.sources}
          canEdit={role !== 'viewer'}
          canManage={role === 'owner'}
          onSelect={(selected) => setModal((current) => current && { ...current, selected })}
          onOpenSource={(sourceId) => setModal((current) => current && { ...current, sourceId })}
          onClose={() => setModal(null)}
          onConnect={() => {
            setModal(null);
            setConnecting(true);
          }}
          onAsk={(question) => {
            setModal(null);
            askHere.current?.(question);
          }}
        />
        {activity.finished && (
          <div className="toast" role="status">
            <span className="toast-dot" data-status={activity.finished.status} aria-hidden="true" />
            {activity.finished.status === 'succeeded'
              ? t('page.analysisDone', { version: activity.finished.knowledge_version ?? '' })
              : t('page.analysisFailed')}
            <button type="button" onClick={activity.dismiss} aria-label={t('page.dismiss')}>
              ×
            </button>
          </div>
        )}
        <PendingReview
          projectId={projectId}
          snapshot={knowledge.data?.snapshot}
          canApply={canImprove}
          open={reviewing === 'pending'}
          onClose={() => setReviewing(null)}
        />
        <OverlapReview
          projectId={projectId}
          snapshot={knowledge.data?.snapshot}
          open={reviewing === 'overlaps'}
          onClose={() => setReviewing(null)}
        />
        <ProposalReview
          projectId={projectId}
          snapshot={knowledge.data?.snapshot}
          canApply={canImprove}
          open={reviewing === 'proposals'}
          onClose={() => setReviewing(null)}
          onOpenKnowledge={(at) => openKnowledge(at)}
        />
        <FallthroughDialog
          projectId={projectId}
          open={passedOnOpen}
          onClose={() => setPassedOnOpen(false)}
        />
        <CsvUploadDialog
          projectId={projectId}
          open={uploading}
          onClose={() => setUploading(false)}
          onSaved={openSource}
        />
        <ConnectDatabaseDialog
          projectId={projectId}
          open={connecting}
          onClose={() => setConnecting(false)}
          onSaved={openSource}
          onChooseCsv={() => setUploading(true)}
        />
      </div>
    </StewardDock>
  );
}
