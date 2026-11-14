import { ArrowUpRight, Check, ListTree, RotateCcw, TriangleAlert } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useState, type ReactNode } from 'react';
import { useNow } from '../../components/useNow';
import type { AgentConnection, AgentTurn } from '../../lib/agentChat';
import type { LiveTurn } from '../../lib/agentProgress';
import { toldSteps } from './AgentLiveProgress';
import { ProgressChips, StepList, type ChipStep } from './ProgressChips';
import { ThinkingIndicator } from '../../components/ThinkingIndicator';
import { ModelMarkdown } from '../../components/ModelMarkdown';
import { HistoryRecord } from './ConversationActivity';
import { CurrentCalculation, completedCalculationPlans } from './CurrentCalculation';
import type { Question, Step } from '../../lib/questions';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import './agent-turn.css';

const toolNames = new Set([
  'list_metrics',
  'get_metric',
  'describe_knowledge',
  'get_source_context',
  'list_document_collections',
  'get_document_collection',
  'read_collection_table',
  'list_documents',
  'search_documents',
  'get_document_knowledge',
  'get_document_evidence',
  'ask',
  'get_question',
  'reply',
  'clarify',
] as const);
type ToolName = typeof toolNames extends Set<infer T> ? T : never;
type Progress = NonNullable<AgentTurn['progress']>[number];
type Station = Progress & { name?: ToolName; failed: boolean; count: number };

const queryStep = (step: string): Step =>
  ['prepare', 'search', 'interpret', 'retry', 'data_clock', 'query', 'review', 'evidence'].includes(
    step,
  )
    ? (step as Step)
    : 'interpret';

function stations(turn: AgentTurn): Station[] {
  const progress: Progress[] = turn.progress?.length
    ? turn.progress
    : turn.calls.length
      ? turn.calls.map((call, index) => ({
          sequence: index + 1,
          phase: call.name === 'ask' || call.name === 'reply' ? 'query' : 'knowledge',
          call_id: call.id,
          stage: '',
          step: '',
        }))
      : [{ sequence: 1, phase: 'understand', call_id: '', stage: '', step: '' }];
  const found: Station[] = [];
  for (const step of progress) {
    const call = turn.calls.find((c) => c.id === step.call_id);
    const name = call && toolNames.has(call.name as ToolName) ? (call.name as ToolName) : undefined;
    const previous = found.at(-1);
    if (
      previous &&
      previous.call_id === step.call_id &&
      previous.phase === 'query' &&
      step.phase === 'query' &&
      queryStep(previous.step) === queryStep(step.step)
    ) {
      previous.step = step.step;
      continue;
    }
    if (
      previous &&
      name &&
      previous.name === name &&
      previous.phase === step.phase &&
      previous.step === step.step &&
      previous.call_id !== step.call_id
    ) {
      previous.count += 1;
      previous.failed ||= call?.status === 'failed';
    } else {
      found.push({ ...step, name, failed: call?.status === 'failed', count: 1 });
    }
  }
  return found;
}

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
  const title = (step: Station) => {
    if (step.step === 'review') return t('query.review');
    if (step.phase === 'query') {
      const key = queryStep(step.step);
      return t(`query.${key}`);
    }
    return step.name && !['wait', 'compose'].includes(step.phase)
      ? t(`tools.${step.name}`)
      : t(`phases.${step.phase}.title`);
  };
  const observed = (): ChipStep[] => {
    const found = stations(turn);
    return found.map((step, index) => {
      const last = index === found.length - 1;
      const current = active && last;
      const interrupted = !active && last && ['failed', 'cancelled'].includes(turn.status);
      return {
        key: step.sequence,
        name: title(step),
        note: step.count > 1 ? t('repeated', { count: step.count }) : undefined,
        state: current ? 'now' : step.failed || interrupted ? 'failed' : 'done',
        // Only the turn's own time is known here, not each step's.
        seconds: current ? t('seconds', { count: seconds }) : undefined,
      };
    });
  };
  const told = turn.progress_detail ?? live?.progress;
  const currentStep =
    workQuestion?.step ?? told?.history.at(-1)?.step ?? told?.step ?? turn.progress?.at(-1)?.step;
  const steps = (told ? toldSteps(t, told, live?.receivedAt ?? now, now) : observed()).map(
    (step, index, all) =>
      !active && index === all.length - 1 && ['failed', 'cancelled'].includes(turn.status)
        ? { ...step, state: 'failed' as const }
        : !active && step.state === 'now'
          ? {
              ...step,
              state:
                turn.status === 'completed' || turn.status === 'waiting'
                  ? ('done' as const)
                  : ('failed' as const),
            }
          : step,
  );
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
    return (
      <section
        className="agent-turn agent-workspace"
        aria-label={t('work.title')}
        data-active={active || undefined}
        data-response-step={active ? (currentStep ?? turn.progress?.at(-1)?.step) : undefined}
        data-response-sequence={active ? told?.sequence : undefined}
      >
        <div className="agent-workspace-stage-track">
          <ProgressChips steps={steps} label={t('work.stages')} />
        </div>
        <div className="agent-workspace-status">
          {active ? (
            <div
              className="agent-workspace-running"
              role="status"
              title={`${description} · ${t('seconds', { count: seconds })}`}
            >
              <span key={description} className="agent-workspace-description" title={description}>
                {description}
              </span>
              <small aria-hidden="true">{t('seconds', { count: seconds })}</small>
            </div>
          ) : (
            <div
              className="agent-workspace-finished"
              role="status"
              title={`${t(status)} · ${t('seconds', { count: seconds })}`}
            >
              {interrupted ? (
                <TriangleAlert size={20} aria-hidden="true" />
              ) : (
                <Check size={20} aria-hidden="true" />
              )}
              <span>{t(status)}</span>
              <small>{t('seconds', { count: seconds })}</small>
            </div>
          )}
        </div>
        <HistoryRecord kind="process" id={turn.id} label={subject} actions={historyActions} compact>
          <div className="agent-turn-history">
            <StepList steps={steps} label={t('title')} />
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
              activity={steps.at(-1)?.name}
              detail={steps.at(-1)?.target}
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
            <StepList steps={steps} label={t('title')} />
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

const phaseActivity = {
  understand: 'activity.understanding',
  knowledge: 'activity.checking_definition',
  documents: 'activity.reading_documents',
  query: 'activity.running_query',
  review: 'activity.reviewing_results',
  compose: 'activity.composing',
  wait: 'activity.waiting_for_data',
} as const;

const activityKeys = {
  understanding: 'activity.understanding',
  checking_definition: 'activity.checking_definition',
  choosing_service: 'activity.choosing_service',
  reading_documents: 'activity.reading_documents',
  reading_data: 'activity.running_query',
  waiting_for_data: 'activity.waiting_for_data',
  reviewing_results: 'activity.reviewing_results',
  composing: 'activity.composing',
  checking_answer: 'activity.checking_answer',
  coverage_repair: 'activity.coverage_repair',
  retrying_model: 'activity.retrying_model',
  prepare: 'activity.preparing_knowledge',
  search: 'activity.searching_schema',
  interpret: 'activity.interpreting_question',
  retry: 'activity.interpreting_question',
  data_clock: 'activity.checking_data_dates',
  query: 'activity.running_query',
  review: 'activity.verifying_result',
  evidence: 'activity.finding_evidence',
  preparing_knowledge: 'activity.preparing_knowledge',
  searching_schema: 'activity.searching_schema',
  interpreting_question: 'activity.interpreting_question',
  checking_data_dates: 'activity.checking_data_dates',
  running_query: 'activity.running_query',
  verifying_result: 'activity.verifying_result',
  finding_evidence: 'activity.finding_evidence',
} as const;
