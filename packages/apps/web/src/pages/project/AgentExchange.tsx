import type { ComponentProps } from 'react';
import type { LiveTurn } from '../../lib/agentProgress';
import type { Exchange } from './agent-thread';
import { AnswerSlot } from './AnswerSlot';
import { AgentTurnPanel } from './AgentTurnPanel';

type Shared = Pick<
  ComponentProps<typeof AnswerSlot>,
  'replying' | 'canEdit' | 'suggestions' | 'snapshot' | 'act' | 'connection'
>;

/**
 * Model prose stays in one place while thinking. Results append below the final
 * response, followed by the folded process history.
 */
export function AgentExchange({
  exchange: { question, turn, results },
  pickedId,
  replyFailedFor,
  live,
  ...shared
}: Shared & {
  exchange: Exchange;
  pickedId?: string;
  replyFailedFor?: string;
  live?: LiveTurn;
}) {
  // A waiting turn must still expose its choice cards so the person can answer it.
  const settled =
    turn?.status === 'waiting' ||
    (question.status !== 'running' && turn?.status !== 'running' && turn?.status !== 'queued');
  const completed = results.filter((result) => result.status !== 'running');
  // Settled early: shown at once, in the order they came, the conversation's own reading
  // of each once it holds one. A turn whose access narrowed shows none of them early.
  const early =
    turn && !turn.withheld
      ? (live?.ready ?? []).map(
          (part) => completed.find((result) => result.id === part.part_id) ?? part.question,
        )
      : [];
  const later = completed.filter((result) => !early.some((part) => part.id === result.id));
  const shown = settled ? [...early, ...later] : [];
  return (
    <div className="agent-exchange" data-turn={turn ? question.id : undefined}>
      <AnswerSlot
        {...shared}
        question={question}
        turn={turn}
        showHistory={false}
        picked={question.id === pickedId}
        replyFailed={replyFailedFor === question.id}
        live={turn?.withheld ? undefined : live}
      />
      {shown.length > 0 && (
        <div className="agent-results">
          {shown.map((result) => (
            <AnswerSlot
              {...shared}
              key={result.id}
              question={result}
              embedded
              picked={result.id === pickedId}
              replyFailed={replyFailedFor === result.id}
            />
          ))}
        </div>
      )}
      {settled && turn && !question.withheld && !turn.withheld && (
        <AgentTurnPanel
          turn={turn}
          live={live}
          connection={shared.connection}
          onResume={() => shared.act.resume(question.id)}
        />
      )}
    </div>
  );
}
