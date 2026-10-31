import { Check, HelpCircle, PenLine } from 'lucide-react';
import { useRef, useState } from 'react';
import { Trans, useTranslation } from 'react-i18next';
import type { ClarifyReply, Question } from '../../lib/questions';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { RevealWords } from './RevealWords';
import { readScopeSelection, ScopeSelectionCard } from './ScopeSelectionCard';

export function ClarifyCard({
  snapshot,
  ...props
}: Parameters<typeof SingleClarifyCard>[0] & { snapshot?: KnowledgeSnapshot }) {
  const selection = readScopeSelection(props.question.answer?.scope_selection);
  return selection ? (
    <ScopeSelectionCard
      key={`${props.question.id}:${selection.id}`}
      {...props}
      selection={selection}
      snapshot={snapshot}
    />
  ) : (
    <SingleClarifyCard {...props} />
  );
}

/**
 * The system asks back instead of refusing: the options come from the knowledge. The
 * answer serves this question; a word the knowledge did not know may also be kept as a
 * term of it, for review, when the user says so.
 */
function SingleClarifyCard({
  question,
  canReply,
  busy,
  failed = false,
  arrived = false,
  onReply,
}: {
  question: Question;
  canReply: boolean;
  busy: boolean;
  /** The reply to this question failed: its choice is given back. */
  failed?: boolean;
  /** Asked back just now: its words come in as they arrive. */
  arrived?: boolean;
  onReply: (reply: ClarifyReply) => void;
}) {
  const { t } = useTranslation('project');
  const clarification = question.answer?.clarification;
  const [choice, setChoice] = useState<number | 'text' | null>(
    clarification && clarification.options.length === 0 ? 'text' : null,
  );
  const [text, setText] = useState('');
  const [remember, setRemember] = useState(false);
  const options = useRef<(HTMLButtonElement | null)[]>([]);
  // One's own words take the focus when chosen on purpose (a click, Enter), not when the
  // arrows pass over them on the way round the options.
  const [write, setWrite] = useState(false);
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
  type Choice = number | 'text';
  const choices: Choice[] = [...clarification.options.map((_, index) => index), 'text'];
  const readyWith = (c: Choice | null) => (c === 'text' ? text.trim().length > 0 : c !== null);
  // What is sent is the choice named, when a key names one, else the one checked.
  const send = (c: Choice | null = choice) => {
    if (!readyWith(c) || busy) return;
    const kept = keepable && remember;
    setSent(true);
    onReply(
      c === 'text'
        ? { text: text.trim(), remember: kept }
        : { option: c as number, remember: kept },
    );
  };
  // A radio group is one stop for Tab; the arrows move and check within it.
  const stop = choice ?? 0;
  const move = (from: Choice, by: number) => {
    const at = (choices.indexOf(from) + by + choices.length) % choices.length;
    setChoice(choices[at]);
    options.current[at]?.focus();
  };

  return (
    <div
      className="clarify"
      onKeyDown={(event) => {
        if (answered || event.target instanceof HTMLTextAreaElement) return;
        const index = Number(event.key) - 1;
        if (index >= 0 && index < clarification.options.length) setChoice(index);
        const focused = (event.target as HTMLElement).closest<HTMLElement>('[data-choice]');
        const named: Choice | null = focused
          ? focused.dataset.choice === 'text'
            ? 'text'
            : Number(focused.dataset.choice)
          : null;
        if (
          named !== null &&
          ['ArrowDown', 'ArrowRight', 'ArrowUp', 'ArrowLeft'].includes(event.key)
        ) {
          event.preventDefault();
          move(named, event.key === 'ArrowDown' || event.key === 'ArrowRight' ? 1 : -1);
          return;
        }
        if (event.key !== 'Enter') return;
        // Enter on an option means that option, whatever was checked before it.
        if (named !== null) {
          event.preventDefault();
          setChoice(named);
          if (named === 'text') setWrite(true);
          send(named);
        } else if (!(event.target instanceof HTMLButtonElement)) {
          send();
        }
      }}
    >
      <p className="clarify-question">
        <HelpCircle size={16} aria-hidden="true" />
        <span>
          <RevealWords text={clarification.question} live={arrived} />
        </span>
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
            ref={(el) => {
              options.current[index] = el;
            }}
            type="button"
            role="radio"
            data-choice={index}
            aria-checked={choice === index}
            tabIndex={stop === index ? 0 : -1}
            disabled={answered || !canReply}
            className="clarify-option"
            onClick={() => setChoice(index)}
          >
            <span className="clarify-key">{index + 1}</span>
            <span className="clarify-body">
              <strong>{option.label}</strong>
              {option.description && <small>{option.description}</small>}
              {/* The values an option means are the data's own; its tables and columns
                  are ids, said by their labels in the option's words (the server's
                  shown_clarification), never here. */}
              {option.refers.some((ref) => ref.values?.length) && (
                <span className="clarify-refers">
                  {option.refers
                    .filter((ref) => ref.values?.length)
                    .map((ref, i) => (
                      <code key={i}>{ref.values?.join(', ')}</code>
                    ))}
                </span>
              )}
            </span>
            {choice === index && <Check size={15} aria-hidden="true" />}
          </button>
        ))}
        <button
          ref={(el) => {
            options.current[clarification.options.length] = el;
          }}
          type="button"
          role="radio"
          data-choice="text"
          aria-checked={choice === 'text'}
          tabIndex={stop === 'text' ? 0 : -1}
          disabled={answered || !canReply}
          className="clarify-option"
          onClick={() => {
            setChoice('text');
            setWrite(true);
          }}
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
          autoFocus={write}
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
            disabled={!readyWith(choice) || busy || !canReply}
            onClick={() => send()}
          >
            {busy ? t('clarify.saving') : t('clarify.answerAndAsk')}
          </button>
        </div>
      )}
    </div>
  );
}
