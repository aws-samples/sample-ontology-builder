import { useCallback, useState, type ComponentProps } from 'react';
import { useTranslation } from 'react-i18next';
import { locale } from '../../i18n';
import { turnActive } from '../../lib/agentChat';
import type { LiveTurn } from '../../lib/agentProgress';
import type { Question } from '../../lib/questions';
import type { Exchange } from './agent-thread';
import { AnswerSlot } from './AnswerSlot';

type Shared = Pick<
  ComponentProps<typeof AnswerSlot>,
  'replying' | 'canEdit' | 'suggestions' | 'snapshot' | 'act' | 'connection'
>;

/**
 * Hold completed calculations until the response above them has finished being shown;
 * a result the turn's stream settled early is shown when it comes and keeps its place.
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
  const { t } = useTranslation('agent');
  const language = locale();
  const [presented, setPresented] = useState<{
    question: Question;
    language: string;
    ready: boolean;
  } | null>(null);
  const contentReady = useCallback(
    (ready: boolean) => {
      setPresented((previous) =>
        previous?.question === question &&
        previous.language === language &&
        previous.ready === ready
          ? previous
          : { question, language, ready },
      );
    },
    [question, language],
  );
  // A waiting turn must still expose its choice cards so the person can answer it.
  const settled =
    turn?.status === 'waiting' ||
    (question.status !== 'running' && turn?.status !== 'running' && turn?.status !== 'queued');
  const ready =
    settled &&
    presented?.question === question &&
    presented.language === language &&
    presented.ready;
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
  const continuing = Boolean(turn && turnActive(turn) && !turn.cancel_requested);
  const shown = [...early, ...(ready ? later : [])];
  return (
    <div className="agent-exchange" data-turn={turn ? question.id : undefined}>
      <AnswerSlot
        {...shared}
        question={question}
        turn={turn}
        picked={question.id === pickedId}
        replyFailed={replyFailedFor === question.id}
        onContentReady={contentReady}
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
          {continuing && early.length > 0 && <p className="agent-results-more">{t('moreParts')}</p>}
        </div>
      )}
    </div>
  );
}
