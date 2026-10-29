import { useTranslation } from 'react-i18next';

export function DecisionInboxSkeleton() {
  const { t } = useTranslation('review');
  return (
    <div className="decision-inbox-workspace decision-inbox-skeleton" role="status">
      <span className="visually-hidden">{t('worklist.preparingList')}</span>
      <div className="decision-inbox-sidebar" aria-hidden="true">
        <div className="decision-list-heading">
          <span className="decision-skeleton-line" />
        </div>
        <div className="decision-skeleton-rows">
          {[0, 1, 2, 3, 4].map((n) => (
            <div className="decision-skeleton-row" key={n}>
              <span className="decision-skeleton-dot" />
              <div>
                <span className="decision-skeleton-line" />
                <span className="decision-skeleton-line short" />
              </div>
            </div>
          ))}
        </div>
      </div>
      <div className="decision-inbox-detail" aria-hidden="true">
        <div className="decision-inbox-detail-scroll">
          <span className="decision-skeleton-line short" />
          <span className="decision-skeleton-line title" />
          <div className="decision-skeleton-section">
            <span className="decision-skeleton-line" />
            <span className="decision-skeleton-line short" />
          </div>
          <div className="decision-skeleton-section">
            <span className="decision-skeleton-line" />
            <span className="decision-skeleton-line short" />
          </div>
        </div>
        <div className="decision-inbox-actionbar">
          <span className="decision-skeleton-line action" />
        </div>
      </div>
    </div>
  );
}
