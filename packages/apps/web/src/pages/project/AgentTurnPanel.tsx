import { Check, Clock3, Loader2, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { AgentTurn } from '../../lib/agentChat';
import { turnActive } from '../../lib/agentChat';
import './agent-turn.css';

const names = new Set([
  'list_metrics',
  'get_metric',
  'describe_knowledge',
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
  | 'list_documents'
  | 'search_documents'
  | 'get_document_knowledge'
  | 'get_document_evidence'
  | 'ask'
  | 'get_question'
  | 'reply';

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
          {turn.calls.map((call) => {
            const Icon =
              call.status === 'completed'
                ? Check
                : call.status === 'failed'
                  ? X
                  : call.status === 'waiting'
                    ? Clock3
                    : Loader2;
            return (
              <li key={call.id} data-state={call.status}>
                <Icon size={14} aria-hidden="true" />
                <span>
                  {names.has(call.name as ToolName)
                    ? t(`tools.${call.name as ToolName}`)
                    : t('title')}
                </span>
                {call.elapsed_ms > 0 && <small>{(call.elapsed_ms / 1000).toFixed(1)}s</small>}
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
