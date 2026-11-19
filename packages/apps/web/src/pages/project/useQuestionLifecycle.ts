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
import { evaluationKeys } from '../../lib/evaluations';
import { keys } from '../../lib/query-keys';
import { ApiError } from '../../lib/api';
import { mergeQuestionSnapshot, newestQuestion } from '../../lib/question-cache';
import {
  blockedConversationRead,
  conversationEpoch,
  revokeConversationEpoch,
  snapshotConversationEpochs,
  transientConversationError,
  type ConversationRead,
} from '../../lib/conversation-read';
import {
  isRunning,
  pollEvery,
  questionsApi,
  sending,
  type ClarificationBatchItem,
  type ClarifyReply,
  type Question,
  type Conversation,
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

type Access = {
  conversationId: string | null;
  epoch: symbol;
  allowed: boolean;
};
type Observation = {
  access: Access;
  ids: Set<string>;
  following: Following;
};

/** Completion can precede the list projection and its child-result notifications. */
function awaitingCompletedResults(questions: Question[], turns: AgentTurn[]): boolean {
  const byId = new Map(questions.map((question) => [question.id, question]));
  const pending = questions
    .filter(
      (question) => question.status === 'chat' && !question.withheld && !question.cancel_requested,
    )
    .flatMap((question) => question.parts ?? []);
  for (const turn of turns) {
    if (turn.status !== 'completed' || turn.withheld || turn.cancel_requested) continue;
    const parent = byId.get(turn.id);
    if (parent?.withheld || parent?.cancel_requested) continue;
    if (!parent || isRunning(parent)) return true;
    pending.push(...turn.question_ids);
  }
  const seen = new Set<string>();
  while (pending.length) {
    const id = pending.pop()!;
    if (seen.has(id)) continue;
    seen.add(id);
    const question = byId.get(id);
    if (!question) return true;
    if (
      question.withheld ||
      question.cancel_requested ||
      ['failed', 'cancelled'].includes(question.status)
    )
      continue;
    if (isRunning(question)) return true;
    pending.push(...(question.parts ?? []));
  }
  return false;
}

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
  const admitted = useRef(new Set<string>());
  const observations = useRef(new Map<string, Set<Observation>>());
  const [sent, setSent] = useState<Question | null>(null);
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
    queryFn: async () => {
      const began = snapshotConversationEpochs(queryClient, projectId);
      const read = await questionsApi.conversations(projectId);
      return {
        ...read,
        conversations: read.conversations.filter(
          (conversation) =>
            began(conversation.id) === conversationEpoch(queryClient, projectId, conversation.id) &&
            !queryClient.getQueryData<ConversationRead>(
              keys.conversation(projectId, conversation.id),
            )?.blockedRead,
        ),
      };
    },
    enabled,
  });
  const questions = useQuery<ConversationRead>({
    queryKey: keys.conversation(projectId, current),
    queryFn: async ({ signal }) => {
      const key = keys.conversation(projectId, current);
      let began = queryClient.getQueryData<ConversationRead>(key);
      const previousError = queryClient.getQueryState(key)?.error;
      // Also adopt a protected error already in a shared query cache on mount.
      if (!began?.blockedRead && previousError && !transientConversationError(previousError)) {
        began = denyConversation(current!, previousError);
      }
      const beganEpoch = conversationEpoch(queryClient, projectId, current);
      const startedWith = new Map(
        (began?.questions ?? []).map((question) => [question.id, question]),
      );
      let read: { questions: Question[] };
      try {
        read = await questionsApi.inConversation(projectId, current!);
      } catch (error) {
        const now = queryClient.getQueryData<ConversationRead>(key);
        // A cancelled or older read cannot revoke a newer successful projection.
        if (signal.aborted || conversationEpoch(queryClient, projectId, current) !== beganEpoch) {
          return (
            now ?? {
              questions: [],
              accessEpoch: conversationEpoch(queryClient, projectId, current),
            }
          );
        }
        if (!transientConversationError(error)) denyConversation(current!, error);
        throw error;
      }
      const kept = queryClient.getQueryData<ConversationRead>(key);
      // A read begun before an access denial cannot revive its stale projection.
      if (signal.aborted || conversationEpoch(queryClient, projectId, current) !== beganEpoch)
        return (
          kept ?? { questions: [], accessEpoch: conversationEpoch(queryClient, projectId, current) }
        );
      if (kept?.blockedRead) {
        void queryClient.invalidateQueries({ queryKey: keys.agentTurns(projectId, current) });
        void queryClient.invalidateQueries({
          queryKey: keys.conversations(projectId),
          exact: true,
        });
      }
      const epoch = fenceProjection(current!, read.questions, kept?.questions ?? []);
      if (epoch !== beganEpoch) {
        const returned = new Set(read.questions.map((question) => question.id));
        setSent((held) =>
          held?.conversation_id === current && !returned.has(held.id) ? null : held,
        );
      }
      return {
        ...read,
        accessEpoch: epoch,
        // A complete list at a new projection boundary is authoritative. Missing
        // old-scope admissions must not be appended to the freshly served rows.
        questions:
          epoch !== beganEpoch
            ? read.questions
            : mergeQuestionSnapshot(
                read.questions,
                kept?.questions ?? [],
                (question) =>
                  admitted.current.has(scoped(question.id)) ||
                  startedWith.get(question.id) !== question,
              ),
      };
    },
    enabled: enabled && current !== null,
    refetchInterval: (query) => {
      const data = query.state.data;
      if (!data || data.blockedRead) return false;
      const heldTurns = queryClient.getQueryData<{ turns: AgentTurn[] }>(
        keys.agentTurns(projectId, current),
      );
      // A live connection does not prove that the final child snapshot arrived.
      // Reconcile this handoff even when no further realtime event is delivered.
      return awaitingCompletedResults(data.questions, heldTurns?.turns ?? []) ? 2000 : false;
    },
  });
  const turns = useQuery({
    queryKey: keys.agentTurns(projectId, current),
    queryFn: async () => {
      const key = keys.conversation(projectId, current);
      const beganEpoch = conversationEpoch(queryClient, projectId, current);
      const read = await agentTurns.list(projectId, current!);
      const now = queryClient.getQueryData<ConversationRead>(key);
      const kept = queryClient.getQueryData<{ turns: AgentTurn[] }>(
        keys.agentTurns(projectId, current),
      );
      if (now?.blockedRead) return { turns: [] };
      if (conversationEpoch(queryClient, projectId, current) !== beganEpoch)
        return kept ?? { turns: [] };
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
    (q) => !q.withheld && isRunning(q) && !streaming.has(scoped(q.id)),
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
        const beganEpoch = conversationEpoch(queryClient, projectId, running.conversation_id);
        const read = await questionsApi.question(projectId, running.id, signal);
        let projected = read;
        const key = keys.conversation(projectId, read.conversation_id);
        const held = queryClient.getQueryData<ConversationRead>(key);
        if (
          !signal.aborted &&
          held &&
          !held.blockedRead &&
          conversationEpoch(queryClient, projectId, running.conversation_id) === beganEpoch
        ) {
          const epoch = fenceProjection(read.conversation_id, [read], held.questions);
          queryClient.setQueryData<ConversationRead>(key, {
            ...held,
            accessEpoch: epoch,
            questions: held.questions.map((q) => {
              if (q.id !== read.id) return q;
              projected = epoch !== beganEpoch ? read : newestQuestion(read, q);
              return projected;
            }),
          });
        }
        return projected;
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
    onSuccess: (question) => {
      refresh(question.conversation_id);
      // A confirmed answer is kept as a reference case too.
      void queryClient.invalidateQueries({ queryKey: evaluationKeys.cases(projectId) });
      void queryClient.invalidateQueries({ queryKey: keys.verified(projectId) });
    },
  });
  const refresh = (conversationId: string) => {
    void queryClient.invalidateQueries({ queryKey: keys.conversation(projectId, conversationId) });
    void queryClient.invalidateQueries({ queryKey: keys.conversations(projectId) });
    void queryClient.invalidateQueries({ queryKey: keys.agentTurns(projectId, conversationId) });
  };
  const retainAccepted = (question: Question) => {
    admitted.current.add(scoped(question.id));
    queryClient.setQueryData<ConversationRead>(
      keys.conversation(projectId, question.conversation_id),
      (held) =>
        held?.blockedRead || held?.questions.some((item) => item.id === question.id)
          ? held
          : {
              ...held,
              accessEpoch: conversationEpoch(queryClient, projectId, question.conversation_id),
              questions: [...(held?.questions ?? []), question],
            },
    );
  };
  // The question just asked: its answer goes on the desk when it comes.
  const [follow, setFollow] = useState<string | null>(null);
  // A question sent keeps the card it was shown in once the API names it.
  const [cards, setCards] = useState<Record<string, string>>({});
  // A question streamed by the answerer: each step and its answer put where the screen
  // reads the question (its conversation, the one just sent); once the stream ends, from
  // the API again, read as any other.
  const thisRender: Following = {
    agent: (turn) => {
      if (
        queryClient.getQueryData<ConversationRead>(
          keys.conversation(projectId, turn.conversation_id),
        )?.blockedRead
      )
        return;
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
    live: (event) => {
      if (event.type === 'result_ready' || event.type === 'calculation_ready') {
        const question = event.question;
        const key = keys.conversation(projectId, question.conversation_id);
        const held = queryClient.getQueryData<ConversationRead>(key);
        const before = conversationEpoch(queryClient, projectId, question.conversation_id);
        const epoch = fenceProjection(question.conversation_id, [question], held?.questions ?? []);
        if (held && !held.blockedRead && epoch !== before) {
          // The event contains a fresh scoped GET. Update its cached child before
          // cached-result precedence can hide the newly restricted/restored fields.
          queryClient.setQueryData<ConversationRead>(key, {
            ...held,
            accessEpoch: epoch,
            questions: held.questions.map((previous) =>
              previous.id === question.id ? question : previous,
            ),
          });
        } else if (event.type === 'calculation_ready' && held && !held.blockedRead) {
          // The event is a fresh scoped GET. Its revision prevents a reconnect's
          // old preview from restoring one a newer running snapshot removed.
          const previous = held.questions.find((item) => item.id === question.id);
          const current = newestQuestion(question, previous);
          queryClient.setQueryData<ConversationRead>(key, {
            ...held,
            questions: previous
              ? held.questions.map((item) => (item.id === question.id ? current : item))
              : [...held.questions, current],
          });
        }
      }
      // A projection boundary clears the old owner's live state first. Keep this
      // current event after that fence without restoring its earlier ready siblings.
      setLive((kept) => {
        const key = scoped(event.turn_id);
        const next = advanceLive(kept[key], event, Date.now());
        return next === kept[key] ? kept : { ...kept, [key]: next };
      });
    },
    connection: (question, state) => {
      const key = scoped(question.id);
      setConnections((kept) => (kept[key] === state ? kept : { ...kept, [key]: state }));
    },
    accepted: (taken) => {
      retainAccepted(taken);
      setStreaming((held) => new Set(held).add(scoped(taken.id)));
    },
    changed: (taken, event: AnswerEvent) => {
      const key = keys.conversation(projectId, taken.conversation_id);
      const previous = queryClient.getQueryData<ConversationRead>(key);
      const epoch = fenceProjection(
        taken.conversation_id,
        event.type === 'answer' ? [event.question] : [],
        previous?.questions ?? [],
      );
      const step = (q: Question) => (q.id === taken.id ? newestQuestion(streamed(q, event), q) : q);
      queryClient.setQueryData<ConversationRead>(key, (held) =>
        held && !held.blockedRead
          ? { ...held, accessEpoch: epoch, questions: held.questions.map(step) }
          : held,
      );
      setSent((held) => held && step(held));
    },
    ended: (taken) => {
      setStreaming((held) => new Set([...held].filter((id) => id !== scoped(taken.id))));
      refresh(taken.conversation_id);
    },
  };
  // An observer belongs to one project's conversation and access epoch. It can tell
  // the latest render only while both remain valid; switching projects or revoking
  // access never lets the old stream overwrite the new projection.
  const latest = useRef({ project: projectId, told: thisRender });
  useLayoutEffect(() => {
    latest.current = { project: projectId, told: thisRender };
  });
  function captureAccess(conversationId: string | null): Access {
    const key = keys.conversation(projectId, conversationId);
    const read = queryClient.getQueryData<ConversationRead>(key);
    const error = queryClient.getQueryState(key)?.error;
    return {
      conversationId,
      epoch: conversationEpoch(queryClient, projectId, conversationId),
      allowed: !read?.blockedRead && !(error && !transientConversationError(error)),
    };
  }
  function hasAccess(access: Access, arrived = access.conversationId): boolean {
    if (!access.allowed || latest.current.project !== projectId) return false;
    if (access.conversationId !== null && arrived !== access.conversationId) return false;
    if (arrived === null) return true;
    const now = queryClient.getQueryData<ConversationRead>(keys.conversation(projectId, arrived));
    return !now?.blockedRead && conversationEpoch(queryClient, projectId, arrived) === access.epoch;
  }
  function observe(access: Access): Following {
    let registered = observations.current.get(projectId);
    if (!registered) {
      registered = new Set<Observation>();
      observations.current.set(projectId, registered);
    }
    if (access.conversationId !== null) {
      for (const observation of registered)
        if (
          observation.access.conversationId === access.conversationId &&
          observation.access.epoch === access.epoch
        )
          return observation.following;
    }
    const ids = new Set<string>();
    const observation: Observation = { access: { ...access }, ids, following: null! };
    const know = (question: Pick<Question, 'id' | 'conversation_id'>) => {
      if (observation.access.conversationId === null)
        observation.access.conversationId = question.conversation_id;
      if (!hasAccess(observation.access, question.conversation_id)) return false;
      ids.add(question.id);
      return true;
    };
    const told = () => (hasAccess(observation.access) ? latest.current.told : null);
    observation.following = {
      accessEpoch: access.epoch,
      agent: (turn) => {
        if (know(turn)) told()?.agent?.(turn);
      },
      live: (event) => {
        if (!told()) return;
        ids.add(event.turn_id);
        told()?.live?.(event);
      },
      connection: (question, state) => {
        if (know(question)) told()?.connection?.(question, state);
      },
      accepted: (question) => {
        if (know(question)) told()?.accepted?.(question);
      },
      changed: (question, event) => {
        if (know(question)) told()?.changed(question, event);
      },
      ended: (question) => {
        if (know(question)) told()?.ended(question);
      },
    };
    registered.add(observation);
    return observation.following;
  }
  function fenceProjection(
    conversationId: string,
    incoming: Question[],
    previous: Question[],
  ): symbol {
    const prior = new Map(previous.map((question) => [question.id, question]));
    const changed = new Set(
      incoming
        .filter(
          (question) =>
            (question.withheld && question.withheld !== prior.get(question.id)?.withheld) ||
            (question.projection_scope &&
              question.projection_scope !== prior.get(question.id)?.projection_scope) ||
            (prior.get(question.id)?.projection_scope && !question.projection_scope) ||
            (prior.get(question.id)?.withheld && !question.withheld),
        )
        .map((question) => question.id),
    );
    if (!changed.size) return conversationEpoch(queryClient, projectId, conversationId);
    // Markers certify the returned row, not sibling access. A full GET or answer
    // projection removing a marker also fences older narrow observers after recovery.
    // Retain other rows and drafts, but no older request or observer may replace this view.
    const epoch = revokeConversationEpoch(queryClient, projectId, conversationId);
    const turns = queryClient.getQueryData<{ turns: AgentTurn[] }>(
      keys.agentTurns(projectId, conversationId),
    );
    const owners = new Set(changed);
    for (const question of [...previous, ...incoming])
      if (changed.has(question.id) && question.agent_turn_id) owners.add(question.agent_turn_id);
    for (const turn of turns?.turns ?? [])
      if (turn.question_ids.some((id) => changed.has(id))) owners.add(turn.id);
    const ids = new Set([
      ...previous.map((question) => question.id),
      ...(turns?.turns ?? []).map((turn) => turn.id),
    ]);
    for (const observation of observations.current.get(projectId) ?? []) {
      if (observation.access.conversationId !== conversationId) continue;
      for (const id of observation.ids) ids.add(id);
      leaveAgent(observation.following);
    }
    const scopedIds = new Set([...ids].map(scoped));
    const keep = <T>(held: Record<string, T>) =>
      Object.fromEntries(Object.entries(held).filter(([key]) => !scopedIds.has(key)));
    setConnections(keep);
    setLive((held) =>
      Object.fromEntries(
        Object.entries(held).filter(
          ([key, value]) =>
            ![...owners].some((id) => key === scoped(id)) &&
            !value.ready.some(
              (part) =>
                part.question.conversation_id === conversationId && changed.has(part.part_id),
            ),
        ),
      ),
    );
    queryClient.setQueryData<{ turns: AgentTurn[] }>(
      keys.agentTurns(projectId, conversationId),
      (held) => held && { turns: held.turns.filter((turn) => !owners.has(turn.id)) },
    );
    setStreaming((held) => new Set([...held].filter((key) => !scopedIds.has(key))));
    setSent((held) => (held && owners.has(held.id) ? null : held));
    setFollow((held) => (held && owners.has(held) ? null : held));
    void queryClient.invalidateQueries({
      queryKey: keys.agentTurns(projectId, conversationId),
      exact: true,
    });
    return epoch;
  }
  function denyConversation(conversationId: string, error: unknown): ConversationRead {
    const key = keys.conversation(projectId, conversationId);
    const prior = queryClient.getQueryData<ConversationRead>(key);
    const turns = queryClient.getQueryData<{ turns: AgentTurn[] }>(
      keys.agentTurns(projectId, conversationId),
    );
    const ids = new Set([
      ...(prior?.questions ?? []).map((question) => question.id),
      ...(turns?.turns ?? []).map((turn) => turn.id),
    ]);
    for (const observation of observations.current.get(projectId) ?? []) {
      if (observation.access.conversationId !== conversationId) continue;
      for (const id of observation.ids) ids.add(id);
      leaveAgent(observation.following);
    }
    const scopedIds = new Set([...ids].map(scoped));
    const keep = <T>(held: Record<string, T>) =>
      Object.fromEntries(Object.entries(held).filter(([key]) => !scopedIds.has(key)));
    setConnections(keep);
    setLive(keep);
    setStreaming((held) => new Set([...held].filter((key) => !scopedIds.has(key))));
    setSent((held) => (held?.conversation_id === conversationId ? null : held));
    setFollow((held) => (held && ids.has(held) ? null : held));
    const blocked = blockedConversationRead(
      error,
      revokeConversationEpoch(queryClient, projectId, conversationId),
    );
    queryClient.setQueryData<ConversationRead>(key, blocked);
    queryClient.setQueryData<{ conversations: Conversation[] }>(
      keys.conversations(projectId),
      (held) =>
        held && {
          ...held,
          conversations: held.conversations.filter(
            (conversation) => conversation.id !== conversationId,
          ),
        },
    );
    queryClient.setQueryData(keys.agentTurns(projectId, conversationId), { turns: [] });
    return blocked;
  }
  // A mutation keeps the access snapshot of its request, including its stream callbacks.
  // Success/error delivery after an access change is ignored, not inserted into fresh data.
  async function withinAccess(
    access: Access,
    request: (following: Following) => Promise<Question>,
  ): Promise<{ question: Question; access: Access } | null> {
    if (!hasAccess(access)) return null;
    try {
      const question = await request(observe(access));
      return hasAccess(access, question.conversation_id) ? { question, access } : null;
    } catch (error) {
      if (!hasAccess(access)) return null;
      throw error;
    }
  }
  useEffect(
    () => () => {
      for (const observation of observations.current.get(projectId) ?? [])
        leaveAgent(observation.following);
      observations.current.delete(projectId);
      // What it held of the project left: joined again, its streams tell it anew.
      const kept = <T>(held: Record<string, T>) =>
        Object.fromEntries(
          Object.entries(held).filter(([key]) => !key.startsWith(`${projectId}/`)),
        );
      setConnections(kept);
      setLive(kept);
    },
    [projectId],
  );
  const ask = useMutation({
    mutationFn: (question: string) =>
      withinAccess(captureAccess(current), (following) =>
        useAgent
          ? askAgent({ projectId, question, conversationId: current, modelId: model }, following)
          : answersStream()
            ? askStreamed(
                { projectId, question, conversationId: current, modelId: model },
                following,
              )
            : questionsApi.ask(projectId, question, current ?? undefined, model),
      ),
    onMutate: (question) => {
      setText('');
      const shown = sending(question, current);
      setSent(shown);
      return { shown: shown.id, access: captureAccess(current) };
    },
    onSuccess: (received, _, context) => {
      if (!received || !hasAccess(received.access, received.question.conversation_id)) {
        setSent((held) => (held?.id === context?.shown ? null : held));
        return;
      }
      const asked = received.question;
      if (context) setCards((known) => ({ ...known, [asked.id]: context.shown }));
      setSent(
        queryClient.getQueryData<ConversationRead>(
          keys.conversation(projectId, asked.conversation_id),
        )?.blockedRead
          ? null
          : asked,
      );
      setFollow(asked.id);
      setCurrent(asked.conversation_id);
      refresh(asked.conversation_id);
    },
    onError: (error, question, context) => {
      if (!context || !hasAccess(context.access)) return;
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
      withinAccess(captureAccess(current), (following) =>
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
      ),
    onMutate: () => captureAccess(current),
    onSuccess: (received) => {
      if (!received || !hasAccess(received.access, received.question.conversation_id)) return;
      const asked = received.question;
      retainAccepted(asked);
      refresh(asked.conversation_id);
      void queryClient.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
    },
    onError: (error, _, access) => {
      if (!access || !hasAccess(access)) return;
      if (error instanceof ApiError && error.status === 429)
        void queryClient.invalidateQueries({ queryKey: keys.agentAvailability(projectId) });
    },
  });
  // A question stopped: held stopped on the screen at once (asShown), as the API records it;
  // its run ends at its next path or query. One that ended first comes back as it ended.
  const held = (id: string, change: (q: Question) => Question) => {
    const step = (q: Question) => (q.id === id ? change(q) : q);
    queryClient.setQueriesData<ConversationRead>(
      { queryKey: keys.conversations(projectId) },
      (kept) =>
        kept && 'questions' in kept && !kept.blockedRead
          ? { ...kept, questions: kept.questions.map(step) }
          : kept,
    );
    setSent((kept) => kept && step(kept));
  };
  const stop = useMutation({
    mutationFn: (id: string) =>
      withinAccess(captureAccess(current), async (following) => {
        const turn = turns.data?.turns?.find((t) => t.id === id || t.question_ids.includes(id));
        // Once orchestration has ended, independently running children own their
        // cancellation. Cancelling their completed parent would not stop that work.
        if (!turn || !turnActive(turn)) return questionsApi.cancel(projectId, id);
        const receipt = await agentTurns.cancel(projectId, turn.id);
        following.agent?.(receipt.turn);
        return receipt.question;
      }),
    onMutate: (id) => {
      const access = captureAccess(current);
      if (hasAccess(access))
        held(id, (q) => ({
          ...q,
          status: 'cancelled',
          cancel_requested: true,
          stage: '',
          step: '',
        }));
      return access;
    },
    onSuccess: (received) => {
      if (!received || !hasAccess(received.access, received.question.conversation_id)) return;
      held(received.question.id, () => received.question);
    },
    onError: (_, id, access) => {
      if (!access || !hasAccess(access)) return;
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
  const readUnavailable = Boolean(
    questions.data?.blockedRead ||
    (questions.isError && !transientConversationError(questions.error)),
  );
  const readError = questions.data?.blockedRead?.error ?? questions.error;
  const fetched = current && !readUnavailable ? (questions.data?.questions ?? []) : [];
  const { pending, thread } = threadOf(fetched, readUnavailable ? null : sent, current);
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
      if (!turnActive(turn) || turn.withheld || connections[turn.id]) continue;
      const question = thread.find((q) => q.id === turn.id);
      if (question && !question.withheld)
        void resumeAgent(
          projectId,
          question,
          observe(captureAccess(question.conversation_id)),
        ).catch(() => {});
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
    turns: readUnavailable ? [] : (turns.data?.turns ?? []),
    connections,
    live: readUnavailable ? {} : live,
    readUnavailable,
    readError,
    accessEpoch: conversationEpoch(queryClient, projectId, current),
    resume: (id: string) => {
      const question = thread.find((q) => q.id === id);
      if (question && !question.withheld)
        void resumeAgent(
          projectId,
          question,
          observe(captureAccess(question.conversation_id)),
        ).catch(() => refresh(question.conversation_id));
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
