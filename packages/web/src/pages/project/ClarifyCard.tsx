import { Check, HelpCircle, PenLine } from 'lucide-react';
import { useState } from 'react';
import type { Question } from '../../lib/questions';

/**
 * The system asks back instead of refusing: the options come from the knowledge, and
 * whatever the user picks or writes becomes a term of it.
 */
export function ClarifyCard({
  question,
  canReply,
  busy,
  onReply,
}: {
  question: Question;
  canReply: boolean;
  busy: boolean;
  onReply: (reply: { option?: number; text?: string }) => void;
}) {
  const clarification = question.answer?.clarification;
  const [choice, setChoice] = useState<number | 'text' | null>(
    clarification && clarification.options.length === 0 ? 'text' : null,
  );
  const [text, setText] = useState('');
  if (!clarification) return null;
  const answered = question.status === 'clarified';
  const ready = choice === 'text' ? text.trim().length > 0 : choice !== null;
  const send = () => {
    if (!ready || busy) return;
    onReply(choice === 'text' ? { text: text.trim() } : { option: choice as number });
  };

  return (
    <div
      className="clarify"
      onKeyDown={(event) => {
        if (answered || event.target instanceof HTMLTextAreaElement) return;
        const index = Number(event.key) - 1;
        if (index >= 0 && index < clarification.options.length) setChoice(index);
        if (event.key === 'Enter') send();
      }}
    >
      <p className="clarify-question">
        <HelpCircle size={16} aria-hidden="true" />
        {clarification.question}
      </p>
      <p className="clarify-term">
        모르는 말 <strong>{clarification.term}</strong>
      </p>
      <div className="clarify-options" role="radiogroup" aria-label={clarification.question}>
        {clarification.options.map((option, index) => (
          <button
            key={option.label}
            type="button"
            role="radio"
            aria-checked={choice === index}
            disabled={answered || !canReply}
            className="clarify-option"
            onClick={() => setChoice(index)}
          >
            <span className="clarify-key">{index + 1}</span>
            <span className="clarify-body">
              <strong>{option.label}</strong>
              {option.description && <small>{option.description}</small>}
              {option.refers.length > 0 && (
                <span className="clarify-refers">
                  {option.refers.map((ref, i) => (
                    <code key={i}>
                      {[ref.table?.split('.')[1], ref.column, ref.values?.join(', ')]
                        .filter(Boolean)
                        .join(' · ')}
                    </code>
                  ))}
                </span>
              )}
            </span>
            {choice === index && <Check size={15} aria-hidden="true" />}
          </button>
        ))}
        <button
          type="button"
          role="radio"
          aria-checked={choice === 'text'}
          disabled={answered || !canReply}
          className="clarify-option"
          onClick={() => setChoice('text')}
        >
          <span className="clarify-key">
            <PenLine size={13} aria-hidden="true" />
          </span>
          <span className="clarify-body">
            <strong>직접 입력</strong>
            <small>뜻을 문장으로 알려주세요. 예: term_01는 game_01_ko 나이트메어(game_02)야</small>
          </span>
        </button>
      </div>
      {choice === 'text' && !answered && (
        <textarea
          className="clarify-text"
          rows={2}
          autoFocus
          aria-label={`${clarification.term}의 뜻`}
          value={text}
          disabled={!canReply}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              send();
            }
          }}
        />
      )}
      {answered ? (
        <p className="clarify-done">
          <Check size={14} aria-hidden="true" />
          답했습니다. 아래에서 이 답을 지식에 더해 다시 답합니다.
        </p>
      ) : (
        <div className="clarify-actions">
          <span>
            {canReply
              ? '고른 답은 이 프로젝트의 지식(용어)으로 저장되어, 다음 질문부터 모두가 씁니다.'
              : '지식을 더하려면 편집 권한이 필요합니다.'}
          </span>
          <button
            type="button"
            className="button button-primary"
            disabled={!ready || busy || !canReply}
            onClick={send}
          >
            {busy ? '저장 중' : '지식에 더하고 다시 묻기'}
          </button>
        </div>
      )}
    </div>
  );
}
