import { CollapsibleProgress, useProgressExpansion } from './CollapsibleProgress';
import { useTranslation } from 'react-i18next';
import { useState } from 'react';
import { ArrowDownRight, Check } from 'lucide-react';
import { motion, useReducedMotion } from 'motion/react';
import type { StationState } from '../../components/StageRail';
import { fade, spring } from '../../components/motion';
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

type ProgressStation = { key: string; path: Engine; state: StationState };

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

/** A growing vertical history that remains when the answer path changes. */
export function PipelineRail({
  step,
  stage,
  tried,
  since,
  description,
}: {
  step: Question['step'];
  stage?: Question['stage'];
  tried?: Engine[];
  since: string;
  description: string;
}) {
  const { t } = useTranslation('project');
  const still = useReducedMotion() ?? false;
  const signature = `${since}/${stage ?? ''}/${step ?? ''}/${tried?.join(',') ?? ''}`;
  const [trail, setTrail] = useState(() => ({
    since,
    signature,
    entries: extendProgress([], stage, step, tried),
  }));
  if (trail.signature !== signature) {
    setTrail({
      since,
      signature,
      entries: extendProgress(trail.since === since ? trail.entries : [], stage, step, tried),
    });
  }
  const [expanded, setExpanded] = useProgressExpansion(since);
  const known = pathKnown(stage ?? '', step);
  return (
    <CollapsibleProgress
      label={t('answer.rail.label')}
      expanded={expanded}
      onExpandedChange={setExpanded}
      items={trail.entries.map((entry, index) => (
        <ProgressStep
          key={`${since}:${index}`}
          entry={entry}
          description={description}
          known={known}
          still={still}
        />
      ))}
    />
  );
}

function ProgressStep({
  entry,
  description,
  known,
  still,
}: {
  entry: ProgressStation;
  description: string;
  known: boolean;
  still: boolean;
}) {
  const { t } = useTranslation('project');
  const active = entry.state === 'now';
  const [lastDescription, setLastDescription] = useState(description);
  if (active && lastDescription !== description) setLastDescription(description);
  return (
    <motion.li
      className="question-progress-step"
      data-state={entry.state}
      initial={still ? false : { height: 0, opacity: 0 }}
      animate={{ height: 'auto', opacity: 1 }}
      transition={still ? { duration: 0 } : { height: spring.gentle, opacity: fade(0.3) }}
    >
      <div className="question-step-body">
        <span className="question-step-mark" aria-hidden="true">
          {entry.state === 'done' ? (
            <Check size={12} />
          ) : entry.state === 'passed' ? (
            <ArrowDownRight size={12} />
          ) : null}
        </span>
        <div className="question-step-title">
          <span>{t(`answer.rail.${entry.key}` as never)}</span>
          {known && entry.path === 'queryspec' && !entry.key.startsWith('path.') && (
            <small>{t('answer.rail.path.queryspec')}</small>
          )}
        </div>
        <motion.div
          className="question-step-detail"
          initial={false}
          animate={{ height: active ? 'auto' : 0, opacity: active ? 1 : 0 }}
          transition={still ? { duration: 0 } : { height: spring.gentle, opacity: fade(0.22) }}
          aria-hidden={!active}
        >
          <motion.p
            key={lastDescription}
            role={active ? 'status' : undefined}
            initial={still ? false : { opacity: 0 }}
            animate={{ opacity: 1 }}
            transition={still ? { duration: 0 } : fade(0.3)}
          >
            {lastDescription}
          </motion.p>
        </motion.div>
      </div>
    </motion.li>
  );
}
