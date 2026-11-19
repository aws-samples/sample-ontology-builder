import { useTranslation } from 'react-i18next';
import type { ReferenceCase } from '../../lib/evaluations';
import { ReferenceHistory } from './ReferenceHistory';

/** A case kept by confirming an answer (application/questions/verified_reference.py). */
function confirmedAnswer(c: ReferenceCase) {
  return (
    c.reference_source === 'existing_answer' &&
    c.observed_outcome === 'correct' &&
    Boolean(c.origin_question)
  );
}

export function ReferenceCaseList({
  projectId,
  items,
  canEdit,
  selected,
  onPick,
  onEdit,
  onArchive,
  busy,
  unpaired,
}: {
  projectId: string;
  items: ReferenceCase[];
  canEdit: boolean;
  selected: ReadonlySet<string>;
  onPick: (case_: ReferenceCase) => void;
  onEdit: (case_: ReferenceCase) => void;
  onArchive: (case_: ReferenceCase) => void;
  busy: boolean;
  /** The cases kept from a confirmed answer whose example was taken away. */
  unpaired?: ReadonlySet<string>;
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
              {t(
                `source.${confirmedAnswer(c) ? 'confirmed_answer' : (c.reference_source ?? 'business')}`,
              )}{' '}
              · {c.checks.map((v) => t(`types.${v.kind}`)).join(' · ')}
              {c.as_of && <> · {t('asOfDay', { day: c.as_of })}</>}
            </small>
            {unpaired?.has(c.id) && <small className="reference-unpaired">{t('unpaired')}</small>}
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
                    {check.minimum != null && check.minimum === check.maximum ? (
                      <p>
                        {check.column || '…'} = {check.minimum}
                        {check.tolerance ? ` ± ${check.tolerance}` : ''}
                      </p>
                    ) : (
                      (check.minimum != null || check.maximum != null) && (
                        <p>
                          {check.minimum ?? '−∞'} ≤ {check.column || '…'} ≤ {check.maximum ?? '∞'}
                        </p>
                      )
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
