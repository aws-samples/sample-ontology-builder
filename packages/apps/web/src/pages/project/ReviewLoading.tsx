import { LoaderMark } from '../../components/LoaderMark';
import './review-loading.css';

/** Initial loading holds the content area; refreshes leave the current content readable. */
export function ReviewLoading({ label, compact = false }: { label: string; compact?: boolean }) {
  return (
    <div className="review-loading" data-compact={compact || undefined} role="status">
      <div className="review-loading-message">
        <LoaderMark />
        <span>{label}</span>
      </div>
      {!compact && (
        <div className="review-loading-preview" aria-hidden="true">
          {[0, 1, 2].map((row) => (
            <div className="review-loading-row" key={row}>
              <span />
              <span />
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
