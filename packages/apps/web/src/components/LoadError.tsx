import { AlertTriangle, RotateCcw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { ApiError } from '../lib/api';
import './ui.css';

/**
 * Whether a read failed only because what it reads is not there (404): the screen shows
 * that as empty. Anything else (a 500, a lost connection, a refusal) is a failure, and is
 * never shown as empty.
 */
export function isAbsent(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404;
}

/**
 * A read that failed, said as a failure: what the server said, and a way to try again.
 * Every list and view shows this instead of its empty state when its read failed.
 */
export function LoadError({
  error,
  onRetry,
  compact = false,
}: {
  error: unknown;
  onRetry?: () => void;
  compact?: boolean;
}) {
  const { t } = useTranslation();
  const said = error instanceof Error ? error.message : '';
  return (
    <div className="load-error" role="alert" data-compact={compact || undefined}>
      <AlertTriangle size={compact ? 14 : 18} aria-hidden="true" />
      <div className="load-error-text">
        <strong>{t('load.failed')}</strong>
        {said && <span>{said}</span>}
      </div>
      {onRetry && (
        <button type="button" className="load-error-retry" onClick={onRetry}>
          <RotateCcw size={13} aria-hidden="true" />
          {t('load.retry')}
        </button>
      )}
    </div>
  );
}
