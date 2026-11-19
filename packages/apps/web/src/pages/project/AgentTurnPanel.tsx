import { ArrowUpRight, ListTree, RotateCcw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useState, type ReactNode } from 'react';
import { useNow } from '../../components/useNow';
import { locale } from '../../i18n';
import type { AgentConnection, AgentTurn } from '../../lib/agentChat';
import type { LiveTurn } from '../../lib/agentProgress';
import { ThinkingIndicator } from '../../components/ThinkingIndicator';
import { ModelMarkdown } from '../../components/ModelMarkdown';
import { HistoryRecord } from './ConversationActivity';
import { CurrentCalculation, completedCalculationPlans } from './CurrentCalculation';
import { CurrentStage, type StageItem } from './CurrentStage';
import { ProgressTimeline } from './ProgressTimeline';
import { activityKeys, phaseActivity, turnMs, turnTrace } from './progress-trace';
import type { Question } from '../../lib/questions';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import './agent-turn.css';

/** Live work stays in place; completed steps open from that reply's history button. */
export function AgentTurnPanel({
  turn,
  onResume,
  connection,
  live,
  forceActive = false,
  subject,
  completedUpdates = [],
  evidence = [],
  onEvidence,
  persistent = false,
  previewContent,
  workQuestion,
  awaitingResults = false,
}: {
  turn: AgentTurn;
  onResume: () => void;
  connection?: AgentConnection;
  /** What the turn's stream says it is doing: its steps, with their names and times. */
  live?: LiveTurn;
  forceActive?: boolean;
  subject?: string;
  /** The owner has applied current question, language and access checks. */
  completedUpdates?: readonly { sequence: number; text: string }[];
  evidence?: readonly { id: string; label: string }[];
  onEvidence?: (id: string) => void;
  /** A live exchange keeps this surface mounted when results and final prose arrive. */
  persistent?: boolean;
  /** Checked calculations remain in the process record until certified for the answer. */
  previewContent?: ReactNode;
  workQuestion?: Question;
  /** The model finished, but the conversation is still loading its result records. */
  awaitingResults?: boolean;
}) {
  const { t } = useTranslation('agent');
  const { t: projectText } = useTranslation('project');
  const active =
    (forceActive || ['queued', 'running'].includes(turn.status)) && !turn.cancel_requested;
  const now = useNow(active);
  if (turn.withheld) return null;
  const seconds = Math.max(
    0,
    Math.round(
      ((turn.finished_at ? Date.parse(turn.finished_at) : now) - Date.parse(turn.created_at)) /
        1000,
    ),
  );
  const reconnect = active && connection === 'disconnected';
  const told = turn.progress_detail ?? live?.progress;
  const currentStep =
    workQuestion?.step ?? told?.history.at(-1)?.step ?? told?.step ?? turn.progress?.at(-1)?.step;
  const steps = turnTrace(t, turn, live, active, locale());
  const current = steps.at(-1);
  const historyActions =
    evidence.length && onEvidence
      ? (close: () => void) => (
          <div
            className="agent-evidence-links"
            role="group"
            aria-label={projectText('activity.evidence')}
          >
            {evidence.map((item) => (
              <button
                key={item.id}
                type="button"
                aria-label={projectText('activity.evidenceFor', { question: item.label })}
                onClick={() => {
                  close();
                  onEvidence(item.id);
                }}
              >
                <ListTree size={15} aria-hidden="true" />
                <span>
                  {evidence.length > 1 && <strong>{item.label}</strong>}
                  <span>{projectText('activity.viewEvidence')}</span>
                </span>
                <ArrowUpRight size={14} aria-hidden="true" />
              </button>
            ))}
          </div>
        )
      : undefined;
  if (persistent) {
    const interrupted = turn.cancel_requested || ['failed', 'cancelled'].includes(turn.status);
    const status = interrupted
      ? turn.cancel_requested || turn.status === 'cancelled'
        ? 'cancelled'
        : 'failed'
      : turn.status === 'waiting'
        ? 'work.waiting'
        : 'completed';
    const activity =
      currentStep && currentStep in activityKeys
        ? activityKeys[currentStep as keyof typeof activityKeys]
        : (phaseActivity[turn.progress?.at(-1)?.phase as keyof typeof phaseActivity] ??
          'activity.understanding');
    const description = awaitingResults ? t('work.loadingResults') : t(activity);
    const name = current?.name ?? t('steps.understanding.plain');
    const took = new Intl.NumberFormat(locale(), {
      minimumFractionDigits: 1,
      maximumFractionDigits: 1,
    }).format(turnMs(turn, now) / 1000);
    // At most three lines beneath the name, each kept to one line:
    // what the agent said of this work (said as it began, so perhaps in the step before),
    // what the stage is for, and the latest it read or a data result reported.
    const commentary = [...(steps.at(-2)?.details ?? []), ...(current?.details ?? [])]
      .filter((line) => line.source === 'agent')
      .at(-1);
    const read = (current?.details ?? []).filter((line) => line.source !== 'agent').at(-1);
    const shown: StageItem = active
      ? {
          kind: 'stage',
          key: current?.key ?? 'start',
          state: 'now',
          name,
          lines: [
            ...(commentary ? [{ text: commentary.text, tone: 'said' as const }] : []),
            { text: description, tone: 'lead' as const },
            ...(read ? [{ text: read.text }] : []),
          ],
          elapsed: t('seconds', { count: seconds }),
        }
      : {
          kind: 'settled',
          key: 'settled',
          tone: interrupted ? 'interrupted' : 'done',
          text: t('trace.summary', { status: t(status), count: steps.length, seconds: took }),
        };
    return (
      <section
        className="agent-turn agent-workspace"
        aria-label={t('work.title')}
        data-active={active || undefined}
        data-response-step={active ? (currentStep ?? turn.progress?.at(-1)?.step) : undefined}
        data-response-sequence={active ? told?.sequence : undefined}
      >
        <CurrentStage
          shown={shown}
          announce={shown.kind === 'stage' ? `${name} · ${description}` : shown.text}
        />
        <HistoryRecord kind="process" id={turn.id} label={subject} actions={historyActions} compact>
          <div className="agent-turn-history">
            <ProgressTimeline steps={steps} label={t('title')} />
            {active && previewContent}
            {!active &&
              turn.status === 'completed' &&
              !turn.cancel_requested &&
              completedUpdates.length > 0 && (
                <div className="agent-update-history">
                  {completedUpdates.map((line) => (
                    <div key={line.sequence}>
                      <ModelMarkdown text={line.text} />
                    </div>
                  ))}
                </div>
              )}
          </div>
        </HistoryRecord>
        {reconnect && (
          <div className="agent-connection" role="status">
            <span>{t('disconnected')}</span>
            <button type="button" onClick={onResume}>
              <RotateCcw size={13} aria-hidden="true" />
              {t('resume')}
            </button>
          </div>
        )}
      </section>
    );
  }
  return (
    <HistoryRecord
      kind="process"
      id={turn.id}
      label={subject}
      detail={t('seconds', { count: seconds })}
      active={!active}
      actions={historyActions}
    >
      <div
        className="agent-turn"
        data-active={active || undefined}
        data-history={!active || undefined}
        data-response-step={active ? (currentStep ?? turn.progress?.at(-1)?.step) : undefined}
        data-response-sequence={active ? told?.sequence : undefined}
      >
        {active ? (
          <>
            <ThinkingIndicator
              activity={current?.name}
              detail={current?.details.find((line) => line.source === 'read')?.text}
              elapsed={seconds >= 8 ? t('seconds', { count: seconds }) : undefined}
            />
            {currentStep && currentStep in activityKeys && (
              <p className="agent-work-note" aria-live="polite" aria-atomic="true">
                {t(activityKeys[currentStep as keyof typeof activityKeys])}
              </p>
            )}
            <CurrentCalculation plans={turn.current_plans ?? []} />
          </>
        ) : (
          <div className="agent-turn-history">
            <ProgressTimeline steps={steps} label={t('title')} />
            {turn.status === 'completed' &&
              !turn.cancel_requested &&
              completedUpdates.length > 0 && (
                <div className="agent-update-history">
                  {completedUpdates.map((line) => (
                    <div key={line.sequence}>
                      <ModelMarkdown text={line.text} />
                    </div>
                  ))}
                </div>
              )}
          </div>
        )}
        {reconnect && (
          <div className="agent-connection" role="status">
            <span>{t('disconnected')}</span>
            <button type="button" onClick={onResume}>
              <RotateCcw size={13} aria-hidden="true" />
              {t('resume')}
            </button>
          </div>
        )}
      </div>
    </HistoryRecord>
  );
}

/** This changing context stays below the persistent introduction. */
export function AgentCalculationContext({
  turn,
  active,
  results,
  snapshot,
}: {
  turn: AgentTurn;
  active: boolean;
  results: Question[];
  snapshot?: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('agent');
  const plans =
    active && turn.current_plans?.length
      ? turn.current_plans
      : completedCalculationPlans(results, snapshot);
  const [seen, setSeen] = useState(Boolean(plans.length));
  if (plans.length && !seen) setSeen(true);
  if (
    turn.withheld ||
    turn.cancel_requested ||
    ['failed', 'cancelled'].includes(turn.status) ||
    (!seen && !plans.length)
  )
    return null;
  return (
    <div className="agent-workspace-context">
      <CurrentCalculation
        plans={plans}
        completed={!active}
        empty={t(active ? 'calculation.updating' : 'calculation.unavailable')}
      />
    </div>
  );
}
