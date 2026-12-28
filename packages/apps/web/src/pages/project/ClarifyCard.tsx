import { Check, HelpCircle, PenLine } from 'lucide-react';
import { useRef, useState } from 'react';
import { Trans, useTranslation } from 'react-i18next';
import type { ClarifyReply, Question } from '../../lib/questions';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { askedLead } from '../../lib/asked-points';
import { withinQuestionLimit } from '../../lib/question-limit';
import { TextLimit } from '../../components/TextLimit';
import { AskedWords } from './AskedWords';
import { readScopeSelection, ScopeSelectionCard } from './ScopeSelectionCard';
import { useChoiceSubmission } from './useChoiceSubmission';
import { useChoiceDrafts } from './ChoiceDrafts';
import { clarificationOffer } from './clarification-batch';

export function ClarifyCard({
  snapshot,
  ...props
}: Parameters<typeof SingleClarifyCard>[0] & { snapshot?: KnowledgeSnapshot }) {
  const selection = readScopeSelection(props.question.answer?.scope_selection);
  const signature = clarificationOffer(props.question)?.signature ?? props.question.id;
  return selection ? (
    <ScopeSelectionCard
      key={`${props.question.conversation_id}:${props.question.id}:${signature}`}
      {...props}
      selection={selection}
      snapshot={snapshot}
    />
  ) : (
    <SingleClarifyCard
      key={`${props.question.conversation_id}:${props.question.id}:${signature}`}
      {...props}
    />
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
  const retained = useChoiceDrafts();
  const offer = clarificationOffer(question);
  const seed = offer && retained.read(offer);
  const [choice, setChoiceState] = useState<number | 'text' | null>(
    seed ? seed.choice : clarification && clarification.options.length === 0 ? 'text' : null,
  );
  const [text, setTextState] = useState(seed?.text ?? '');
  const [remember, setRememberState] = useState(seed?.remember ?? false);
  const options = useRef<(HTMLButtonElement | null)[]>([]);
  // One's own words take the focus when chosen on purpose (a click, Enter), not when the
  // arrows pass over them on the way round the options.
  const [write, setWrite] = useState(false);
  const { sent, retry, submitted, begin } = useChoiceSubmission(question.status, busy, failed);
  if (!clarification) return null;
  // A value the question left open is this question's; only an unknown word is kept.
  const relationship = clarification.options.some((option) => option.join_path);
  // A number for each value Knoria proposed is this conversation's assumption, never kept.
  const proposal = clarification.kind !== 'choice' && clarification.reads_as === 'mapping';
  const keepable = !relationship && !proposal && clarification.kind !== 'choice';
  const answered = question.status === 'clarified' || sent;
  const readonly = !canReply || answered;
  type Choice = number | 'text';
  const choices: Choice[] = [...clarification.options.map((_, index) => index), 'text' as const];
  // Own words past the limit are kept as written and wait to be shortened.
  const readyWith = (c: Choice | null) =>
    c === 'text' ? text.trim().length > 0 && withinQuestionLimit(text) : c !== null;
  const retain = (nextChoice: Choice | null, nextText: string, nextRemember: boolean) => {
    if (offer)
      retained.write(offer, {
        ...retained.read(offer),
        choice: nextChoice,
        text: nextText,
        remember: nextRemember,
      });
  };
  const choose = (next: Choice) => {
    setChoiceState(next);
    retain(next, text, remember);
  };
  const updateText = (next: string) => {
    setTextState(next);
    retain(choice, next, remember);
  };
  const updateRemember = (next: boolean) => {
    setRememberState(next);
    retain(choice, text, next);
  };
  // What is sent is the choice named, when a key names one, else the one checked.
  const send = (c: Choice | null = choice) => {
    if (!readyWith(c) || busy || readonly || !begin()) return;
    const kept = keepable && remember;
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
    choose(choices[at]);
    options.current[at]?.focus();
  };

  if (question.status === 'clarified') {
    return (
      <div className="clarification-receipt">
        <p className="clarification-receipt-status">
          <Check size={14} aria-hidden="true" />
          <span>{t('clarify.submitted')}</span>
        </p>
        <AskedWords text={clarification.question} />
      </div>
    );
  }
  return (
    <div
      className="clarify"
      onKeyDown={(event) => {
        if (readonly || submitted.current || event.target instanceof HTMLTextAreaElement) return;
        const index = Number(event.key) - 1;
        if (index >= 0 && index < clarification.options.length) choose(index);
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
          choose(named);
          if (named === 'text') setWrite(true);
          send(named);
        } else if (!(event.target instanceof HTMLButtonElement)) {
          send();
        }
      }}
    >
      <div className="clarify-question">
        <HelpCircle size={16} aria-hidden="true" />
        <AskedWords text={clarification.question} live={arrived} />
      </div>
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
      <div
        className="clarify-options"
        role="radiogroup"
        aria-label={askedLead(clarification.question)}
      >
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
            disabled={readonly}
            className="clarify-option"
            onClick={() => choose(index)}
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
          disabled={readonly}
          className="clarify-option"
          onClick={() => {
            choose('text');
            setWrite(true);
          }}
        >
          <span className="clarify-key">
            <PenLine size={13} aria-hidden="true" />
          </span>
          <span className="clarify-body">
            <strong>{t('clarify.ownWords')}</strong>
            <small>
              {keepable
                ? t('clarify.ownWordsHint')
                : relationship
                  ? t('clarify.ownRouteHint')
                  : t('clarify.ownChoiceHint')}
            </small>
          </span>
        </button>
      </div>
      {choice === 'text' && !answered && (
        <>
          <textarea
            className="clarify-text"
            rows={2}
            autoFocus={write}
            aria-label={t('clarify.meaningOf', { term: clarification.term })}
            value={text}
            disabled={readonly}
            onChange={(event) => updateText(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault();
                send();
              }
            }}
          />
          <TextLimit text={text} />
        </>
      )}
      {answered ? (
        <p className="clarify-done">
          <Check size={14} aria-hidden="true" />
          {t('clarify.answered')}
          <span className="clarify-working">
            <span className="activity-dot" aria-hidden="true" />
            {t('clarify.working')}
          </span>
        </p>
      ) : (
        <div className="clarify-actions">
          {keepable ? (
            <label className="clarify-remember">
              <input
                type="checkbox"
                checked={remember}
                disabled={readonly}
                onChange={(event) => updateRemember(event.target.checked)}
              />
              <span>
                <strong>{t('clarify.remember', { term: clarification.term })}</strong>
                <small>{t('clarify.rememberHint')}</small>
              </span>
            </label>
          ) : (
            <span>{t(proposal ? 'clarify.assumptionHint' : 'clarify.forThisQuestion')}</span>
          )}
          <button
            type="button"
            className="button button-primary"
            disabled={!readyWith(choice) || busy || readonly}
            onClick={() => send()}
          >
            {busy ? t('clarify.saving') : t('clarify.answerAndAsk')}
          </button>
        </div>
      )}
      {(failed || retry) && !answered && (
        <p className="scope-selection-feedback" role="alert">
          {t('clarificationGroup.retry')}
        </p>
      )}
    </div>
  );
}
