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
 * the result. The stations passed are lit, and from the one it is at the light reaches on
 * toward the next, steadily and slower as it goes, as a line, never dashes: it arrives
 * when the step does. The path taking it (QuerySpec, Ontop, SQL the model writes) rides at the front.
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
          <span className="rail-done" />
        </span>
        {/* Keyed by the station, so the reach begins again from each one. */}
        <span className="rail-reach" key={at} />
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
