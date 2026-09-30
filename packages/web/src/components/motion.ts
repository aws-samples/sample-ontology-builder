import type { Transition } from 'motion/react';

/**
 * How things move in Knoria. Space is sprung: what enters, grows or slides settles like
 * a physical thing, fast and without a wobble a reader waits for. Only what fades or
 * tints uses a curve (tokens.css --ease-out). Every one of these is dropped to an instant
 * change for a reader who asks for less motion (MotionConfig reducedMotion="user").
 */
export const spring = {
  /** A control answering a press: a card lifting, a chip checked. */
  snappy: { type: 'spring', stiffness: 520, damping: 40, mass: 0.7 },
  /** Something opening out of what was pressed: a card becoming a popover. */
  morph: { type: 'spring', stiffness: 520, damping: 44, mass: 0.8 },
  /** A panel arriving from the side, the page behind it giving way. */
  panel: { type: 'spring', stiffness: 460, damping: 42, mass: 0.9 },
  /** Many things arriving one after another: rows, nodes, bars. */
  gentle: { type: 'spring', stiffness: 300, damping: 34, mass: 0.9 },
} satisfies Record<string, Transition>;

/** A fade, in the curve and durations of tokens.css. */
export const fade = (seconds = 0.26): Transition => ({
  duration: seconds,
  ease: [0.16, 1, 0.3, 1],
});

/** Whether the reader asked for less motion, now. */
export function prefersReducedMotion(): boolean {
  return (
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  );
}

/** How a script scrolls: smoothly, unless the reader asked for less motion. */
export const scrollMotion = (): ScrollBehavior => (prefersReducedMotion() ? 'auto' : 'smooth');
