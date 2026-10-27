import { CollapsibleProgress, useProgressExpansion } from './CollapsibleProgress';
import { Check, ChevronDown, RotateCcw, X } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { LoaderMark } from '../../components/LoaderMark';
import type { AgentConnection, AgentTurn } from '../../lib/agentChat';
import { turnActive } from '../../lib/agentChat';
import type { LiveTurn } from '../../lib/agentProgress';
import { AgentLiveProgress } from './AgentLiveProgress';
import './question-progress.css';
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

const queryStep = (step: string): 'interpret' | 'retry' | 'query' | 'review' =>
  step === 'retry' || step === 'query' || step === 'review' ? step : 'interpret';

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

/** The lines a turn told as it worked: added while it runs, kept compact once it ends. */
export function AgentNarration({
  lines,
  live = false,
}: {
  lines: { sequence: number; source: 'agent' | 'host'; text: string }[];
  live?: boolean;
}) {
  if (lines.length === 0) return null;
  return (
    <ol
      className="agent-narration"
      data-settled={live ? undefined : true}
      aria-live={live ? 'polite' : undefined}
    >
      {lines.map((line) => (
        <li key={line.sequence} className="agent-narration-line" data-source={line.source}>
          {line.text}
        </li>
      ))}
    </ol>
  );
}

/** The same growing rail as a data question, driven by work the host actually observed. */
export function AgentTurnPanel({
  turn,
  onResume,
  connection,
  live,
}: {
  turn: AgentTurn;
  onResume: () => void;
  connection?: AgentConnection;
  /** What the turn's stream says it is doing: one sentence in place of the rail. */
  live?: LiveTurn;
}) {
  const { t } = useTranslation('agent');
  const [expanded, setExpanded] = useProgressExpansion(turn.id);
  const active = turnActive(turn) && !turn.cancel_requested;
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [active]);
  if (turn.withheld) return null;
  const steps = stations(turn);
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
      return t(`query.${key as 'interpret' | 'retry' | 'query' | 'review'}`);
    }
    return step.name && !['wait', 'compose'].includes(step.phase)
      ? t(`tools.${step.name}`)
      : t(`phases.${step.phase}.title`);
  };
  const rail = (
    <CollapsibleProgress
      label={t('title')}
      expanded={expanded}
      onExpandedChange={setExpanded}
      items={steps.map((step, index) => {
        const current = active && index === steps.length - 1;
        const interrupted = !active && index === steps.length - 1 && turn.status !== 'completed';
        const failed = step.failed || interrupted;
        const state = current ? 'now' : failed ? 'passed' : 'done';
        return (
          <li key={step.sequence} className="question-progress-step" data-state={state}>
            <div className="question-step-body">
              <span className="question-step-mark" aria-hidden="true">
                {!current && (failed ? <X size={12} /> : <Check size={12} />)}
              </span>
              <div className="question-step-title">
                <span>{title(step)}</span>
                {step.count > 1 && <small>{t('repeated', { count: step.count })}</small>}
              </div>
              {current && (
                <p className="question-step-detail" role="status">
                  {step.phase === 'query'
                    ? t(
                        `queryDetail.${queryStep(step.step) as 'interpret' | 'retry' | 'query' | 'review'}`,
                      )
                    : t(`phases.${step.phase}.detail`)}
                </p>
              )}
            </div>
          </li>
        );
      })}
    />
  );
  // A stream that tells its steps replaces the rail and the generic line while the turn
  // runs; one that does not (an earlier answerer, a polled turn) keeps them.
  const told = live?.progress;
  // What the turn has said so far, kept line by line above the one live sentence; the
  // turn's own copy when the stream has told none yet (a reload while it runs).
  const said = live?.narration?.length ? live.narration : (turn.narration ?? []);
  return (
    <div className="agent-turn" data-active={active || undefined}>
      {active && <AgentNarration lines={said} live />}
      {active && told ? (
        !told.finished && <AgentLiveProgress progress={told} receivedAt={live.receivedAt} />
      ) : active && !turn.draft ? (
        <div className="question-progress">
          <p className="question-progress-line">
            <LoaderMark />
            <span>{t('progressTitle')}</span>
            <span className="question-progress-seconds" aria-hidden="true">
              {t('seconds', { count: seconds })}
            </span>
          </p>
          {rail}
        </div>
      ) : (
        turn.calls.length > 0 && (
          <details className="agent-turn-history" open={expanded || undefined}>
            <summary>
              {turn.status === 'failed' || turn.status === 'cancelled' ? (
                <X size={14} aria-hidden="true" />
              ) : (
                <Check size={14} aria-hidden="true" />
              )}
              <span>{t('title')}</span>
              <small>{t('seconds', { count: seconds })}</small>
              <ChevronDown size={14} className="agent-turn-chevron" aria-hidden="true" />
            </summary>
            {rail}
          </details>
        )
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
  );
}
