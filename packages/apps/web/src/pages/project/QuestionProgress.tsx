import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { LoaderMark } from '../../components/LoaderMark';
import type { Question } from '../../lib/questions';
import { PipelineRail, pathKnown } from './PipelineRail';
import './question-progress.css';

/** A step held this long is said with what makes it long. */
const SLOW_STEP_SECONDS = 15;

/**
 * A question on its way, in the conversation as the replies are, with no card around it:
 * the mark at work, what it is doing in words, how long it has been, and once its path is
 * known, the stations it has reached (PipelineRail). The words line keeps its place as
 * they change; a step's words give way to the next softly.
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
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  // When the step now said began, as this screen saw it change.
  const current = `${stage ?? ''}/${step ?? ''}`;
  const [seen, setSeen] = useState({ step: current, at: now });
  if (seen.step !== current) setSeen({ step: current, at: now });
  const elapsed = Math.max(0, Math.round((now - new Date(since).getTime()) / 1000));
  const slow = (now - seen.at) / 1000 >= SLOW_STEP_SECONDS;
  // Until the path is known it may be a greeting as well as a data question: only that
  // it is being read, no path and no steps it may never take.
  const known = Boolean(stage) && pathKnown(stage, step);
  const said =
    known && stage
      ? sayStep(t, stage, step, slow)
      : (label ?? t(slow ? 'answer.readingSlow' : 'answer.reading'));
  return (
    <div className="question-progress">
      <p className="question-progress-line">
        <LoaderMark />
        <StepWords words={said} />
        <span className="question-progress-seconds" aria-hidden="true">
          {t('answer.seconds', { value: elapsed })}
        </span>
      </p>
      {known && stage && <PipelineRail step={step} stage={stage} tried={tried} />}
    </div>
  );
}

/**
 * What it is doing, said once per step in a polite live region; the words before stay a
 * moment, for the eye only, fading as the new ones come in.
 */
function StepWords({ words }: { words: string }) {
  const [shown, setShown] = useState({ now: words, was: '' });
  if (shown.now !== words) setShown({ now: words, was: shown.now });
  return (
    <span className="question-progress-words">
      <span role="status">
        <span key={shown.now} className="question-progress-now">
          {shown.now}
        </span>
      </span>
      {shown.was && (
        <span
          key={shown.was}
          className="question-progress-was"
          data-words={shown.was}
          aria-hidden="true"
          onAnimationEnd={() => setShown((s) => ({ ...s, was: '' }))}
        />
      )}
    </span>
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
