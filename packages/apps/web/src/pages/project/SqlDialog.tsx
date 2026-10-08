import { useTranslation } from 'react-i18next';
import { CopyButton } from '../../components/CopyButton';
import { Dialog } from '../../components/Dialog';
import { SqlView, useFormattedSql } from '../../components/SqlView';
import './answer-basis.css';

/** An answer's SQL in a window of its own: laid out and marked, and copied from there. */
export function SqlDialog({
  sql,
  open,
  onClose,
}: {
  sql: string;
  open: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation('project');
  const laid = useFormattedSql(sql);
  return (
    <Dialog open={open} title="SQL" onClose={onClose} className="basis-sql-dialog">
      {open && (
        <div className="basis-sql">
          <SqlView sql={sql} />
          <CopyButton
            text={laid}
            said={{
              copy: t('desk.copySql'),
              copied: t('desk.copied'),
              failed: t('desk.copyFailed'),
            }}
          />
        </div>
      )}
    </Dialog>
  );
}
