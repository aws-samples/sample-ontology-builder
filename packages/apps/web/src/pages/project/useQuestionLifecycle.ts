import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type Dispatch,
  type SetStateAction,
} from 'react';
import {
  answersStream,
  askStreamed,
  streamed,
  type AnswerEvent,
  type Following,
} from '../../lib/answerStream';
import { keys } from '../../lib/query-keys';
import { ApiError } from '../../lib/api';
import {
  isRunning,
  pollEvery,
  questionsApi,
  sending,
  type ClarificationBatchItem,
  type ClarifyReply,
  type Question,
} from '../../lib/questions';
import { threadOf } from './question-thread';
import {
  agentTurns,
  askAgent,
  leaveAgent,
  resumeAgent,
  mergeTurns,
  turnActive,
  type AgentTurn,
  type AgentConnection,
} from '../../lib/agentChat';
import { advanceLive, type LiveTurn } from '../../lib/agentProgress';
import { useRealtimeQueries, useRealtimeQuery } from '../../lib/useRealtime';
import { liveInterval } from '../../lib/realtime';

/**
 * The questions of the conversation open, from asked to settled: the conversations and
 * the open one read; a question asked streamed from the answerer, or asked of the API and
 * its running questions polled; replied to, stopped, remembered, compared, verified. What
 * is written comes in as `setText`: emptied when asked, given back when the ask fails.
 */
export function useQuestionLifecycle({
  projectId,
  enabled,
  current,
  setCurrent,
  model,
  setText,
  useAgent,
}: {
  projectId: string;
  enabled: boolean;
  current: string | null;
  setCurrent: (id: string | null) => void;
  model: string | undefined;
  setText: Dispatch<SetStateAction<string>>;
  useAgent: boolean;
}) {
  const queryClient = useQueryClient();
  // Each turn's state is held under its project and its id (scoped): what a screen shows
  // of a project is that project's alone, whichever it showed before.
  const scoped = (id: string) => `${projectId}/${id}`;
  const [connectionsHeld, setConnections] = useState<Record<string, AgentConnection>>({});
  // What each agent turn's stream said it is doing, and the results it settled early. Kept
  // across reconnects (a replay changes nothing) and after the turn ends (parts stay put).
  const [liveHeld, setLive] = useState<Record<string, LiveTurn>>({});
  const connections = useMemo(
    () => ofProject(connectionsHeld, projectId),
    [connectionsHeld, projectId],
  );
  const live = useMemo(() => ofProject(liveHeld, projectId), [liveHeld, projectId]);
  const liveTurns = useRealtimeQuery(
    projectId,
    'agent_turn',
    keys.agentTurns(projectId, current),
    '',
    enabled &&
      current !== null &&
      useAgent &&
      !Object.values(connections).some((state) => ['live', 'connecting'].includes(state)),
  );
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
  const turns = useQuery({
    queryKey: keys.agentTurns(projectId, current),
    queryFn: async () => {
      const read = await agentTurns.list(projectId, current!);
      const kept = queryClient.getQueryData<{ turns: AgentTurn[] }>(
        keys.agentTurns(projectId, current),
      );
      return { turns: mergeTurns(read.turns, kept?.turns ?? []) };
    },
    // Read only where agent chat is on: off, the screen asks what it asked before.
    enabled: enabled && current !== null && useAgent && liveTurns !== 'connecting',
    refetchInterval: (q) => {
      const running = Boolean(
        q.state.data?.turns?.some(
          (turn) => turnActive(turn) && !['live', 'connecting'].includes(connections[turn.id]),
        ),
      );
      return liveInterval(liveTurns, running, running ? 2000 : false);
    },
  });
  // The questions the answerer is streaming to this screen: their steps and their answer
  // come as they happen, so they are not read again while the stream lasts.
  const [streaming, setStreaming] = useState<ReadonlySet<string>>(() => new Set());
  // While a question runs, it alone is read again, every two seconds, not the whole
  // conversation with every answer's rows; each reading takes its place in the
  // conversation, and a question settled is read no more.
  const runningQuestions = (questions.data?.questions ?? []).filter(
    (q) => isRunning(q) && !streaming.has(scoped(q.id)),
  );
  const liveQuestions = useRealtimeQueries(
    projectId,
    'question',
    runningQuestions.map((q) => ({
      resourceId: q.id,
      key: keys.question(projectId, q.conversation_id, q.id),
    })),
  );
  useQueries({
    queries: runningQuestions.map((running) => ({
      queryKey: keys.question(projectId, running.conversation_id, running.id),
      queryFn: async ({ signal }) => {
        const read = await questionsApi.question(projectId, running.id, signal);
        if (!signal.aborted) {
          queryClient.setQueryData<{ questions: Question[] }>(
            keys.conversation(projectId, read.conversation_id),
            (held) =>
              held && { questions: held.questions.map((q) => (q.id === read.id ? read : q)) },
          );
        }
        return read;
      },
      initialData: running,
      initialDataUpdatedAt: questions.dataUpdatedAt,
      staleTime: 0,
      refetchInterval: () => liveInterval(liveQuestions, true, pollEvery(running.asked_at)),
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
    void queryClient.invalidateQueries({ queryKey: keys.agentTurns(projectId, conversationId) });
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
  const thisRender: Following = {
    agent: (turn) => {
      const key = keys.agentTurns(projectId, turn.conversation_id);
      const previous = queryClient
        .getQueryData<{ turns: AgentTurn[] }>(key)
        ?.turns.find((t) => t.id === turn.id);
      if ((previous?.revision ?? -1) > (turn.revision ?? 0) && !turn.withheld) return;
      queryClient.setQueryData<{ turns: AgentTurn[] }>(key, (kept) => ({
        turns: [...(kept?.turns ?? []).filter((t) => t.id !== turn.id), turn],
      }));
      if (!previous || previous.status !== turn.status)
        void queryClient.invalidateQueries({ queryKey: keys.agentAvailability(projectId) });
      // Text chunks do not reload every table in the conversation.
      if (
        !previous ||
        previous.status !== turn.status ||
        previous.withheld !== turn.withheld ||
        previous.question_ids.join(',') !== turn.question_ids.join(',')
      )
        void queryClient.invalidateQueries({
          queryKey: keys.conversation(projectId, turn.conversation_id),
        });
    },
    live: (event) =>
      setLive((kept) => {
        const key = scoped(event.turn_id);
        const next = advanceLive(kept[key], event, Date.now());
        return next === kept[key] ? kept : { ...kept, [key]: next };
      }),
    connection: (question, state) => {
      const key = scoped(question.id);
      setConnections((kept) => (kept[key] === state ? kept : { ...kept, [key]: state }));
    },
    accepted: (taken) => setStreaming((held) => new Set(held).add(scoped(taken.id))),
    changed: (taken, event: AnswerEvent) => {
      const step = (q: Question) => (q.id === taken.id ? streamed(q, event) : q);
      queryClient.setQueryData<{ questions: Question[] }>(
        keys.conversation(projectId, taken.conversation_id),
        (held) => held && { questions: held.questions.map(step) },
      );
      setSent((held) => held && step(held));
    },
    ended: (taken) => {
      setStreaming((held) => new Set([...held].filter((id) => id !== scoped(taken.id))));
      refresh(taken.conversation_id);
    },
  };
  // One observer per project this screen shows, telling its latest render while that
  // render is of the same project: a stream it joins again is joined once
  // (agentChat.resumeAgent). The screen moved to another project, or gone, it leaves the
  // project's streams, which go on (REVIEW 4b350ef47 #2: A's events went to B's cache).
  const latest = useRef({ project: projectId, told: thisRender });
  useLayoutEffect(() => {
    latest.current = { project: projectId, told: thisRender };
  });
  const following = useMemo<Following>(() => {
    const told = () => (latest.current.project === projectId ? latest.current.told : null);
    return {
      agent: (turn) => told()?.agent?.(turn),
      live: (event) => told()?.live?.(event),
      connection: (question, state) => told()?.connection?.(question, state),
      accepted: (question) => told()?.accepted?.(question),
      changed: (question, event) => told()?.changed(question, event),
      ended: (question) => told()?.ended(question),
    };
  }, [projectId]);
  useEffect(
    () => () => {
      leaveAgent(following);
      // What it held of the project left: joined again, its streams tell it anew.
      const kept = <T>(held: Record<string, T>) =>
        Object.fromEntries(
          Object.entries(held).filter(([key]) => !key.startsWith(`${projectId}/`)),
        );
      setConnections(kept);
      setLive(kept);
    },
    [following, projectId],
  );
  const ask = useMutation({
    mutationFn: (question: string) =>
      useAgent
        ? askAgent({ projectId, question, conversationId: current, modelId: model }, following)
        : answersStream()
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
    onError: (error, question) => {
      if (error instanceof ApiError && error.status === 429)
        void queryClient.invalidateQueries({ queryKey: keys.agentAvailability(projectId) });
      setSent(null);
      // What was written comes back to be sent again, unless something new was begun.
      setText((written) => written || question);
    },
  });
  const reply = useMutation({
    mutationFn: ({
      id,
      answer,
      batch,
    }: {
      id: string;
      answer: ClarifyReply;
      batch?: ClarificationBatchItem[];
    }) =>
      useAgent
        ? askAgent(
            {
              projectId,
              question: originalQuestion(id),
              conversationId: current,
              replyTo: id,
              reply: answer,
              ...(batch ? { replyBatch: batch } : {}),
            },
            following,
          )
        : answersStream()
          ? askStreamed({ projectId, replyTo: id, reply: answer }, following)
          : questionsApi.reply(projectId, id, answer),
    onSuccess: (asked) => {
      refresh(asked.conversation_id);
      void queryClient.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 429)
        void queryClient.invalidateQueries({ queryKey: keys.agentAvailability(projectId) });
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
    mutationFn: async (id: string) => {
      const turn = turns.data?.turns?.find((t) => t.id === id || t.question_ids.includes(id));
      // Once orchestration has ended, independently running children own their
      // cancellation. Cancelling their completed parent would not stop that work.
      if (!turn || !turnActive(turn)) return questionsApi.cancel(projectId, id);
      const receipt = await agentTurns.cancel(projectId, turn.id);
      following.agent?.(receipt.turn);
      return receipt.question;
    },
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
  const { pending, thread } = threadOf(fetched, sent, current);
  function originalQuestion(id: string) {
    // A split part's card belongs to the turn that asked its parent (its agent_turn_id).
    const owner =
      turns.data?.turns?.find((turn) => turn.question_ids.includes(id))?.id ||
      thread.find((q) => q.id === id)?.agent_turn_id;
    return thread.find((q) => q.id === (owner || id))?.question ?? '';
  }
  // Opening a conversation resumes observing its saved turn, not asking it again.
  useEffect(() => {
    for (const turn of turns.data?.turns ?? []) {
      if (!turnActive(turn) || connections[turn.id]) continue;
      const question = thread.find((q) => q.id === turn.id);
      if (question) void resumeAgent(projectId, question, following).catch(() => {});
    }
    // Following writes the shared query cache; reconnect only on turn/connection changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [turns.data, connections, projectId, current]);
  // A reply's new knowledge version arrives when the repeated question finishes.
  const learned = thread.filter((q) => q.knowledge_added).length;
  useEffect(() => {
    if (learned) void queryClient.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
  }, [learned, projectId, queryClient]);
  return {
    turns: turns.data?.turns ?? [],
    connections,
    live,
    resume: (id: string) => {
      const question = thread.find((q) => q.id === id);
      if (question)
        void resumeAgent(projectId, question, following).catch(() =>
          refresh(question.conversation_id),
        );
    },
    conversations,
    questions,
    thread,
    pending,
    cards,
    follow,
    /** The answer just asked goes on the desk no more: one was picked. */
    unfollow: () => setFollow(null),
    /** A new conversation begun: the question just sent is not shown in it. */
    forgetSent: () => setSent(null),
    ask,
    reply,
    stop,
    remember,
    compare,
    verify,
  };
}

/** The entries of `held` (keyed `project/id`) of one project, by their id. */
function ofProject<T>(held: Record<string, T>, project: string): Record<string, T> {
  const prefix = `${project}/`;
  return Object.fromEntries(
    Object.entries(held)
      .filter(([key]) => key.startsWith(prefix))
      .map(([key, value]) => [key.slice(prefix.length), value]),
  );
}
