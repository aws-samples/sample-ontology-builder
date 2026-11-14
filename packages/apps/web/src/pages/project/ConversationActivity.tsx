import { History, MessageSquareReply, SquareArrowOutUpRight } from 'lucide-react';
import { useId, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import './conversation-activity.css';

type RecordProps = {
  kind: 'process' | 'selection';
  id: string;
  label?: string;
  detail?: string;
  active?: boolean;
  compact?: boolean;
  children: ReactNode;
  actions?: (close: () => void) => ReactNode;
};

/** A completed record stays beside its own reply and opens without moving the thread. */
export function HistoryRecord({ active = true, ...record }: RecordProps) {
  return active ? (
    <RecordDialog key={`${record.kind}:${record.id}`} {...record} />
  ) : (
    record.children
  );
}

function RecordDialog({
  kind,
  id,
  label,
  detail,
  children,
  actions,
  compact,
}: Omit<RecordProps, 'active'>) {
  const { t } = useTranslation('project');
  const dialogId = useId();
  const [open, setOpen] = useState(false);
  const title = t(kind === 'process' ? 'progress.history' : 'activity.selection');
  return (
    <div
      className="conversation-activity-entry"
      data-kind={kind}
      data-record-id={id}
      data-compact={compact || undefined}
    >
      <button
        type="button"
        className="conversation-activity-trigger"
        title={compact ? title : undefined}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={dialogId}
        onClick={() => setOpen(true)}
      >
        {kind === 'process' ? (
          <History size={14} aria-hidden="true" />
        ) : (
          <MessageSquareReply size={14} aria-hidden="true" />
        )}
        <span className={compact ? 'visually-hidden' : undefined}>{title}</span>
        {detail && <small>{detail}</small>}
        {!compact && <SquareArrowOutUpRight size={12} aria-hidden="true" />}
      </button>
      <Dialog
        id={dialogId}
        open={open}
        title={title}
        onClose={() => setOpen(false)}
        className="conversation-activity-dialog"
      >
        {(label || detail) && (
          <div className="conversation-activity-context">
            {label && <p>{label}</p>}
            {detail && <small>{detail}</small>}
          </div>
        )}
        <div className="conversation-activity-body">{children}</div>
        {actions && (
          <footer className="conversation-activity-actions">{actions(() => setOpen(false))}</footer>
        )}
      </Dialog>
    </div>
  );
}
