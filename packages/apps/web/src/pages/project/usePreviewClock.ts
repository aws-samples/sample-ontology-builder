import { useSyncExternalStore } from 'react';

const SECOND = 1000;
const ticking = (tick: () => void) => {
  const timer = window.setInterval(tick, SECOND);
  return () => window.clearInterval(timer);
};
const still = () => () => {};
const clock = () => Math.ceil(performance.now() / SECOND) * SECOND;

/**
 * The time a checked calculation is held to, told on every second while there may be one
 * (`active`). It is read as each render is made: what comes in after a long idle is never held
 * to the clock of before it, and no render is without one, which took what was shown off the
 * page and drew it anew, closed again where its reader had opened it. In whole seconds, so
 * that it is one value for a render, and never behind.
 */
export function usePreviewClock(active: boolean): number {
  return useSyncExternalStore(active ? ticking : still, clock);
}
