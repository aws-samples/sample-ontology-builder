import { motion, useReducedMotion } from 'motion/react';
import type { ReactNode } from 'react';
import './stage-rail.css';

/** Where a station is: passed by (a path that did not answer), done, at it now, ahead. */
export type StationState = 'passed' | 'done' | 'now' | 'next';

/**
 * Something on its way through its stages, as a rail. One line of light that reaches the
 * station arrived at and rests there, lit; it never travels on toward one not reached:
 * what is said to be under way is what was reported. A station lights as the light arrives
 * at it. `states` say each station's own (a path passed by) where the order alone does
 * not. What rides at the front (`badge`) and what it is doing (`said`, said once per stage
 * as a status) are the caller's, `said` left out where the caller says it itself;
 * `seconds` are for the eye only.
 */
export function StageRail({
  stations,
  at,
  states,
  badge,
  said,
  seconds,
}: {
  /** Each station's name, in order. */
  stations: string[];
  /** The station it is at. */
  at: number;
  states?: StationState[];
  badge?: { label: string; kind: string };
  said?: ReactNode;
  seconds?: string;
}) {
  const still = useReducedMotion();
  const last = at === stations.length - 1;
  const station = stations.length > 1 ? (at / (stations.length - 1)) * 100 : 100;
  const state = (i: number) => states?.[i] ?? (i < at ? 'done' : i === at ? 'now' : 'next');
  return (
    <div
      className="rail"
      data-last={last || undefined}
      data-badge={badge ? '' : undefined}
      style={{ ['--at' as string]: station / 100, ['--station-count' as string]: stations.length }}
    >
      <div className="rail-track" aria-hidden="true">
        {badge && (
          <span className="rail-path" data-path={badge.kind}>
            {badge.label}
          </span>
        )}
        <span className="rail-line">
          <motion.span
            className="rail-lit"
            initial={false}
            animate={{ '--rail-progress': `${station}%` }}
            transition={still ? { duration: 0 } : { duration: 0.55, ease: [0.16, 1, 0.3, 1] }}
          />
        </span>
        <ol className="rail-stations">
          {stations.map((name, i) => (
            <li key={name} data-state={state(i)}>
              <span className="rail-node" />
              <small>{name}</small>
            </li>
          ))}
        </ol>
      </div>
      {said !== undefined && (
        <p className="rail-said">
          <span role="status">{said}</span>
          {seconds && (
            <span className="rail-seconds" aria-hidden="true">
              {seconds}
            </span>
          )}
        </p>
      )}
    </div>
  );
}
