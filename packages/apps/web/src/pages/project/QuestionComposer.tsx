import { ArrowUp, Square } from 'lucide-react';
import { useEffect, useRef, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { Question, QuestionModel } from '../../lib/questions';
import { jobError } from '../../lib/jobs';
import { withinQuestionLimit } from '../../lib/question-limit';
import { TextLimit } from '../../components/TextLimit';
import { ModelPicker } from './ModelPicker';

/**
 * The box a question is written in, under the thread: the model it is answered with, and
 * sending it (or stopping the one running). What is written, and what sending does, are the
 * conversation's.
 */
export function QuestionComposer({
  arriving,
  canDraft = false,
  loading = false,
  ready,
  answering,
  followUp,
  busyNotice,
  status,
  text,
  onText,
  onSend,
  error,
  models,
  model,
  onChooseModel,
  stoppable,
  stopping,
  onStop,
}: {
  /** The page is still being read: the box is in its place, not to be used yet. */
  arriving: boolean;
  /** A local draft can be written while project knowledge is loading. */
  canDraft?: boolean;
  loading?: boolean;
  /** The project has knowledge to ask of. */
  ready: boolean;
  /** A question is being answered: the next waits for it. */
  answering: boolean;
  /** In a conversation open: what is written follows up on it. */
  followUp: boolean;
  /** Another conversation currently owns the user's agent slot. */
  busyNotice?: string;
  /** Current request status and navigation, kept inside the input surface. */
  status?: ReactNode;
  text: string;
  onText: (text: string) => void;
  onSend: (text: string) => void;
  /** Why the last ask or reply failed. */
  error: Error | null;
  models: QuestionModel[];
  model: string | undefined;
  onChooseModel: (id: string) => void;
  /** The question running now that may be stopped. */
  stoppable: Question | undefined;
  stopping: boolean;
  onStop: (id: string) => void;
}) {
  const { t } = useTranslation('project');
  // Past the limit what is written stays as it is, and waits to be shortened.
  const fits = withinQuestionLimit(text);
  // The box grows with what is written, up to a few lines, then scrolls.
  const grow = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const box = grow.current;
    if (!box) return;
    box.style.height = 'auto';
    box.style.height = `${Math.min(box.scrollHeight, 144)}px`;
  }, [text]);
  return (
    <form
      inert={arriving}
      className="question-composer"
      onSubmit={(event) => {
        event.preventDefault();
        if (ready && fits) onSend(text);
      }}
    >
      {status}
      <label className="visually-hidden" htmlFor="question">
        {t('page.question')}
      </label>
      <div className="composer-input">
        <textarea
          id="question"
          rows={1}
          ref={grow}
          disabled={arriving || (!ready && !canDraft)}
          value={text}
          onChange={(event) => onText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              if (ready && fits) onSend(text);
            }
          }}
          placeholder={
            !ready && !canDraft
              ? t(loading ? 'page.loadingProject' : 'page.notReady')
              : answering
                ? t('page.answering')
                : followUp
                  ? t('page.followUp')
                  : t('page.placeholder')
          }
        />
      </div>
      <TextLimit text={text} className="composer-limit" />
      {busyNotice && (
        <p className="composer-notice" role="status">
          {busyNotice}
        </p>
      )}
      {error && (
        <p className="form-error composer-error" role="alert">
          {jobError(error.message)}
        </p>
      )}
      <div className="composer-footer">
        {/* The model first, at the left end; the hint and sending at the right. */}
        <ModelPicker models={models} chosen={model} onChoose={onChooseModel} disabled={!ready} />
        <span className="composer-send">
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
              disabled={!ready || !text.trim() || !fits || answering}
            >
              {answering ? (
                <span className="send-spinner" aria-hidden="true" />
              ) : (
                <ArrowUp size={18} aria-hidden="true" />
              )}
            </button>
          )}
        </span>
      </div>
    </form>
  );
}
