import { motion, useReducedMotion } from 'motion/react';
import type { ReactNode } from 'react';
import './stage-rail.css';

/**
 * Something on its way through its stages, as a rail. One line of light: when a stage
 * arrives it reaches that station from wherever it was, then goes on toward the next,
 * steadily and slower as it goes, never dashes and never back; a station lights as the
 * light arrives at it. What rides at the front (`badge`) and what it is doing (`said`,
 * said once per stage as a status) are the caller's; `seconds` are for the eye only.
 */
export function StageRail({
  stations,
  at,
  badge,
  said,
  seconds,
}: {
  /** Each station's name, in order. */
  stations: string[];
  /** The station it is at. */
  at: number;
  badge?: { label: string; kind: string };
  said: ReactNode;
  seconds?: string;
}) {
  const still = useReducedMotion();
  const last = at === stations.length - 1;
  const station = (at / (stations.length - 1)) * 100;
  // Where the light goes: to the station, then most of the way to the next.
  const onward = station + (100 / (stations.length - 1)) * 0.86;
  const reach = still || last ? `${last ? 100 : onward}%` : [null, `${station}%`, `${onward}%`];
  return (
    <div
      className="rail"
      data-last={last || undefined}
      data-badge={badge ? '' : undefined}
      style={{ ['--at' as string]: at / (stations.length - 1) }}
    >
      <div className="rail-track" aria-hidden="true">
        {badge && (
          <span className="rail-path" data-path={badge.kind}>
            {badge.label}
          </span>
        )}
        <span className="rail-line">
          {/* One light, never two: from wherever it is it reaches the station arrived at,
              then goes on toward the next, ever slower, never quite there. */}
          <motion.span
            className="rail-lit"
            initial={false}
            animate={{ width: reach }}
            transition={
              still
                ? { duration: 0 }
                : last
                  ? { duration: 0.55, ease: [0.16, 1, 0.3, 1] }
                  : {
                      duration: 16,
                      times: [0, 0.035, 1],
                      ease: [
                        [0.16, 1, 0.3, 1],
                        [0.12, 0.7, 0.2, 1],
                      ],
                    }
            }
          />
        </span>
        <ol className="rail-stations">
          {stations.map((name, i) => (
            <li key={name} data-state={i < at ? 'done' : i === at ? 'now' : 'next'}>
              <span className="rail-node" />
              <small>{name}</small>
            </li>
          ))}
        </ol>
      </div>
      <p className="rail-said">
        <span role="status">{said}</span>
        {seconds && (
          <span className="rail-seconds" aria-hidden="true">
            {seconds}
          </span>
        )}
      </p>
    </div>
  );
}
