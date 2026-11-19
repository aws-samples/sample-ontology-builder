import { MessageSquareReply, SquareArrowOutUpRight } from 'lucide-react';
import { useId, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import './conversation-activity.css';

type RecordProps = {
  kind: 'selection';
  id: string;
  label?: string;
  active?: boolean;
  children: ReactNode;
};

/** A completed record stays beside its own reply and opens without moving the thread. */
export function HistoryRecord({ active = true, ...record }: RecordProps) {
  return active ? (
    <RecordDialog key={`${record.kind}:${record.id}`} {...record} />
  ) : (
    record.children
  );
}

function RecordDialog({ kind, id, label, children }: Omit<RecordProps, 'active'>) {
  const { t } = useTranslation('project');
  const dialogId = useId();
  const [open, setOpen] = useState(false);
  const title = t('activity.selection');
  return (
    <div className="conversation-activity-entry" data-kind={kind} data-record-id={id}>
      <button
        type="button"
        className="conversation-activity-trigger"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={dialogId}
        onClick={() => setOpen(true)}
      >
        <MessageSquareReply size={14} aria-hidden="true" />
        <span>{title}</span>
        <SquareArrowOutUpRight size={12} aria-hidden="true" />
      </button>
      <Dialog
        id={dialogId}
        open={open}
        title={title}
        onClose={() => setOpen(false)}
        className="conversation-activity-dialog"
      >
        {label && (
          <div className="conversation-activity-context">
            <p>{label}</p>
          </div>
        )}
        <div className="conversation-activity-body">{children}</div>
      </Dialog>
    </div>
  );
}
