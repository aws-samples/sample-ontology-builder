import { useTranslation } from 'react-i18next';
import { StageRail } from '../../components/StageRail';
import type { Question } from '../../lib/questions';

const STATIONS = ['interpret', 'query', 'review'] as const;

/** Which station a running question is at, from the step it reported. */
export function stationOf(step: Question['step']): number {
  if (step === 'review') return 2;
  if (step === 'query') return 1;
  return 0;
}

/**
 * A question on its way to an answer, as a rail (StageRail): reading it, querying the
 * data, checking the result, the path taking it (QuerySpec, Ontop, SQL the model writes)
 * riding at the front.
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
  const path = stage || 'queryspec';
  return (
    <StageRail
      stations={STATIONS.map((s) => t(`answer.rail.${s}`))}
      at={stationOf(step)}
      badge={{ label: t(`answer.rail.path.${path}` as never), kind: path }}
      said={said}
      seconds={t('answer.seconds', { value: seconds })}
    />
  );
}
