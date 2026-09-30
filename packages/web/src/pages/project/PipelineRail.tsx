import { motion, useReducedMotion } from 'motion/react';
import { useTranslation } from 'react-i18next';
import './rail.css';
import type { Question } from '../../lib/questions';

const STATIONS = ['interpret', 'query', 'review'] as const;

/** Which station a running question is at, from the step it reported. */
export function stationOf(step: Question['step']): number {
  if (step === 'review') return 2;
  if (step === 'query') return 1;
  return 0;
}

/**
 * A question on its way to an answer, as a rail: reading it, querying the data, checking
 * the result. One line of light: when a step arrives it reaches that station from wherever
 * it was, then goes on toward the next, steadily and slower as it goes, never dashes and
 * never back; a station lights as the light arrives at it. The path taking it (QuerySpec, Ontop, SQL the model writes) rides at the front.
 * What it is doing is said once per step (role=status); the seconds are for the eye only.
 */
export function PipelineRail({
  step,
  stage,
  said,
  seconds,
}: {
  step: Question['step'];
  stage: Question['stage'];
  /** What it is doing, in words. */
  said: string;
  seconds: number;
}) {
  const { t } = useTranslation('project');
  const at = stationOf(step);
  const path = stage || 'queryspec';
  const still = useReducedMotion();
  const last = at === STATIONS.length - 1;
  const station = (at / (STATIONS.length - 1)) * 100;
  // Where the light goes: to the station, then most of the way to the next.
  const onward = station + (100 / (STATIONS.length - 1)) * 0.86;
  const reach = still || last ? `${last ? 100 : onward}%` : [null, `${station}%`, `${onward}%`];
  return (
    <div
      className="rail"
      data-last={at === STATIONS.length - 1 || undefined}
      style={{ ['--at' as string]: at / (STATIONS.length - 1) }}
    >
      <div className="rail-track" aria-hidden="true">
        <span className="rail-path" data-path={path}>
          {t(`answer.rail.path.${path}` as never)}
        </span>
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
          {STATIONS.map((station, i) => (
            <li key={station} data-state={i < at ? 'done' : i === at ? 'now' : 'next'}>
              <span className="rail-node" />
              <small>{t(`answer.rail.${station}`)}</small>
            </li>
          ))}
        </ol>
      </div>
      <p className="rail-said">
        <span role="status">{said}</span>
        <span className="rail-seconds" aria-hidden="true">
          {t('answer.seconds', { value: seconds })}
        </span>
      </p>
    </div>
  );
}
