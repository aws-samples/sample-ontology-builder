import { AnimatePresence, motion, useReducedMotion, type Variants } from 'motion/react';
import { Check, ChevronRight, TriangleAlert, X } from 'lucide-react';
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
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
      /** At most two, each kept to one line. */
      lines: { text: string; tone?: 'lead' | 'said' }[];
      elapsed?: string;
      /** When the server timed this step, the turn clock is shown separately. */
      total?: string;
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
const SETTLE_MS = 350;
/** How long one stage's leaving and the next one's arrival take. */
const SWAP_MS = 500;
const EASE_OUT = [0.16, 1, 0.3, 1] as const;

// The box's content: the stage under way, or the turn's one line once it ends.
const item: Variants = {
  enter: { opacity: 0, y: 6 },
  shown: { opacity: 1, y: 0, transition: { duration: 0.42, ease: EASE_OUT } },
  leave: { opacity: 0, y: -6, transition: { duration: 0.28, ease: [0.4, 0, 0.6, 1] } },
};
// A stage's name gives way to the next as on a ticker: the old rolls up and out, the
// new rolls up into its place, in one motion.
const roll: Variants = {
  enter: { y: '105%', opacity: 0, filter: 'blur(2px)' },
  shown: {
    y: '0%',
    opacity: 1,
    filter: 'blur(0px)',
    transition: { duration: 0.5, ease: EASE_OUT },
  },
  leave: {
    y: '-105%',
    opacity: 0,
    filter: 'blur(2px)',
    transition: { duration: 0.5, ease: EASE_OUT },
  },
};
// A line whose words change: the new words rise in where the old faded.
const words: Variants = {
  enter: { opacity: 0, y: 5 },
  shown: { opacity: 1, y: 0, transition: { duration: 0.42, ease: EASE_OUT, delay: 0.06 } },
  leave: { opacity: 0, y: -4, transition: { duration: 0.22 } },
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
 * fewer of them, the box keeps the room of two while the turn works (so what lies
 * beneath does not move with every stage), and when the turn settles to its one line its
 * height glides there once. Stages that come
 * faster than that are not queued: the view moves on to the latest. A reader who asks for
 * less motion sees a plain cross-fade (MotionConfig reducedMotion="user").
 * `announce` is said politely when the stage changes, at once, whatever is on screen.
 * `beside` comes with the turn's one line, before it: what can be done with the answer.
 */
export function CurrentStage({
  shown,
  announce,
  beside,
}: {
  shown: StageItem;
  announce: string;
  beside?: ReactNode;
}) {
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

  // While a stage rests before the next (`same` false), it is the one shown, its name
  // turning the done colour; then the next name rolls up into its place. The box and its
  // mark stay: only the words move. A turn that ends replaces the box's content.
  const view = same ? shown : held;
  const leaving = !same && held.kind === 'stage';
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
            key={view.kind}
            className="current-stage-item"
            data-kind={view.kind}
            data-state={view.kind === 'stage' ? view.state : view.tone}
            data-current={same || undefined}
            variants={item}
            initial="enter"
            animate="shown"
            exit="leave"
          >
            {view.kind === 'stage' ? (
              <>
                <div className="current-stage-head">
                  <Mark state={view.state === 'failed' ? 'failed' : 'now'} />
                  {/* One cell: the name that ends and the next stand in the same place from
                      the first frame (never beside each other), and the dots go with the
                      name under way. */}
                  <span className="current-stage-name-slot">
                    <AnimatePresence initial={false}>
                      <motion.strong
                        key={view.key}
                        className="current-stage-name"
                        data-leaving={leaving || undefined}
                        variants={roll}
                        initial="enter"
                        animate="shown"
                        exit="leave"
                      >
                        <span className="current-stage-name-text">{view.name}</span>
                        {view.state === 'now' && !leaving && (
                          <span className="current-stage-dots" aria-hidden="true">
                            <i />
                            <i />
                            <i />
                          </span>
                        )}
                      </motion.strong>
                    </AnimatePresence>
                  </span>
                  {view.elapsed && (
                    <small className="current-stage-elapsed" aria-hidden="true">
                      <span>{view.elapsed}</span>
                      {view.total && (
                        <>
                          <span className="current-stage-divider"> · </span>
                          <span>{view.total}</span>
                        </>
                      )}
                    </small>
                  )}
                </div>
                {view.lines.map((line, index) => (
                  // A line keeps its place (its slot and tone); its words change in it.
                  <p
                    key={`${index}:${line.tone ?? ''}`}
                    className="current-stage-line"
                    data-tone={line.tone}
                    title={line.text}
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
                  </p>
                ))}
              </>
            ) : (
              <div className="current-stage-row">
                {beside}
                <Settled item={view} />
              </div>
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
      <motion.p className="current-stage-settled">
        {mark}
        <span>{item.text}</span>
      </motion.p>
    );
  return (
    <motion.button
      type="button"
      className="current-stage-settled"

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
