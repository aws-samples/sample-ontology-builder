import { ArrowDownRight, Check, X } from 'lucide-react';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import './progress-chips.css';

/**
 * One step of work as the screen says it: its short name, what it is about (the current
 * step only), and how long it took or has taken. `passed`: a path given up for another;
 * `failed`: a step that did not finish.
 */
export type ChipStep = {
  key: string | number;
  name: string;
  /** Its name while it works, when "… 중" does not read (a path's name): default that. */
  working?: string;
  target?: string;
  note?: string;
  state: 'done' | 'now' | 'passed' | 'failed';
  seconds?: string;
};

/** Done chips the row keeps before folding the earlier ones: with the current one, four. */
export const KEPT_DONE = 3;

function Mark({ state }: { state: ChipStep['state'] }) {
  if (state === 'now') return <span className="progress-chip-dot" aria-hidden="true" />;
  const Icon = state === 'passed' ? ArrowDownRight : state === 'failed' ? X : Check;
  return <Icon size={12} aria-hidden="true" />;
}

/**
 * Steps as a list, one per row: what the "···" chip opens, and what a finished turn's
 * "확인한 과정" holds. One look for both, on the app's glass.
 */
export function StepList({
  steps,
  label,
  className = '',
}: {
  steps: ChipStep[];
  label: string;
  className?: string;
}) {
  return (
    <ol
      className={`glass progress-step-list ${className}`.trim()}
      data-strength="strong"
      aria-label={label}
    >
      {steps.map((step) => (
        <li key={step.key} data-state={step.state}>
          <Mark state={step.state} />
          <span>{step.name}</span>
          {step.note && <small>{step.note}</small>}
          {step.seconds && <small className="progress-step-seconds">{step.seconds}</small>}
        </li>
      ))}
    </ol>
  );
}

/**
 * The steps work under way has taken, as one row of chips: each finished step a short
 * checked name (its time in the tooltip), the current one at the right end, shimmering,
 * with what it is about and its seconds ticking. Earlier chips fold into "···" when there
 * are many or the row runs out of width; the row never wraps or scrolls. The one live
 * display of a running turn or question: there is no other.
 */
export function ProgressChips({
  steps,
  label,
  said,
}: {
  steps: ChipStep[];
  label: string;
  /** What a screen reader is told when the step changes (the ticking seconds are not). */
  said?: string;
}) {
  const { t } = useTranslation('agent');
  const current = steps.at(-1)!;
  const done = steps.slice(0, -1);
  // How many done chips fit: lowered while the row overflows, reset when it widens.
  const [fit, setFit] = useState(KEPT_DONE);
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const row = useRef<HTMLOListElement>(null);
  const aim = useRef<HTMLSpanElement>(null);
  const fold = useRef<HTMLButtonElement>(null);
  const shown = done.slice(Math.max(0, done.length - fit));
  const folded = done.slice(0, done.length - shown.length);
  const working = current.state === 'now';
  useLayoutEffect(() => {
    // Earlier chips fold before the current step's target is cut short.
    const el = row.current;
    const cut = aim.current && aim.current.scrollWidth > aim.current.clientWidth;
    if (el && fit > 0 && (cut || el.scrollWidth > el.clientWidth)) setFit(fit - 1);
  }, [fit, steps.length, current.name, current.target]);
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
  // The list closes on Escape or a press outside it, as the app's other popovers do.
  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent | KeyboardEvent) => {
      if (
        event instanceof KeyboardEvent
          ? event.key === 'Escape'
          : !box.current?.contains(event.target as Node)
      ) {
        setOpen(false);
        if (event instanceof KeyboardEvent) fold.current?.focus();
      }
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', close);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', close);
    };
  }, [open]);
  return (
    <div ref={box} className="progress-chips-box">
      <span className="visually-hidden" role="status" aria-live="polite">
        {said ?? (current.target ? `${current.name} ${current.target}` : current.name)}
      </span>
      <ol ref={row} className="progress-chips" aria-label={label}>
        {folded.length > 0 && (
          <li className="progress-chip-step">
            <button
              ref={fold}
              type="button"
              className="progress-chip progress-chip-fold"
              aria-expanded={open}
              aria-label={t('moreSteps', { count: folded.length })}
              onClick={() => setOpen(!open)}
            >
              ···
            </button>
          </li>
        )}
        {shown.map((s) => (
          <li key={s.key} className="progress-chip-step">
            <span className="progress-chip" data-state={s.state} title={s.seconds}>
              <Mark state={s.state} />
              <span className="progress-chip-name">{s.name}</span>
            </span>
          </li>
        ))}
        <li key={current.key} className="progress-chip-step" data-current aria-current="step">
          <span className="progress-chip" data-state={current.state}>
            <Mark state={current.state} />
            <span className="progress-chip-name">
              {working ? (current.working ?? t('stepNow', { label: current.name })) : current.name}
            </span>
            {current.target && (
              <span ref={aim} className="progress-chip-target">
                {current.target}
              </span>
            )}
            {current.seconds && <small className="progress-chip-seconds">{current.seconds}</small>}
          </span>
        </li>
      </ol>
      {open && folded.length > 0 && (
        <StepList
          steps={folded}
          label={t('moreSteps', { count: folded.length })}
          className="progress-step-popover"
        />
      )}
    </div>
  );
}
