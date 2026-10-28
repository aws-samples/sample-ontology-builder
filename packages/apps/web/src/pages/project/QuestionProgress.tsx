import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNow } from '../../components/useNow';
import { durationSeconds } from '../../lib/agentProgress';
import type { Question } from '../../lib/questions';
import { ProgressChips, type ChipStep } from './ProgressChips';
import { extendProgress, pathKnown } from './question-stations';

/** A step held this long is said with what makes it long. */
const SLOW_STEP_SECONDS = 15;

/**
 * A question on its way, in the conversation as the replies are, with no card around it:
 * the steps it has reached as the same row of chips an agent turn's work is, the current
 * one at the end with its seconds. Earlier steps remain as later attempts are appended;
 * until its path is known, only that it is being read.
 */
export function QuestionProgress({
  since,
  label,
  stage,
  step,
  tried,
}: {
  since: string;
  label?: string;
  stage?: Question['stage'];
  step?: Question['step'];
  tried?: Question['tried'];
}) {
  const { t } = useTranslation('project');
  const { t: say } = useTranslation('agent');
  const now = useNow(true);
  // The steps reached, each with when this screen saw it begin (the first, when asked).
  const signature = `${since}/${stage ?? ''}/${step ?? ''}/${tried?.join(',') ?? ''}`;
  const [trail, setTrail] = useState(() => {
    const entries = extendProgress([], stage, step, tried);
    return { since, signature, entries, starts: entries.map(() => Date.parse(since)) };
  });
  if (trail.signature !== signature) {
    const same = trail.since === since;
    const entries = extendProgress(same ? trail.entries : [], stage, step, tried);
    const kept = same ? trail.starts : [];
    const starts = entries.map((_, i) => kept[i] ?? (i === 0 ? Date.parse(since) : now));
    setTrail({ since, signature, entries, starts });
  }
  const begun = trail.starts.at(-1) ?? Date.parse(since);
  const slow = (now - begun) / 1000 >= SLOW_STEP_SECONDS;
  // Until the path is known it may be a greeting as well as a data question: only that
  // it is being read, no path and no steps it may never take.
  const known = Boolean(stage) && pathKnown(stage, step);
  const said =
    known && stage
      ? sayStep(t, stage, step, slow)
      : (label ?? t(slow ? 'answer.readingSlow' : 'answer.reading'));
  const steps: ChipStep[] = trail.entries.map((entry, i) => {
    const until = trail.starts[i + 1] ?? now;
    const ms = until - trail.starts[i];
    return {
      key: `${trail.since}:${i}`,
      name: t(`answer.rail.${entry.key}` as never),
      // A path is named as itself while it runs ("Ontop", not "Ontop 중").
      working: entry.key.startsWith('path.') ? t(`answer.rail.${entry.key}` as never) : undefined,
      state: entry.state === 'next' ? 'done' : entry.state,
      seconds: ms > 0 ? say('seconds', { count: durationSeconds(ms) }) : undefined,
    };
  });
  return (
    <div className="question-progress">
      <ProgressChips steps={steps} label={t('answer.rail.label')} said={said} />
    </div>
  );
}

/** What the question is doing now, from the path and step the answer reported. */
function sayStep(
  t: (key: never) => string,
  stage: Question['stage'],
  step: Question['step'],
  slow: boolean,
): string {
  const say = (key: string) => t(key as never);
  if (step === 'review') return say('answer.step.review');
  if (stage === 'ontop') return say('paths.tryingOntop');
  if (stage === 'direct') return say('paths.tryingDirect');
  if (step === 'query') return say(slow ? 'answer.step.querySlow' : 'answer.step.query');
  return say('answer.step.retry');
}
