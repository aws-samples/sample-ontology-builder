import type { StationState } from '../../components/StageRail';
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

export type ProgressStation = { key: string; path: Engine; state: StationState };

/** Keep observed attempts in order; reports can fill in steps missed between polls. */
export function extendProgress(
  previous: ProgressStation[],
  stage: Question['stage'] | undefined,
  step: Question['step'],
  tried: Engine[] = [],
): ProgressStation[] {
  const path = stage || 'queryspec';
  const reported = pathKnown(stage ?? '', step)
    ? reached(path, step, tried)
    : [{ key: 'interpret', state: 'now' as const }];
  const incoming = reported.map((entry) => ({
    ...entry,
    path: entry.key.startsWith('path.') ? (entry.key.slice(5) as Engine) : path,
  }));
  if (!previous.length) return incoming;
  const last = previous[previous.length - 1];
  const next = incoming[incoming.length - 1];
  if (last.key === next.key && last.path === next.path) return previous;
  const entries = previous.map((entry, i): ProgressStation =>
    i === previous.length - 1
      ? { ...entry, state: last.path !== next.path || step === 'retry' ? 'passed' : 'done' }
      : entry,
  );
  for (const entry of incoming.slice(0, -1)) {
    const present = entries.some(
      (kept) =>
        kept.path === entry.path && (entry.key.startsWith('path.') || kept.key === entry.key),
    );
    if (!present) entries.push(entry);
  }
  return [...entries, next];
}
