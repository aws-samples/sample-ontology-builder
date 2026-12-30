import type { AnswerExplorerTab } from './AnswerExplorer';
import type { ResultsView } from './useThreadScreen';
import { memo, type ReactNode } from 'react';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { ClarificationBatchItem, ClarifyReply, Question } from '../../lib/questions';
import type { AnswerTrace } from '../source/knowledge-search';
import { AnswerCard } from './AnswerCard';
import { documentAnswerPassages } from './document-references';
import type { AgentConnection, AgentTurn } from '../../lib/agentChat';
import type { LiveTurn } from '../../lib/agentProgress';
import { AgentTurnPanel } from './AgentTurnPanel';
import type { Note } from '../../lib/notes';
import type { HostRefusal } from '../../lib/refusals';

/** What a card does, through one stable object (Conversation keeps it stable). */
export type SlotActions = {
  trace: (question: Question) => void;
  untrace: () => void;
  /** Opens the answer explorer on a question, on the given tab (its overview by default). */
  openDesk: (id: string, tab?: AnswerExplorerTab, row?: number) => void;
  /** Opens it on the results of the answer to `owner`: one at a time, or what of each is to be
   * checked (from the one given). */
  openResults?: (owner: string, how?: { view?: ResultsView; id?: string }) => void;
  reply: (id: string, answer: ClarifyReply) => void;
  replyBatch?: (items: ClarificationBatchItem[]) => void;
  remember: (id: string, index: number) => void;
  verify: (id: string) => void;
  openKnowledge: (trace?: AnswerTrace) => void;
  ask: (question: string) => void;
  discuss: (question: Question, seed?: string) => void;
  /** Reconnect to the agent turn the card shows (its runner goes on without the screen). */
  resume: (id: string) => void;
};

const NONE: string[] = [];

/**
 * The project's starter questions under a reply in words alone: a greeting's, or an agent
 * turn's that read nothing. An agent turn that read the knowledge answered something in
 * particular; starters about other metrics under it read as though it had not.
 */
function offered(suggestions: string[], turn: AgentTurn | undefined, question: Question): string[] {
  return (turn && turn.calls.length > 0) || question.parts?.length ? NONE : suggestions;
}

/** One answer in the thread, drawn again only when what it shows changes. */
export const AnswerSlot = memo(function AnswerSlot({
  question,
  picked,
  replying,
  canReply = true,
  replyFailed,
  canEdit,
  suggestions,
  snapshot,
  act,
  turn,
  connection,
  live,
  embedded = false,
  onContentReady,
  responseMode = 'all',
  prefaceThrough,
  showHistory = true,
  showProgress = true,
  choiceHost,
  showAppliedAnswer = true,
  hideAnswer = false,
  hostNote,
  hostRefusal,
  proseBelow,
  askedAbout,
  beforeResponse,
}: {
  question: Question;
  picked: boolean;
  replying: boolean;
  canReply?: boolean;
  replyFailed: boolean;
  canEdit: boolean;
  suggestions: string[];
  snapshot: KnowledgeSnapshot | undefined;
  act: SlotActions;
  turn?: AgentTurn;
  connection?: AgentConnection;
  live?: LiveTurn;
  embedded?: boolean;
  onContentReady?: (ready: boolean) => void;
  responseMode?: 'all' | 'preface' | 'answer';
  prefaceThrough?: number;
  showHistory?: boolean;
  /** A completed parent with actionable child choices has no work left to indicate. */
  showProgress?: boolean;
  choiceHost?: HTMLElement | null;
  showAppliedAnswer?: boolean;
  hideAnswer?: boolean;
  /** A child result's host notice exactly repeated by the completed parent. */
  hostNote?: Note;
  hostRefusal?: HostRefusal;
  /** The agent's final prose shown under this result card. */
  proseBelow?: string;
  /** What the calculation that asks back is about, where the request made several. */
  askedAbout?: string;
  /** Progress between the person's question and the assistant's response. */
  beforeResponse?: ReactNode;
}) {
  const answered = question.status === 'answered' && Boolean(question.answer);
  return (
    <div
      className={`answer-slot${responseMode === 'answer' ? ' agent-answer-tail' : ''}`}
      data-picked={picked || undefined}
      data-question-id={question.id}
      // Pointed at or focused, an answer lights what it was counted from in the
      // knowledge beside it.
      onPointerEnter={() => act.trace(question)}
      onPointerLeave={act.untrace}
      onFocus={() => act.trace(question)}
      onBlur={act.untrace}
    >
      <AnswerCard
        question={question}
        hostNote={hostNote}
        hostRefusal={hostRefusal}
        proseBelow={proseBelow}
        askedAbout={askedAbout}
        beforeResponse={beforeResponse}
        onContentReady={onContentReady}
        embedded={embedded}
        finishing={turn?.status === 'completed' && !turn.withheld && !turn.cancel_requested}
        draft={turn?.withheld || turn?.cancel_requested ? '' : turn?.draft}
        agent={turn ? { turn, live, mode: responseMode, prefaceThrough } : undefined}
        progress={
          showProgress &&
          turn &&
          question.status === 'running' &&
          !turn.cancel_requested &&
          !question.cancel_requested &&
          !['waiting', 'failed', 'cancelled'].includes(turn.status) && (
            <AgentTurnPanel
              turn={turn}
              onResume={() => act.resume(question.id)}
              connection={connection}
              live={live}
              forceActive={turn.status === 'completed'}
            />
          )
        }
        canReply={canReply}
        choiceHost={choiceHost}
        showAppliedAnswer={showAppliedAnswer}
        showProgress={showProgress}
        hideAnswer={hideAnswer}
        replying={replying}
        replyFailed={replyFailed}
        onReply={(answer) => act.reply(question.id, answer)}
        onRemember={(index) => act.remember(question.id, index)}
        onVerify={canEdit ? () => act.verify(question.id) : undefined}
        onOpenKnowledge={act.openKnowledge}
        onOpenDesk={
          answered ||
          (responseMode !== 'preface' && documentAnswerPassages(question, turn).length > 0)
            ? (row) =>
                row == null ? act.openDesk(question.id) : act.openDesk(question.id, 'explore', row)
            : undefined
        }
        suggestions={embedded ? NONE : offered(suggestions, turn, question)}
        onAsk={act.ask}
        markdown={Boolean(turn || question.parts?.length)}
        snapshot={snapshot}
        onDiscuss={(seed) => act.discuss(question, seed)}
      />
      {showHistory && turn && (question.status !== 'running' || turn.status === 'waiting') && (
        <AgentTurnPanel
          turn={turn}
          live={live}
          connection={connection}
          onResume={() => act.resume(question.id)}
        />
      )}
    </div>
  );
});
