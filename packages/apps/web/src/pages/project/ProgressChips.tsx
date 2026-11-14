import { ArrowDownRight, Check, ChevronDown, Ellipsis, X } from 'lucide-react';
import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ThinkingMark } from '../../components/ThinkingIndicator';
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

function Mark({ state }: { state: ChipStep['state'] }) {
  if (state === 'now') return <ThinkingMark className="progress-chip-mark" />;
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
  id,
  tabIndex,
}: {
  steps: ChipStep[];
  label: string;
  className?: string;
  id?: string;
  tabIndex?: number;
}) {
  return (
    <ol
      className={`glass progress-step-list ${className}`.trim()}
      data-strength="strong"
      id={id}
      tabIndex={tabIndex}
      aria-label={label}
    >
      {steps.map((step) => (
        <li key={step.key} data-state={step.state}>
          <Mark state={step.state} />
          <span className="progress-step-name">{step.name}</span>
          {step.note && <small>{step.note}</small>}
          {step.seconds && <small className="progress-step-seconds">{step.seconds}</small>}
        </li>
      ))}
    </ol>
  );
}

/** Actual steps in order. Preserve the first and latest; fold only the middle to fit. */
export function ProgressChips({
  steps,
  label,
  said,
}: {
  steps: ChipStep[];
  label: string;
  said?: string;
}) {
  const { t } = useTranslation('agent');
  const popupId = useId();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const row = useRef<HTMLOListElement>(null);
  const measurements = useRef<HTMLDivElement>(null);
  const fold = useRef<HTMLButtonElement>(null);
  const [fit, setFit] = useState(0);
  const signature = JSON.stringify(steps.map(({ key, name, state }) => [key, name, state]));
  const current = steps.at(-1);
  const middle = steps.slice(1, -1);
  const shown = Math.min(fit, middle.length);
  const folded = middle.slice(0, middle.length - shown);
  const visible =
    steps.length > 1 ? [steps[0], ...middle.slice(middle.length - shown), current!] : steps;

  useLayoutEffect(() => {
    const el = row.current;
    const measure = measurements.current;
    if (!el || !measure) return;
    const update = () => {
      const widths = [...measure.querySelectorAll<HTMLElement>('[data-step-measure]')].map(
        (node) => node.getBoundingClientRect().width,
      );
      if (widths.length < 3) {
        setFit(0);
        return;
      }
      const gap = parseFloat(getComputedStyle(el).getPropertyValue('--progress-link-width')) || 24;
      const available = el.clientWidth;
      if (widths.reduce((sum, width) => sum + width, 0) + gap * (widths.length - 1) <= available) {
        setFit(widths.length - 2);
        return;
      }
      const ellipsis = measure
        .querySelector<HTMLElement>('[data-fold-measure]')!
        .getBoundingClientRect().width;
      let used = widths[0] + widths.at(-1)! + ellipsis + gap * 2;
      let count = 0;
      for (let index = widths.length - 2; index > 0; index--) {
        if (used + widths[index] + gap > available) break;
        used += widths[index] + gap;
        count++;
      }
      setFit(count);
    };
    update();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(update);
    observer.observe(el);
    for (const node of measure.children) observer.observe(node);
    return () => observer.disconnect();
  }, [signature]);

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

  if (!current) return null;
  const chip = (step: ChipStep) => (
    <>
      <Mark state={step.state} />
      <span className="progress-chip-name">{step.name}</span>
    </>
  );
  const foldedMark = (count: number) => (
    <span className="progress-fold-mark" aria-hidden="true">
      <Ellipsis size={14} />
      <span className="progress-fold-count">{count}</span>
      <ChevronDown size={10} className="progress-fold-chevron" />
    </span>
  );
  return (
    <div ref={box} className="progress-chips-box">
      <span className="visually-hidden" aria-live="polite" aria-atomic="true">
        {said ?? current.name}
      </span>
      <div className="progress-chip-measure-clip" aria-hidden="true" inert>
        <div className="progress-chip-measure" ref={measurements}>
          {steps.map((step) => (
            <span
              key={step.key}
              className="progress-chip"
              data-state={step.state}
              data-step-measure
            >
              {chip(step)}
            </span>
          ))}
          <span data-fold-measure>{foldedMark(middle.length)}</span>
        </div>
      </div>
      <ol ref={row} className="progress-chips" aria-label={label}>
        {visible.flatMap((step, index) => {
          const latest = index === visible.length - 1;
          const item = (
            <li
              key={step.key}
              className="progress-chip-step"
              data-state={step.state}
              data-step-key={step.key}
              data-current={latest ? '' : undefined}
              aria-current={latest && step.state === 'now' ? 'step' : undefined}
            >
              <span
                className="progress-chip"
                data-state={step.state}
                title={[step.name, step.target, step.seconds].filter(Boolean).join(' · ')}
              >
                {chip(step)}
              </span>
            </li>
          );
          return index === 0 && folded.length
            ? [
                item,
                <li key="folded" className="progress-chip-step">
                  <button
                    ref={fold}
                    type="button"
                    className="progress-chip progress-chip-fold"
                    aria-expanded={open}
                    aria-controls={popupId}
                    aria-label={t('foldedSteps', { count: folded.length })}
                    onClick={() => setOpen(!open)}
                  >
                    {foldedMark(folded.length)}
                  </button>
                </li>,
              ]
            : [item];
        })}
      </ol>
      {open && folded.length > 0 && (
        <StepList
          id={popupId}
          tabIndex={0}
          steps={folded}
          label={t('foldedSteps', { count: folded.length })}
          className="progress-step-popover"
        />
      )}
    </div>
  );
}
