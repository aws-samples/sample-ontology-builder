import { ArrowDownRight, Check, X } from 'lucide-react';
import { motion, useReducedMotion } from 'motion/react';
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

/** Keep three recent completed steps beside the current step; fold older history. */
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
 * A compact horizontal timeline. Earlier steps fold into an ellipsis when they exceed
 * the available width. The active step stays visible; ticking seconds never restart motion.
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
  const still = useReducedMotion();
  const current = steps.at(-1)!;
  const done = steps.slice(0, -1);
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const row = useRef<HTMLOListElement>(null);
  const fold = useRef<HTMLButtonElement>(null);
  const [width, setWidth] = useState(0);
  const signature = JSON.stringify([
    width,
    steps.map(({ key, state, name, working, target }) => [key, state, name, working, target]),
  ]);
  const [fitted, setFitted] = useState({ signature, count: KEPT_DONE });
  // New content or a resized row gets a fresh chance to fit. Clock ticks do not.
  const fit = fitted.signature === signature ? fitted.count : KEPT_DONE;
  const shown = done.slice(Math.max(0, done.length - fit));
  const folded = done.slice(0, done.length - shown.length);
  const visible = [...shown, current];
  const layoutKey = visible
    .map((step) => `${step.key}:${step.state}:${step.name}:${step.target ?? ''}`)
    .join('|');
  useEffect(() => {
    const el = row.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => setWidth(el.clientWidth));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  useLayoutEffect(() => {
    const el = row.current;
    if (!el || fit === 0) return;
    // Fold earlier steps before clipping the active name or its target.
    const clipped = [
      ...el.querySelectorAll<HTMLElement>(
        '[data-current] .progress-chip-name, [data-current] .progress-chip-target',
      ),
    ].some((part) => part.scrollWidth > part.clientWidth + 1);
    if (clipped || el.scrollWidth > el.clientWidth + 1) setFitted({ signature, count: fit - 1 });
  }, [signature, fit, current.seconds]);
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
              <span className="progress-fold-mark" aria-hidden="true">
                …
              </span>
            </button>
          </li>
        )}
        {visible.map((step, index) => {
          const active = index === visible.length - 1;
          return (
            <motion.li
              key={step.key}
              layout={still ? false : 'position'}
              layoutDependency={layoutKey}
              initial={false}
              transition={{ duration: 0.36, ease: [0.22, 1, 0.36, 1] }}
              className="progress-chip-step"
              data-current={active ? '' : undefined}
              aria-current={active ? 'step' : undefined}
            >
              <span
                className="progress-chip"
                data-state={step.state}
                title={
                  active ? (step.target ? `${step.name} ${step.target}` : step.name) : step.seconds
                }
              >
                <Mark state={step.state} />
                <span className="progress-chip-name">
                  {active && step.state === 'now'
                    ? (step.working ?? t('stepNow', { label: step.name }))
                    : step.name}
                </span>
                {active && step.target && (
                  <span className="progress-chip-target">{step.target}</span>
                )}
                {active && step.seconds && (
                  <small className="progress-chip-seconds">{step.seconds}</small>
                )}
              </span>
            </motion.li>
          );
        })}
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
