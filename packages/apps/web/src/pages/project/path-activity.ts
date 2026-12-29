import type { TFunction } from 'i18next';
import type { ProgressStep } from '../../lib/agentProgress';

// Keep to the host operations in agent_activities.py. A query or the writer's own
// explanation is never a stage name, subtitle or counter, even on an older stream.
const steps = {
  direct_write: 'interpreting_question',
  direct_explore: 'running_query',
  direct_check: 'verifying_result',
  direct_run: 'running_query',
  ontop_write: 'interpreting_question',
  ontop_translate: 'interpreting_question',
  ontop_run: 'running_query',
} as const;

type Key = keyof typeof steps;
export type PathActivity = {
  key: Key;
  name: string;
  description: string;
  detail?: string;
};

const known = (key: unknown): key is Key => typeof key === 'string' && Object.hasOwn(steps, key);
const count = (value: unknown): number =>
  typeof value === 'number' && Number.isInteger(value) && value > 0 && value < 100 ? value : 0;

function activity(t: TFunction<'agent'>, key: Key, reads: number, running: number): PathActivity {
  return {
    key,
    name: t(`path.${key}.name`),
    description: t(`path.${key}.lead`),
    detail:
      [
        ...(running ? [t('path.running', { number: running })] : []),
        ...(reads ? [t('path.completed', { number: reads })] : []),
      ].join(' · ') || undefined,
  };
}

/** A stored turn step or live progress event. */
export function stepActivity(t: TFunction<'agent'>, step: ProgressStep) {
  const { activity: key, reads, running } = step.words;
  if (!known(key) || steps[key] !== step.step) return;
  return activity(
    t,
    key,
    key.startsWith('direct_') ? count(reads) : 0,
    key === 'direct_explore' ? count(running) : 0,
  );
}

/** A question snapshot before its detailed agent progress arrives. */
export function questionActivity(t: TFunction<'agent'>, stage?: string, step?: string) {
  if (!stage || !step) return;
  const [key, ...numbers] = step.split(':');
  if (!known(key) || key.split('_')[0] !== stage) return;
  if (key === 'direct_explore') {
    if (numbers.length !== 2 || !/^[1-9][0-9]?$/.test(numbers[1])) return;
  } else if (numbers.length && (stage !== 'direct' || numbers.length !== 1)) return;
  if (numbers.length && !/^(0|[1-9][0-9]?)$/.test(numbers[0])) return;
  return activity(t, key, count(Number(numbers[0])), count(Number(numbers[1])));
}
