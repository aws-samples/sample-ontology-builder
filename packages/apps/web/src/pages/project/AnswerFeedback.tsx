import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { ThumbsDown } from 'lucide-react';
import { useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { request } from '../../lib/api';
import { useDraft } from '../../lib/draft';
import type { Question } from '../../lib/questions';

/**
 * "도움이 안 됐어요": a reader's explicit word that an answer did not help, with what was
 * missing if they say. A signal of the gap queue only (gap_queue.py): it changes no
 * answer and no knowledge, and can be taken back.
 *
 * What is being written is kept for this tab: an answer put away and opened again, or another
 * looked at in between, gives it back where it was.
 *
 * `row`: where the words are written, a row of the card's own under its buttons. Laid over
 * them it hid the ones beside it, and on a phone it began outside the screen.
 */
export function AnswerFeedback({
  question,
  row,
}: {
  question: Question;
  row?: HTMLElement | null;
}) {
  const { t } = useTranslation('project');
  const reduced = useReducedMotion();
  const [reason, setReason] = useDraft(`knoria-draft:feedback:${question.id}`);
  // Begun before, it is there to go on with, and takes the focus only once it is asked for.
  const [open, setOpen] = useState(reason !== '');
  const [asked, setAsked] = useState(false);
  const [down, setDown] = useState(question.feedback === 'down');
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
  const toggle = useRef<HTMLButtonElement>(null);
  // Plain state, not a query: the card is drawn where no query client is (a reply's).
  const send = {
    isPending: pending,
    mutate: (helpful: boolean) => {
      setPending(true);
      setFailed(false);
      void request<{ helpful: boolean }>(
        `/projects/${encodeURIComponent(question.project_id ?? '')}/questions/${encodeURIComponent(question.id)}/feedback`,
        { method: 'POST', body: JSON.stringify({ helpful, reason: reason.trim() }) },
      )
        .then(({ helpful: said }) => {
          setDown(!said);
          setOpen(false);
          setReason('');
        })
        // Not sent: said so, the reason kept to send again.
        .catch(() => setFailed(true))
        .finally(() => setPending(false));
    },
  };
  if (!question.project_id) return null;
  const form = (
    <AnimatePresence>
      {open && (
        <motion.form
          className="answer-feedback-form"
          initial={reduced ? false : { opacity: 0, y: -4 }}
          animate={{ opacity: 1, y: 0 }}
          exit={reduced ? undefined : { opacity: 0 }}
          transition={{ duration: 0.16 }}
          onSubmit={(e) => {
            e.preventDefault();
            send.mutate(false);
          }}
          onKeyDown={(e) => {
            if (e.key !== 'Escape' || e.nativeEvent.isComposing) return;
            e.stopPropagation();
            setOpen(false);
            toggle.current?.focus();
          }}
        >
          <input
            autoFocus={asked}
            aria-label={t('gaps.feedback.reason')}
            placeholder={t('gaps.feedback.reason')}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
          <button type="submit" disabled={send.isPending}>
            {t('gaps.feedback.send')}
          </button>
        </motion.form>
      )}
    </AnimatePresence>
  );
  return (
    <span className="answer-feedback">
      <button
        ref={toggle}
        type="button"
        className="answer-feedback-toggle"
        aria-pressed={down}
        aria-expanded={open}
        title={t('gaps.feedback.down')}
        aria-label={t('gaps.feedback.down')}
        onClick={() => {
          setAsked(true);
          if (down) send.mutate(true);
          else setOpen((o) => !o);
        }}
      >
        <ThumbsDown size={13} aria-hidden="true" />
      </button>
      {row ? createPortal(form, row) : form}
      {down && !open && !failed && (
        <small className="answer-feedback-said" role="status">
          {t('gaps.feedback.thanks')}
        </small>
      )}
      {failed && (
        <small className="answer-feedback-said" role="alert">
          {t('gaps.feedback.failed')}
        </small>
      )}
    </span>
  );
}
