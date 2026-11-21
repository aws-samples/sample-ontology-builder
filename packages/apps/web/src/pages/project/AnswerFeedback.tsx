import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { ThumbsDown } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { request } from '../../lib/api';
import type { Question } from '../../lib/questions';

/**
 * "도움이 안 됐어요": a reader's explicit word that an answer did not help, with what was
 * missing if they say. A signal of the gap queue only (gap_queue.py): it changes no
 * answer and no knowledge, and can be taken back.
 */
export function AnswerFeedback({ question }: { question: Question }) {
  const { t } = useTranslation('project');
  const reduced = useReducedMotion();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [down, setDown] = useState(question.feedback === 'down');
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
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
  return (
    <span className="answer-feedback">
      <button
        type="button"
        className="answer-feedback-toggle"
        aria-pressed={down}
        aria-expanded={open}
        title={t('gaps.feedback.down')}
        aria-label={t('gaps.feedback.down')}
        onClick={() => (down ? send.mutate(true) : setOpen((o) => !o))}
      >
        <ThumbsDown size={13} aria-hidden="true" />
      </button>
      <AnimatePresence>
        {open && (
          <motion.form
            className="answer-feedback-pop"
            initial={reduced ? false : { opacity: 0, y: 6, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 4 }}
            onSubmit={(e) => {
              e.preventDefault();
              send.mutate(false);
            }}
          >
            <input
              autoFocus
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
