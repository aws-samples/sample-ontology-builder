import { Check, HelpCircle, PenLine } from 'lucide-react';
import { useState } from 'react';
import { Trans, useTranslation } from 'react-i18next';
import type { ClarifyReply, Question } from '../../lib/questions';

/**
 * The system asks back instead of refusing: the options come from the knowledge. The
 * answer serves this question; a word the knowledge did not know may also be kept as a
 * term of it, for review, when the user says so.
 */
export function ClarifyCard({
  question,
  canReply,
  busy,
  failed = false,
  onReply,
}: {
  question: Question;
  canReply: boolean;
  busy: boolean;
  /** The reply to this question failed: its choice is given back. */
  failed?: boolean;
  onReply: (reply: ClarifyReply) => void;
}) {
  const { t } = useTranslation('project');
  const clarification = question.answer?.clarification;
  const [choice, setChoice] = useState<number | 'text' | null>(
    clarification && clarification.options.length === 0 ? 'text' : null,
  );
  const [text, setText] = useState('');
  const [remember, setRemember] = useState(false);
  // Sent: the card says so at once, not once the thread is fetched again; a failure
  // gives the choice back.
  const [sent, setSent] = useState(false);
  const [failedBefore, setFailedBefore] = useState(failed);
  if (failed !== failedBefore) {
    setFailedBefore(failed);
    if (failed) setSent(false);
  }
  if (!clarification) return null;
  // A value the question left open is this question's; only an unknown word is kept.
  const keepable = clarification.kind !== 'choice';
  const answered = question.status === 'clarified' || sent;
  const ready = choice === 'text' ? text.trim().length > 0 : choice !== null;
  const send = () => {
    if (!ready || busy) return;
    const kept = keepable && remember;
    setSent(true);
    onReply(
      choice === 'text'
        ? { text: text.trim(), remember: kept }
        : { option: choice as number, remember: kept },
    );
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
        {keepable ? (
          <Trans
            t={t}
            i18nKey="clarify.unknownTerm"
            values={{ term: clarification.term }}
            components={[<strong key="term" />]}
          />
        ) : (
          <Trans
            t={t}
            i18nKey="clarify.openChoice"
            values={{ term: clarification.term }}
            components={[<strong key="term" />]}
          />
        )}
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
            <small>{keepable ? t('clarify.ownWordsHint') : t('clarify.ownChoiceHint')}</small>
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
          {question.status !== 'clarified' && (
            <span className="clarify-working">
              <span className="activity-dot" aria-hidden="true" />
              {t('clarify.working')}
            </span>
          )}
        </p>
      ) : (
        <div className="clarify-actions">
          {keepable ? (
            <label className="clarify-remember">
              <input
                type="checkbox"
                checked={remember}
                disabled={!canReply}
                onChange={(event) => setRemember(event.target.checked)}
              />
              <span>
                <strong>{t('clarify.remember', { term: clarification.term })}</strong>
                <small>{t('clarify.rememberHint')}</small>
              </span>
            </label>
          ) : (
            <span>{t('clarify.forThisQuestion')}</span>
          )}
          <button
            type="button"
            className="button button-primary"
            disabled={!ready || busy || !canReply}
            onClick={send}
          >
            {busy ? t('clarify.saving') : t('clarify.answerAndAsk')}
          </button>
        </div>
      )}
    </div>
  );
}
