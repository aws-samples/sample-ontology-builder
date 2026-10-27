import { Check } from 'lucide-react';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import {
  durationSeconds,
  stepMs,
  type LiveTurn,
  type ProgressEvent,
  type ProgressStep,
} from '../../lib/agentProgress';

// Which words name a step's target, in the order the server tries them
// (application/questions/agent_steps.py TEMPLATES); none: the step has no target.
const FILLED: Record<string, readonly string[]> = {
  understanding: [],
  checking_definition: ['metric', 'table'],
  choosing_service: [],
  reading_documents: ['document'],
  reading_data: ['total'],
  waiting_for_data: [],
  reviewing_results: [],
  composing: [],
  checking_answer: [],
  coverage_repair: [],
};

/** Done chips the row keeps before folding the earlier ones: with the current one, four. */
export const KEPT_DONE = 3;

/** A step's short name in the reader's language, and the word it is about (if any). */
function named(t: TFunction<'agent'>, step: ProgressStep): { name: string; target?: string } {
  const slots = FILLED[step.step];
  if (!slots) return { name: step.text };
  const slot = slots.find((s) => s in step.words);
  const name = t(`steps.${step.step}.${slot ?? 'plain'}` as 'steps.understanding.plain');
  if (!slot) return { name };
  const target =
    slot === 'total'
      ? `${step.words.done ?? 0}/${step.words.total}`
      : `'${String(step.words[slot])}'`;
  return { name, target };
}

function useNow(running: boolean) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running]);
  return now;
}

/**
 * The steps a running turn has taken, as one row of chips: each finished step a short
 * checked name (its time in the tooltip), the current one at the right end, shimmering,
 * with what it is about and its seconds ticking. Earlier chips fold into "···" when there
 * are many or the row runs out of width; the row never wraps or scrolls.
 */
export function AgentLiveProgress({
  progress,
  receivedAt,
}: {
  progress: ProgressEvent;
  receivedAt: LiveTurn['receivedAt'];
}) {
  const { t } = useTranslation('agent');
  const now = useNow(!progress.finished);
  const history = progress.history.length ? progress.history : [progress];
  const current = history.at(-1)!;
  const done = history.slice(0, -1);
  // How many done chips fit: lowered while the row overflows, reset when it widens.
  const [fit, setFit] = useState(KEPT_DONE);
  const [open, setOpen] = useState(false);
  const row = useRef<HTMLOListElement>(null);
  const aim = useRef<HTMLSpanElement>(null);
  const shown = done.slice(Math.max(0, done.length - fit));
  const folded = done.slice(0, done.length - shown.length);
  const { name, target } = named(t, current);
  useLayoutEffect(() => {
    // Earlier chips fold before the current step's target is cut short.
    const el = row.current;
    const cut = aim.current && aim.current.scrollWidth > aim.current.clientWidth;
    if (el && fit > 0 && (cut || el.scrollWidth > el.clientWidth)) setFit(fit - 1);
  }, [fit, history.length, name, target]);
  useEffect(() => {
    const el = row.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    let width = el.clientWidth;
    const observer = new ResizeObserver(() => {
      if (el.clientWidth > width) setFit(KEPT_DONE);
      width = el.clientWidth;
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const seconds = (step: ProgressStep) =>
    t('seconds', { count: durationSeconds(stepMs(step, receivedAt, now)) });
  const working = !current.finished_at;
  return (
    <div className="agent-live-progress">
      {/* Read out when the step changes; the ticking seconds are not. */}
      <span className="visually-hidden" role="status" aria-live="polite">
        {target ? `${name} ${target}` : name}
      </span>
      <ol ref={row} className="agent-chips" aria-label={t('title')}>
        {folded.length > 0 && (
          <li className="agent-step">
            <button
              type="button"
              className="agent-chip agent-chip-fold"
              aria-expanded={open}
              aria-label={t('moreSteps', { count: folded.length })}
              title={folded.map((s) => `${named(t, s).name} · ${seconds(s)}`).join('\n')}
              onClick={() => setOpen(!open)}
              onKeyDown={(e) => e.key === 'Escape' && setOpen(false)}
            >
              ···
            </button>
          </li>
        )}
        {shown.map((s) => (
          <li key={s.sequence} className="agent-step">
            <span className="agent-chip" data-state="done" title={seconds(s)}>
              <Check size={12} aria-hidden="true" />
              <span className="agent-chip-name">{named(t, s).name}</span>
            </span>
          </li>
        ))}
        <li key={current.sequence} className="agent-step" data-current aria-current="step">
          <span className="agent-chip" data-state={working ? 'now' : 'done'}>
            {working ? (
              <span className="agent-chip-dot" aria-hidden="true" />
            ) : (
              <Check size={12} aria-hidden="true" />
            )}
            <span className="agent-chip-name">
              {working ? t('stepNow', { label: name }) : name}
            </span>
            {target && (
              <span ref={aim} className="agent-chip-target">
                {target}
              </span>
            )}
            <small className="agent-chip-seconds">{seconds(current)}</small>
          </span>
        </li>
      </ol>
      {open && folded.length > 0 && (
        <ol className="agent-chip-folded">
          {folded.map((s) => (
            <li key={s.sequence}>
              <Check size={12} aria-hidden="true" />
              <span>{named(t, s).name}</span>
              <small>{seconds(s)}</small>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
