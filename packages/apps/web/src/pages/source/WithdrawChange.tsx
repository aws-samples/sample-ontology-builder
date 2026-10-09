import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';

/** Withdrawing a stored proposal is separate from removing a local selection. */
export function WithdrawChange({
  title,
  busy,
  onConfirm,
}: {
  title: string;
  busy: boolean;
  onConfirm: () => void;
}) {
  const { t } = useTranslation('review');
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" disabled={busy} onClick={() => setOpen(true)}>
        {t('withdraw')}
      </button>
      <Dialog open={open} onClose={() => setOpen(false)} title={t('withdraw')}>
        <div className="edit-form">
          <p>{t('withdrawConfirm', { title })}</p>
          <div className="edit-actions">
            <Button variant="secondary" onClick={() => setOpen(false)}>
              {t('keepProposal')}
            </Button>
            <Button
              variant="danger"
              disabled={busy}
              onClick={() => {
                onConfirm();
                setOpen(false);
              }}
            >
              {t('withdraw')}
            </Button>
          </div>
        </div>
      </Dialog>
    </>
  );
}
