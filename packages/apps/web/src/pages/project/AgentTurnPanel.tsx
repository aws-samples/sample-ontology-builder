import { Check, Clock3, Loader2, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { AgentTurn } from '../../lib/agentChat';
import { turnActive } from '../../lib/agentChat';
import './agent-turn.css';

const names = new Set([
  'list_metrics',
  'get_metric',
  'describe_knowledge',
  'get_source_context',
  'list_documents',
  'search_documents',
  'get_document_knowledge',
  'get_document_evidence',
  'ask',
  'get_question',
  'reply',
] as const);
type ToolName =
  | 'list_metrics'
  | 'get_metric'
  | 'describe_knowledge'
  | 'get_source_context'
  | 'list_documents'
  | 'search_documents'
  | 'get_document_knowledge'
  | 'get_document_evidence'
  | 'ask'
  | 'get_question'
  | 'reply';

type Call = AgentTurn['calls'][number];
type Step = Call & { count: number };

/**
 * The calls as steps: the same tool called again right after itself is one step, said with
 * how many times (finding related metrics twice is one search, refined). A step is still
 * going while one of its calls is; ended, it is as its last call ended.
 */
function steps(calls: Call[]): Step[] {
  const out: Step[] = [];
  for (const call of calls) {
    const last = out.at(-1);
    if (!last || last.name !== call.name) {
      out.push({ ...call, count: 1 });
      continue;
    }
    const going = (s: string) => s !== 'completed' && s !== 'failed';
    last.count += 1;
    last.elapsed_ms += call.elapsed_ms;
    if (!going(last.status)) last.status = call.status;
  }
  return out;
}

export function AgentTurnPanel({
  turn,
  onResume,
  onResult,
}: {
  turn: AgentTurn;
  onResume: () => void;
  onResult: (id: string) => void;
}) {
  const { t } = useTranslation('agent');
  if (turn.withheld) return null;
  const active = turnActive(turn) && !turn.cancel_requested;
  return (
    <div className="agent-turn" data-active={active || undefined}>
      {active && (
        <p className="agent-turn-current" role="status">
          <Loader2 size={15} aria-hidden="true" />
          {turn.status === 'waiting' ? t('waiting') : t('thinking')}
        </p>
      )}
      <details open={active}>
        <summary>
          {t('title')}
          <span>{t('calls', { count: turn.calls.length })}</span>
        </summary>
        <ol>
          {steps(turn.calls).map((step) => {
            const Icon =
              step.status === 'completed'
                ? Check
                : step.status === 'failed'
                  ? X
                  : step.status === 'waiting'
                    ? Clock3
                    : Loader2;
            return (
              <li key={step.id} data-state={step.status}>
                <Icon size={14} aria-hidden="true" />
                <span>
                  {names.has(step.name as ToolName)
                    ? t(`tools.${step.name as ToolName}`)
                    : t('title')}
                  {step.count > 1 && (
                    <span className="agent-turn-repeated">
                      {t('repeated', { count: step.count })}
                    </span>
                  )}
                </span>
                {step.elapsed_ms > 0 && <small>{(step.elapsed_ms / 1000).toFixed(1)}s</small>}
              </li>
            );
          })}
        </ol>
        <div className="agent-turn-results">
          {turn.question_ids.map((id, index) => (
            <button key={id} type="button" onClick={() => onResult(id)}>
              {t('result', { number: index + 1 })}
            </button>
          ))}
        </div>
        {active && (
          <button type="button" className="agent-turn-resume" onClick={onResume}>
            {t('resume')}
          </button>
        )}
      </details>
    </div>
  );
}
