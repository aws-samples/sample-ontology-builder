import { AnimatePresence, motion, useReducedMotion, type Variants } from 'motion/react';
import { Check, ChevronDown, ListTree, X } from 'lucide-react';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNow } from '../../components/useNow';
import { locale } from '../../i18n';
import type { AgentTurn } from '../../lib/agentChat';
import type { LiveTurn } from '../../lib/agentProgress';
import { turnSeconds, turnTrace, type TraceStep } from './progress-trace';
import './progress-timeline.css';

const rows: Variants = {
  folded: {},
  shown: { transition: { staggerChildren: 0.03, delayChildren: 0.08 } },
};
const row: Variants = {
  folded: { opacity: 0, y: 4 },
  shown: { opacity: 1, y: 0, transition: { duration: 0.26, ease: [0.16, 1, 0.3, 1] } },
};

function Mark({ state }: { state: TraceStep['state'] }) {
  if (state === 'now') return <span className="progress-timeline-dot" aria-hidden="true" />;
  const Icon = state === 'failed' ? X : Check;
  return <Icon size={12} strokeWidth={2.4} aria-hidden="true" />;
}

/**
 * A turn's steps, one row each, top to bottom: when each began since the turn was received
 * (the server's clocks), its mark (a dot while it runs, a check once done, a cross where it
 * stopped), its sentence and, along a thin line, what it read or was said while it ran.
 */
export function ProgressTimeline({
  steps,
  label,
  staggered = false,
}: {
  steps: TraceStep[];
  label: string;
  /** Rows come in one after another as the timeline opens. */
  staggered?: boolean;
}) {
  const { t } = useTranslation('agent');
  const ms = new Intl.NumberFormat(locale());
  return (
    <motion.ol
      className="progress-timeline"
      aria-label={label}
      initial={staggered ? 'folded' : false}
      animate="shown"
      variants={rows}
    >
      {steps.map((step) => (
        <motion.li key={step.key} data-state={step.state} variants={row}>
          <span className="progress-timeline-at">
            {step.atMs !== undefined && t('trace.at', { ms: ms.format(Math.round(step.atMs)) })}
          </span>
          <span className="progress-timeline-mark">
            <Mark state={step.state} />
          </span>
          <div className="progress-timeline-body">
            <span className="progress-timeline-title">{step.title}</span>
            {step.details.length > 0 && (
              <ul className="progress-timeline-details">
                {step.details.map((line, index) => (
                  <li key={index} data-source={line.source}>
                    {line.text}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </motion.li>
      ))}
    </motion.ol>
  );
}

/** The turn behind an answer, as 자세히 보기 shows it: its stored record or live stream. */
export type AnswerProgress = { turn: AgentTurn; live?: LiveTurn };

/**
 * How the turn behind an answer went, as a fold in 자세히 보기: a header (진행 흐름 · steps ·
 * seconds) that opens the timeline, its height gliding open and its rows coming in one
 * after another. Folded unless opened from the answer's progress line (`defaultOpen`).
 */
export function ProgressSection({
  turn,
  live,
  defaultOpen = false,
}: AnswerProgress & { defaultOpen?: boolean }) {
  const { t } = useTranslation('agent');
  const { t: projectText } = useTranslation('project');
  const still = useReducedMotion();
  const [open, setOpen] = useState(defaultOpen);
  const body = useId();
  const title = useId();
  const active = ['queued', 'running'].includes(turn.status) && !turn.cancel_requested;
  const now = useNow(active);
  if (turn.withheld) return null;
  const steps = turnTrace(t, turn, live, active, locale());
  return (
    <section className="answer-progress" data-open={open || undefined} aria-labelledby={title}>
      <button
        type="button"
        className="answer-progress-toggle"
        aria-expanded={open}
        aria-controls={body}
        onClick={() => setOpen(!open)}
      >
        <span className="answer-progress-icon" aria-hidden="true">
          <ListTree size={15} />
        </span>
        <span className="answer-progress-label">
          <strong id={title}>{projectText('details.progress')}</strong>
          <small>
            {t('trace.meta', {
              count: steps.length,
              seconds: turnSeconds(turn, now, locale()),
            })}
          </small>
        </span>
        <ChevronDown size={16} className="answer-progress-chevron" aria-hidden="true" />
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            id={body}
            className="answer-progress-body"
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={still ? { duration: 0 } : { duration: 0.34, ease: [0.16, 1, 0.3, 1] }}
          >
            <ProgressTimeline steps={steps} label={t('title')} staggered />
          </motion.div>
        )}
      </AnimatePresence>
    </section>
  );
}
