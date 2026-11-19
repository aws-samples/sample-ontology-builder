import { Check, X } from 'lucide-react';
import { useId, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { locale } from '../../i18n';
import type { AgentTurn } from '../../lib/agentChat';
import type { LiveTurn } from '../../lib/agentProgress';
import { turnTrace, type TraceStep } from './progress-trace';
import './progress-timeline.css';

function Mark({ state }: { state: TraceStep['state'] }) {
  if (state === 'now') return <span className="progress-timeline-dot" aria-hidden="true" />;
  const Icon = state === 'failed' ? X : Check;
  return <Icon size={12} strokeWidth={2.4} aria-hidden="true" />;
}

/**
 * A turn's steps, one row each, top to bottom: when each began since the turn was received
 * (the server's clocks), its mark (a dot while it runs, a check once done, a cross where it
 * stopped), its sentence and, along a thin line, what it read or was said while it ran.
 */
export function ProgressTimeline({ steps, label }: { steps: TraceStep[]; label: string }) {
  const { t } = useTranslation('agent');
  const ms = new Intl.NumberFormat(locale());
  return (
    <ol className="progress-timeline" aria-label={label}>
      {steps.map((step) => (
        <li key={step.key} data-state={step.state}>
          <span className="progress-timeline-at">
            {step.atMs !== undefined && t('trace.at', { ms: ms.format(Math.round(step.atMs)) })}
          </span>
          <span className="progress-timeline-mark">
            <Mark state={step.state} />
          </span>
          <div className="progress-timeline-body">
            <span className="progress-timeline-title">{step.title}</span>
            {step.details.length > 0 && (
              <ul className="progress-timeline-details">
                {step.details.map((line, index) => (
                  <li key={index} data-source={line.source}>
                    {line.text}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </li>
      ))}
    </ol>
  );
}

/** A turn's timeline as its stored record or live stream tells it. */
export function TurnTimeline({ turn, live }: { turn: AgentTurn; live?: LiveTurn }) {
  const { t } = useTranslation('agent');
  if (turn.withheld) return null;
  const active = ['queued', 'running'].includes(turn.status) && !turn.cancel_requested;
  return <ProgressTimeline steps={turnTrace(t, turn, live, active, locale())} label={t('title')} />;
}

/** How the turn behind an answer went, heading what 자세히 보기 says of how it was made. */
export function ProgressSection({ children }: { children: ReactNode }) {
  const { t } = useTranslation('project');
  const id = useId();
  return (
    <section className="answer-explorer-progress" aria-labelledby={id}>
      <h3 id={id}>{t('details.progress')}</h3>
      {children}
    </section>
  );
}
