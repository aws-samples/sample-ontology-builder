import { useTranslation } from 'react-i18next';
import type { ReferenceCase } from '../../lib/evaluations';
import { ReferenceHistory } from './ReferenceHistory';

export function ReferenceCaseList({
  projectId,
  items,
  canEdit,
  selected,
  onPick,
  onEdit,
  onArchive,
  busy,
}: {
  projectId: string;
  items: ReferenceCase[];
  canEdit: boolean;
  selected: ReadonlySet<string>;
  onPick: (case_: ReferenceCase) => void;
  onEdit: (case_: ReferenceCase) => void;
  onArchive: (case_: ReferenceCase) => void;
  busy: boolean;
}) {
  const { t } = useTranslation('evaluation');
  return (
    <ul className="reference-list">
      {items.map((c) => (
        <li key={c.id}>
          {canEdit && (
            <input
              type="checkbox"
              aria-label={t('select', { title: c.title })}
              checked={!c.archived && selected.has(c.id)}
              disabled={c.archived}
              onChange={() => onPick(c)}
            />
          )}
          <div>
            <strong>{c.title}</strong>
            {c.question !== c.title && <p>{c.question}</p>}
            <small>
              {c.suite === 'default' ? t('cases') : c.suite} ·{' '}
              {t(`source.${c.reference_source ?? 'business'}`)} ·{' '}
              {c.checks.map((v) => t(`types.${v.kind}`)).join(' · ')}
            </small>
            {(c.category || c.subcategory) && (
              <small>{[c.category, c.subcategory].filter(Boolean).join(' / ')}</small>
            )}
            <details className="reference-expectations">
              <summary>{t('checks')}</summary>
              <ul>
                {c.checks.map((check, i) => (
                  <li key={i}>
                    <strong>{t(`types.${check.kind}`)}</strong>
                    {check.value && <pre>{check.value}</pre>}
                    {(check.minimum != null || check.maximum != null) && (
                      <p>
                        {check.minimum ?? '−∞'} ≤ {check.column || '…'} ≤ {check.maximum ?? '∞'}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            </details>
            <ReferenceHistory
              projectId={projectId}
              reference={c}
              onRestore={canEdit ? (old) => onEdit({ ...old, revision: c.revision }) : undefined}
            />
          </div>
          {canEdit && (
            <div className="reference-row-actions">
              <button type="button" onClick={() => onEdit(c)}>
                {t('edit')}
              </button>
              <button type="button" disabled={busy} onClick={() => onArchive(c)}>
                {t(c.archived ? 'restore' : 'archive')}
              </button>
            </div>
          )}
        </li>
      ))}
    </ul>
  );
}
