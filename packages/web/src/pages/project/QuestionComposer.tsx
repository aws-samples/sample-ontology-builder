import { ArrowUp, Square } from 'lucide-react';
import { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import type { Question, QuestionModel } from '../../lib/questions';
import { ModelPicker } from './ModelPicker';

/**
 * The box a question is written in, under the thread: the project and its knowledge it is
 * asked of, the model it is answered with, and sending it (or stopping the one running).
 * What is written, and what sending does, are the conversation's.
 */
export function QuestionComposer({
  arriving,
  ready,
  answering,
  followUp,
  text,
  onText,
  onSend,
  error,
  name,
  knowledge,
  models,
  model,
  onChooseModel,
  stoppable,
  stopping,
  onStop,
}: {
  /** The page is still being read: the box is in its place, not to be used yet. */
  arriving: boolean;
  /** The project has knowledge to ask of. */
  ready: boolean;
  /** A question is being answered: the next waits for it. */
  answering: boolean;
  /** In a conversation open: what is written follows up on it. */
  followUp: boolean;
  text: string;
  onText: (text: string) => void;
  onSend: (text: string) => void;
  /** Why the last ask or reply failed. */
  error: Error | null;
  name: string;
  /** The knowledge in force: its version and how many terms it has learned. */
  knowledge: { version: number; terms: number } | undefined;
  models: QuestionModel[];
  model: string | undefined;
  onChooseModel: (id: string) => void;
  /** The question running now that may be stopped. */
  stoppable: Question | undefined;
  stopping: boolean;
  onStop: (id: string) => void;
}) {
  const { t } = useTranslation('project');
  // The box grows with what is written, up to a few lines, then scrolls.
  const grow = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const box = grow.current;
    if (!box) return;
    box.style.height = 'auto';
    box.style.height = `${Math.min(box.scrollHeight, 168)}px`;
  }, [text]);
  return (
    <form
      inert={arriving}
      className="question-composer"
      onSubmit={(event) => {
        event.preventDefault();
        onSend(text);
      }}
    >
      <label className="visually-hidden" htmlFor="question">
        {t('page.question')}
      </label>
      <textarea
        id="question"
        rows={1}
        ref={grow}
        // Not to be written in before the page has come in: what is sent then is lost.
        disabled={!ready || arriving}
        value={text}
        onChange={(event) => onText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
            event.preventDefault();
            onSend(text);
          }
        }}
        placeholder={
          !ready
            ? t('page.notReady')
            : answering
              ? t('page.answering')
              : followUp
                ? t('page.followUp')
                : t('page.placeholder')
        }
      />
      {error && (
        <p className="form-error composer-error" role="alert">
          {error.message}
        </p>
      )}
      <div className="composer-footer">
        <span className="composer-context">
          <img src="/brand-mark.svg" alt="" aria-hidden="true" />
          <span className="composer-project">{name}</span>
          {knowledge && (
            <span className="composer-chip">
              {t('page.knowledgeVersion', { version: knowledge.version })}
            </span>
          )}
          {(knowledge?.terms ?? 0) > 0 && (
            <span className="composer-chip">
              {t('page.learnedTerms', { count: knowledge?.terms ?? 0 })}
            </span>
          )}
        </span>
        <ModelPicker models={models} chosen={model} onChoose={onChooseModel} disabled={!ready} />
        <span className="composer-hint">{t('page.sendHint')}</span>
        {stoppable ? (
          <button
            type="button"
            className="send-button stop-button"
            aria-label={t('page.stop')}
            title={t('page.stop')}
            disabled={stopping}
            onClick={() => onStop(stoppable.id)}
          >
            <Square size={14} fill="currentColor" aria-hidden="true" />
          </button>
        ) : (
          <button
            type="submit"
            className="send-button"
            aria-label={t('page.send')}
            data-busy={answering || undefined}
            disabled={!ready || !text.trim() || answering}
          >
            {answering ? (
              <span className="send-spinner" aria-hidden="true" />
            ) : (
              <ArrowUp size={18} aria-hidden="true" />
            )}
          </button>
        )}
      </div>
    </form>
  );
}
