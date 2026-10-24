import { Check, ChevronDown } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { LoaderMark } from '../../components/LoaderMark';
import { locale } from '../../i18n';
import {
  durationSeconds,
  stepMs,
  type LiveTurn,
  type ProgressEvent,
  type ProgressStep,
} from '../../lib/agentProgress';

// Which words a step's sentence is filled with, in the order the server tries them
// (application/questions/agent_steps.py TEMPLATES); none: the plain sentence.
const FILLED: Record<string, readonly string[]> = {
  understanding: [],
  checking_definition: ['metric', 'table'],
  choosing_service: [],
  reading_documents: ['document'],
  reading_data: ['total'],
  waiting_for_data: [],
  reviewing_results: [],
  composing: [],
  checking_answer: [],
  coverage_repair: [],
};

/**
 * A step in the reader's language: the server's own sentence when the turn was answered in
 * it, else the same template filled with the same words; an unknown step, as sent.
 */
function said(t: TFunction<'agent'>, step: ProgressStep, language: string): string {
  const slots = FILLED[step.step];
  if (language === locale() || !slots) return step.text;
  const slot = slots.find((name) => name in step.words) ?? 'plain';
  return t(`steps.${step.step}.${slot}` as 'steps.understanding.plain', step.words);
}

function useNow(running: boolean) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running]);
  return now;
}

/**
 * One sentence for what the turn is doing now, replaced as it moves on, with the time the
 * turn has taken; the steps so far, and how long each took, folded beneath it.
 */
export function AgentLiveProgress({
  progress,
  receivedAt,
}: {
  progress: ProgressEvent;
  receivedAt: LiveTurn['receivedAt'];
}) {
  const { t } = useTranslation('agent');
  const now = useNow(!progress.finished);
  const waited = progress.turn_elapsed_ms + (progress.finished ? 0 : Math.max(0, now - receivedAt));
  const history = progress.history.length ? progress.history : [progress];
  return (
    <div className="question-progress agent-live-progress">
      <p className="question-progress-line">
        <LoaderMark />
        {/* Read out when the step changes; the ticking seconds are not. */}
        <span className="agent-live-step" role="status" aria-live="polite">
          <span key={progress.sequence} className="agent-live-step-text">
            {said(t, progress, progress.language)}
          </span>
        </span>
        <span className="question-progress-seconds" aria-hidden="true">
          {t('seconds', { count: Math.round(waited / 1000) })}
        </span>
      </p>
      <details className="agent-turn-history agent-live-steps">
        <summary>
          <span>{t('showSteps')}</span>
          <ChevronDown size={14} className="agent-turn-chevron" aria-hidden="true" />
        </summary>
        <ol className="question-progress-steps" aria-label={t('title')}>
          {history.map((step) => {
            const current = step.sequence === progress.sequence && !step.finished_at;
            return (
              <li
                key={step.sequence}
                className="question-progress-step"
                data-state={current ? 'now' : 'done'}
              >
                <div className="question-step-body">
                  <span className="question-step-mark" aria-hidden="true">
                    {!current && <Check size={12} />}
                  </span>
                  <div className="question-step-title">
                    <span>{said(t, step, progress.language)}</span>
                    <small>
                      {t('seconds', {
                        count: durationSeconds(stepMs(step, receivedAt, now)),
                      })}
                    </small>
                  </div>
                </div>
              </li>
            );
          })}
        </ol>
      </details>
    </div>
  );
}
