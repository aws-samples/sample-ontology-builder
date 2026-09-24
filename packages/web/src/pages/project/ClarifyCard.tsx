import { Check, HelpCircle, PenLine } from 'lucide-react';
import { useState } from 'react';
import { Trans, useTranslation } from 'react-i18next';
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
  const { t } = useTranslation('project');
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
        <Trans
          t={t}
          i18nKey="clarify.unknownTerm"
          values={{ term: clarification.term }}
          components={[<strong key="term" />]}
        />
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
            <strong>{t('clarify.ownWords')}</strong>
            <small>{t('clarify.ownWordsHint')}</small>
          </span>
        </button>
      </div>
      {choice === 'text' && !answered && (
        <textarea
          className="clarify-text"
          rows={2}
          autoFocus
          aria-label={t('clarify.meaningOf', { term: clarification.term })}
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
          {t('clarify.answered')}
        </p>
      ) : (
        <div className="clarify-actions">
          <span>{canReply ? t('clarify.savedForAll') : t('clarify.needsEdit')}</span>
          <button
            type="button"
            className="button button-primary"
            disabled={!ready || busy || !canReply}
            onClick={send}
          >
            {busy ? t('clarify.saving') : t('clarify.addAndAsk')}
          </button>
        </div>
      )}
    </div>
  );
}
