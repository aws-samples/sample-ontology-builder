import { Fragment, useId, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { Question } from '../../lib/questions';
import type { EmptyResultItem } from './result-summary';
import './empty-results.css';

/** Empty results share a compact overview; each original card remains available on demand. */
export function EmptyResults({
  items,
  renderDetails,
  onTrace,
  onUntrace,
}: {
  items: EmptyResultItem[];
  renderDetails: (question: Question) => ReactNode;
  onTrace?: (question: Question) => void;
  onUntrace?: () => void;
}) {
  const { t } = useTranslation('project');
  const id = useId();
  const [opened, setOpened] = useState<string | null>(null);
  if (opened !== null && !items.some((item) => item.question.id === opened)) setOpened(null);
  if (!items.length) return null;
  const headingId = `${id}-heading`;
  const countId = `${id}-count`;
  const scopeId = `${id}-scope`;
  return (
    <section className="empty-results" aria-labelledby={headingId}>
      <header className="empty-results-heading">
        <h3 id={headingId}>{t('emptyResults.title')}</h3>
        <span id={countId}>{t('emptyResults.count', { count: items.length })}</span>
      </header>
      <p className="empty-results-scope" id={scopeId}>
        {t('emptyResults.scope')}
      </p>
      <table
        className="empty-results-table"
        aria-labelledby={`${headingId} ${countId}`}
        aria-describedby={scopeId}
      >
        <colgroup>
          <col className="empty-results-subject-column" />
          <col />
          <col className="empty-results-action-column" />
        </colgroup>
        <thead>
          <tr>
            <th scope="col">{t('emptyResults.subject')}</th>
            <th scope="col">{t('emptyResults.result')}</th>
            <th scope="col">{t('emptyResults.details')}</th>
          </tr>
        </thead>
        <tbody>
          {items.map(({ question, title }) => {
            const expanded = opened === question.id;
            const rowId = `${id}-${encodeURIComponent(question.id)}`;
            const subjectId = `${rowId}-subject`;
            const detailsId = `${rowId}-details`;
            const actionId = `${rowId}-action`;
            return (
              <Fragment key={question.id}>
                <tr
                  className="empty-results-row"
                  data-question-id={question.id}
                  tabIndex={-1}
                  onPointerEnter={() => onTrace?.(question)}
                  onPointerLeave={onUntrace}
                  onFocus={() => onTrace?.(question)}
                  onBlur={onUntrace}
                >
                  <th scope="row">
                    <span className="empty-results-subject" id={subjectId} title={title}>
                      {title}
                    </span>
                  </th>
                  <td className="empty-results-status">{t('emptyResults.status')}</td>
                  <td className="empty-results-action">
                    <button
                      type="button"
                      aria-expanded={expanded}
                      aria-controls={detailsId}
                      aria-labelledby={`${actionId} ${subjectId}`}
                      onClick={() => setOpened(expanded ? null : question.id)}
                    >
                      <span id={actionId}>
                        {t(expanded ? 'emptyResults.hideDetails' : 'emptyResults.details')}
                      </span>
                    </button>
                  </td>
                </tr>
                <tr className="empty-results-detail-row" hidden={!expanded}>
                  <td colSpan={3}>
                    <div id={detailsId} role="region" aria-labelledby={subjectId}>
                      {expanded ? renderDetails(question) : null}
                    </div>
                  </td>
                </tr>
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}
