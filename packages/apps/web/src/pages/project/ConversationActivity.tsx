import { ChevronDown, History } from 'lucide-react';
import { createContext, useContext, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import './conversation-activity.css';

/** Undefined preserves standalone rendering; null waits for the conversation host. */
export const HistoryHost = createContext<HTMLElement | null | undefined>(undefined);

export function HistoryRecord({
  kind,
  id,
  label,
  active = true,
  children,
}: {
  kind: 'process' | 'selection';
  id: string;
  label?: string;
  active?: boolean;
  children: ReactNode;
}) {
  const host = useContext(HistoryHost);
  if (!active || host === undefined) return children;
  if (host === null) return null;
  return createPortal(
    <div
      className="conversation-activity-entry"
      data-kind={kind}
      data-record-id={id}
      role="group"
      aria-label={label}
      title={label}
    >
      {children}
    </div>,
    host,
    `${kind}:${id}`,
  );
}

/** One collapsed history; expanded records keep using the conversation's scroll. */
export function ConversationActivity({
  onHost,
}: {
  onHost: (host: HTMLDivElement | null) => void;
}) {
  const { t } = useTranslation('project');
  return (
    <details className="conversation-activity">
      <summary>
        <History size={14} aria-hidden="true" />
        <span>{t('activity.title')}</span>
        <ChevronDown size={13} className="conversation-activity-chevron" aria-hidden="true" />
      </summary>
      <div className="conversation-activity-body" ref={onHost} />
    </details>
  );
}
