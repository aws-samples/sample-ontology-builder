import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';

/** Withdrawing a stored proposal is separate from removing a local selection. */
export function WithdrawChange({
  title,
  busy,
  onConfirm,
  canRemember = false,
  changes = [],
}: {
  title: string;
  busy: boolean;
  onConfirm: (options?: { remember: boolean; reason: string }) => void;
  canRemember?: boolean;
  changes?: string[];
}) {
  const { t } = useTranslation('review');
  const [open, setOpen] = useState(false);
  const [remember, setRemember] = useState(false);
  const [reason, setReason] = useState('');
  return (
    <>
      <Button
        variant="danger"
        className="withdraw-change"
        disabled={busy}
        onClick={() => {
          setRemember(false);
          setReason('');
          setOpen(true);
        }}
      >
        {t('withdraw')}
      </Button>
      <Dialog open={open} onClose={() => setOpen(false)} title={t('withdraw')}>
        <div className="edit-form">
          <p>{t('withdrawConfirm', { title })}</p>
          {!!changes.length && (
            <ul>
              {changes.map((change, index) => (
                <li key={index}>{change}</li>
              ))}
            </ul>
          )}
          {canRemember && (
            <>
              <label>
                <input
                  type="checkbox"
                  checked={remember}
                  onChange={(event) => setRemember(event.target.checked)}
                />
                {t('rememberExclusion')}
              </label>
              {remember && (
                <>
                  <label>
                    {t('exclusionReason')}
                    <textarea
                      value={reason}
                      maxLength={1000}
                      onChange={(event) => setReason(event.target.value)}
                    />
                  </label>
                  <small>{t('exclusionPremises')}</small>
                </>
              )}
            </>
          )}
          <div className="edit-actions">
            <Button variant="secondary" onClick={() => setOpen(false)}>
              {t('keepProposal')}
            </Button>
            <Button
              variant="danger"
              disabled={busy || (remember && !reason.trim())}
              onClick={() => {
                onConfirm(remember ? { remember: true, reason: reason.trim() } : undefined);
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
