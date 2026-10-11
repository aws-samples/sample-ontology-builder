import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState, type Dispatch, type SetStateAction } from 'react';
import {
  answersStream,
  askStreamed,
  streamed,
  type AnswerEvent,
  type Following,
} from '../../lib/answerStream';
import { keys } from '../../lib/query-keys';
import {
  isRunning,
  pollEvery,
  questionsApi,
  sending,
  type ClarifyReply,
  type Question,
} from '../../lib/questions';
import { threadOf } from './question-thread';
import {
  agentChat,
  agentTurns,
  askAgent,
  resumeAgent,
  turnActive,
  type AgentTurn,
} from '../../lib/agentChat';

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
}: {
  projectId: string;
  enabled: boolean;
  current: string | null;
  setCurrent: (id: string | null) => void;
  model: string | undefined;
  setText: Dispatch<SetStateAction<string>>;
}) {
  const queryClient = useQueryClient();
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
    queryFn: () => agentTurns.list(projectId, current!),
    // Read only where agent chat is on: off, the screen asks what it asked before.
    enabled: enabled && current !== null && agentChat(),
    refetchInterval: (q) => (q.state.data?.turns?.some(turnActive) ? 1000 : false),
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
  const following: Following = {
    agent: (turn) => {
      queryClient.setQueryData<{ turns: AgentTurn[] }>(
        keys.agentTurns(projectId, turn.conversation_id),
        (kept) => ({ turns: [...(kept?.turns ?? []).filter((t) => t.id !== turn.id), turn] }),
      );
      void queryClient.invalidateQueries({
        queryKey: keys.conversation(projectId, turn.conversation_id),
      });
    },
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
      agentChat()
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
    onError: (_, question) => {
      setSent(null);
      // What was written comes back to be sent again, unless something new was begun.
      setText((written) => written || question);
    },
  });
  const reply = useMutation({
    mutationFn: ({ id, answer }: { id: string; answer: ClarifyReply }) =>
      agentChat()
        ? askAgent(
            {
              projectId,
              question: (questions.data?.questions ?? []).find((q) => q.id === id)?.question ?? '',
              conversationId: current,
              replyTo: id,
              reply: answer,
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
      return turn
        ? (await agentTurns.cancel(projectId, turn.id)).question
        : questionsApi.cancel(projectId, id);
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
  // A reply's new knowledge version arrives when the repeated question finishes.
  const learned = thread.filter((q) => q.knowledge_added).length;
  useEffect(() => {
    if (learned) void queryClient.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
  }, [learned, projectId, queryClient]);
  return {
    turns: turns.data?.turns ?? [],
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
