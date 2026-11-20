import { AnimatePresence, motion, useReducedMotion, type Variants } from 'motion/react';
import { Check, ChevronRight, TriangleAlert, X } from 'lucide-react';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { ThinkingMark } from '../../components/ThinkingIndicator';
import './current-stage.css';

/**
 * What the in-place view shows: the stage under way (its short name, the lines beneath it
 * and the turn's time so far), or, once the turn ends, its one quiet line.
 */
export type StageItem =
  | {
      kind: 'stage';
      key: string;
      state: 'now' | 'done' | 'failed';
      name: string;
      /** At most three, each kept to one line. */
      lines: { text: string; tone?: 'lead' | 'said' }[];
      elapsed?: string;
    }
  | {
      kind: 'settled';
      key: string;
      tone: 'done' | 'interrupted';
      text: string;
      /** Opens where the turn's steps are read; the line is plain without it. */
      onOpen?: () => void;
      openLabel?: string;
    };

/** How long a finished stage rests, its name turned the done colour beside its check,
 * before the next takes its place (the colour itself turns in about 260 ms). */
const SETTLE_MS = 400;
/** How long one stage's leaving and the next one's arrival take. */
const SWAP_MS = 440;
const EASE_OUT = [0.16, 1, 0.3, 1] as const;

// The leaving stage drifts up and blurs away while the next rises in beneath it, a beat
// later, its name first and its lines after: one movement, not a cut.
const item: Variants = {
  enter: { opacity: 0 },
  shown: {
    opacity: 1,
    transition: { duration: 0.24, delayChildren: 0.1, staggerChildren: 0.06 },
  },
  leave: {
    opacity: 0,
    y: -10,
    filter: 'blur(2px)',
    transition: { duration: 0.34, ease: [0.4, 0, 0.6, 1] },
  },
};
const part: Variants = {
  enter: { opacity: 0, y: 8, filter: 'blur(2px)' },
  shown: { opacity: 1, y: 0, filter: 'blur(0px)', transition: { duration: 0.46, ease: EASE_OUT } },
};
// A line whose words change within one stage: the new words fade in where the old were.
const words: Variants = {
  enter: { opacity: 0 },
  shown: { opacity: 1, transition: { duration: 0.28, ease: EASE_OUT } },
  leave: { opacity: 0, transition: { duration: 0.18 } },
};

const signature = (shown: StageItem) => JSON.stringify(shown);

function Mark({ state }: { state: 'now' | 'done' | 'failed' }) {
  if (state === 'now') return <ThinkingMark className="current-stage-mark" />;
  const Icon = state === 'failed' ? X : Check;
  return (
    <span className="current-stage-mark" data-state={state} aria-hidden="true">
      <Icon size={13} strokeWidth={2.4} />
    </span>
  );
}

/**
 * The one stage under way, in place: the next replaces it, never beside it. A stage that
 * ends rests on its check for a moment, then rises away as the next comes up beneath, its
 * name first and its lines after. Each line keeps to one line; when a stage has more or
 * fewer of them, the box keeps the room of three while the turn works (so what lies
 * beneath does not move with every stage), and when the turn settles to its one line its
 * height glides there once. Stages that come
 * faster than that are not queued: the view moves on to the latest. A reader who asks for
 * less motion sees a plain cross-fade (MotionConfig reducedMotion="user").
 * `announce` is said politely when the stage changes, at once, whatever is on screen.
 */
export function CurrentStage({ shown, announce }: { shown: StageItem; announce: string }) {
  const still = useReducedMotion();
  const [held, setHeld] = useState(shown);
  const same = shown.key === held.key;
  // Within one stage its lines and time update in place.
  if (same && signature(shown) !== signature(held)) setHeld(shown);
  const latest = useRef(shown);
  const swapped = useRef(0);
  useLayoutEffect(() => {
    latest.current = shown;
  });
  useEffect(() => {
    if (same) return;
    // A stage just arrived finishes arriving and rests before it gives way.
    const wait = Math.max(SETTLE_MS, swapped.current + SWAP_MS + SETTLE_MS - Date.now());
    const timer = window.setTimeout(() => {
      swapped.current = Date.now();
      setHeld(latest.current);
    }, wait);
    return () => window.clearTimeout(timer);
  }, [same]);

  const content = useRef<HTMLDivElement>(null);
  const [height, setHeight] = useState<number | 'auto'>('auto');
  useLayoutEffect(() => {
    const el = content.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    // To the fraction of a pixel, so a box whose content did not change does not move;
    // unmeasured (not laid out), the box keeps its own height.
    const measure = () => setHeight(el.getBoundingClientRect().height || 'auto');
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  // Leaving, a stage under way is shown done (or stopped, when the turn was). In place,
  // the current item is drawn as it is now (its latest lines and handlers).
  const settling = same
    ? shown
    : held.kind === 'stage' && held.state === 'now'
      ? {
          ...held,
          state:
            shown.kind === 'settled' && shown.tone === 'interrupted'
              ? ('failed' as const)
              : ('done' as const),
        }
      : held;
  return (
    <motion.div
      className="current-stage"
      initial={false}
      animate={{ height }}
      transition={still ? { duration: 0 } : { duration: 0.5, ease: EASE_OUT }}
    >
      <span className="visually-hidden" role="status" aria-live="polite" aria-atomic="true">
        {announce}
      </span>
      <div ref={content} className="current-stage-content">
        <AnimatePresence initial={false} mode="popLayout">
          <motion.div
            key={settling.key}
            className="current-stage-item"
            data-kind={settling.kind}
            data-state={settling.kind === 'stage' ? settling.state : settling.tone}
            data-current={same || undefined}
            variants={item}
            initial="enter"
            animate="shown"
            exit="leave"
          >
            {settling.kind === 'stage' ? (
              <>
                <motion.div className="current-stage-head" variants={part}>
                  <Mark state={settling.state} />
                  <strong className="current-stage-name">{settling.name}</strong>
                  {settling.elapsed && (
                    <small className="current-stage-elapsed" aria-hidden="true">
                      {settling.elapsed}
                    </small>
                  )}
                </motion.div>
                {settling.lines.map((line, index) => (
                  // A line keeps its place (its slot and tone); its words change in it.
                  <motion.p
                    key={`${index}:${line.tone ?? ''}`}
                    className="current-stage-line"
                    data-tone={line.tone}
                    title={line.text}
                    variants={part}
                  >
                    <AnimatePresence initial={false} mode="popLayout">
                      <motion.span
                        key={line.text}
                        variants={words}
                        initial="enter"
                        animate="shown"
                        exit="leave"
                      >
                        {line.text}
                      </motion.span>
                    </AnimatePresence>
                  </motion.p>
                ))}
              </>
            ) : (
              <Settled item={settling} />
            )}
          </motion.div>
        </AnimatePresence>
      </div>
    </motion.div>
  );
}

function Settled({ item }: { item: Extract<StageItem, { kind: 'settled' }> }) {
  const mark =
    item.tone === 'interrupted' ? (
      <TriangleAlert size={14} aria-hidden="true" />
    ) : (
      <Check size={14} aria-hidden="true" />
    );
  if (!item.onOpen)
    return (
      <motion.p className="current-stage-settled" variants={part}>
        {mark}
        <span>{item.text}</span>
      </motion.p>
    );
  return (
    <motion.button
      type="button"
      className="current-stage-settled"
      variants={part}
      title={item.openLabel}
      onClick={item.onOpen}
    >
      {mark}
      <span>{item.text}</span>
      <span className="visually-hidden">{item.openLabel}</span>
      <ChevronRight size={13} className="current-stage-open" aria-hidden="true" />
    </motion.button>
  );
}
