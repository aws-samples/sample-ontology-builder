import { useTranslation } from 'react-i18next';
import { StageRail, type StationState } from '../../components/StageRail';
import type { Engine, Question } from '../../lib/questions';

/**
 * Whether the path answering is known yet: the QuerySpec past its first reading (a data
 * question, read into a spec), or a later path. Before, the question may be a greeting:
 * only that it is being read is said.
 */
export function pathKnown(stage: Question['stage'], step: Question['step']): boolean {
  if (stage === 'ontop' || stage === 'direct') return true;
  return stage === 'queryspec' && (step === 'retry' || step === 'query' || step === 'review');
}

/** The stations a running question has reached, as the server reported them. */
export function reached(
  stage: Engine,
  step: Question['step'],
  tried: Engine[] = [],
): { key: string; state: StationState }[] {
  const reviewing = step === 'review';
  if (stage === 'queryspec') {
    const steps: { key: string; state: StationState }[] = [{ key: 'interpret', state: 'done' }];
    if (step === 'retry') steps.push({ key: 'retry', state: 'now' });
    if (step === 'query' || reviewing)
      steps.push({ key: 'query', state: reviewing ? 'done' : 'now' });
    if (reviewing) steps.push({ key: 'review', state: 'now' });
    return steps;
  }
  // A later path reads and runs in one step: the rail is the paths, those passed by first.
  return [
    ...tried
      .filter((p) => p !== stage)
      .map((p) => ({ key: `path.${p}`, state: 'passed' as const })),
    { key: `path.${stage}`, state: reviewing ? 'done' : 'now' },
    ...(reviewing ? [{ key: 'review', state: 'now' as const }] : []),
  ];
}

/**
 * A question on its way to an answer, once its path is known (pathKnown), as a rail
 * (StageRail) of what it has reached: on the QuerySpec its steps (reading it, querying the
 * data, checking the result), the path riding at the front; on a later path the paths it
 * passed by, then the one now trying.
 */
export function PipelineRail({
  step,
  stage,
  tried,
  said,
  seconds,
}: {
  step: Question['step'];
  stage: Engine;
  tried?: Engine[];
  /** What it is doing, in words. */
  said: string;
  seconds: number;
}) {
  const { t } = useTranslation('project');
  const stations = reached(stage, step, tried);
  return (
    <StageRail
      stations={stations.map((s) => t(`answer.rail.${s.key}` as never))}
      states={stations.map((s) => s.state)}
      at={stations.length - 1}
      badge={
        stage === 'queryspec'
          ? { label: t('answer.rail.path.queryspec'), kind: 'queryspec' }
          : undefined
      }
      said={said}
      seconds={t('answer.seconds', { value: seconds })}
    />
  );
}
