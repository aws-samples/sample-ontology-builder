import { useCallback, useState, type ComponentProps } from 'react';
import { useTranslation } from 'react-i18next';
import { locale } from '../../i18n';
import type { Question } from '../../lib/questions';
import type { Exchange } from './agent-thread';
import { AnswerSlot } from './AnswerSlot';

type Shared = Pick<
  ComponentProps<typeof AnswerSlot>,
  'replying' | 'canEdit' | 'suggestions' | 'snapshot' | 'act' | 'connection'
>;

/** Hold completed calculations until the response above them has finished being shown. */
export function AgentExchange({
  exchange: { question, turn, results },
  pickedId,
  replyFailedFor,
  ...shared
}: Shared & { exchange: Exchange; pickedId?: string; replyFailedFor?: string }) {
  useTranslation('project');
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
  return (
    <div className="agent-exchange" data-turn={turn ? question.id : undefined}>
      <AnswerSlot
        {...shared}
        question={question}
        turn={turn}
        picked={question.id === pickedId}
        replyFailed={replyFailedFor === question.id}
        onContentReady={contentReady}
      />
      {ready && completed.length > 0 && (
        <div className="agent-results">
          {completed.map((result) => (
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
    </div>
  );
}
