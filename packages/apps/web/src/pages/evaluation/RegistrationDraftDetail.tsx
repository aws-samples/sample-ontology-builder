import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { locale } from '../../i18n';
import { Button } from '../../components/Button';
import {
  registrationApi,
  type RegistrationDraft,
  type RegistrationSession,
} from '../../lib/evaluation-imports';
import type { ReferenceInput } from '../../lib/evaluations';
import { jobError } from '../../lib/jobs';
import { ReferenceEditor } from './ReferenceEditor';
import { newCheck } from './reference-form';

export function RegistrationDraftDetail({
  projectId,
  session,
  draft,
  busy,
  selected,
  onBack,
  onPick,
  onDiscuss,
  onSaved,
  onEditingChange,
}: {
  projectId: string;
  session: RegistrationSession;
  draft: RegistrationDraft;
  busy: boolean;
  selected: boolean;
  onBack: () => void;
  onPick: () => void;
  onDiscuss: () => void;
  onSaved: () => Promise<void>;
  onEditingChange: (editing: boolean) => void;
}) {
  const { t } = useTranslation('evaluation');
  const [editing, setEditing] = useState(false);
  const [editingRevision, setEditingRevision] = useState(draft.revision);
  const [editingSessionRevision, setEditingSessionRevision] = useState(session.revision);
  const [confirmed, setConfirmed] = useState(draft.sql_confirmed ?? false);
  const [notice, setNotice] = useState<string[]>([]);
  const source = useQuery({
    queryKey: ['registration-file', projectId, session.id, draft.source_file],
    queryFn: () => registrationApi.file(projectId, session.id, draft.source_file!),
    enabled: !!draft.source_file,
    staleTime: 300_000,
  });
  const save = async (reference: ReferenceInput) => {
    const updated = await registrationApi.edit(
      projectId,
      { ...session, revision: editingSessionRevision },
      { ...draft, revision: editingRevision },
      reference,
      confirmed,
    );
    setEditingRevision(updated.draft.revision);
    setEditingSessionRevision(updated.revision);
    setNotice(updated.draft.issues);
    await onSaved();
    if (updated.draft.ready) {
      setEditing(false);
      onEditingChange(false);
    }
  };
  return (
    <section className="registration-detail" aria-label={t('registration.detail')}>
      <button
        type="button"
        className="registration-back"
        onClick={() => {
          onEditingChange(false);
          onBack();
        }}
      >
        {t('registration.back')}
      </button>
      <h3 tabIndex={-1}>{draft.reference.title || draft.reference.question}</h3>
      <div className="registration-provenance">
        <span>{draft.reference.source_location || t('registration.fromChat')}</span>
        {source.data && (
          <a href={source.data.url} target="_blank" rel="noopener noreferrer">
            {t('registration.openSource')}
          </a>
        )}
      </div>
      {draft.reference.observed_outcome && draft.reference.observed_outcome !== 'unknown' && (
        <p className="field-hint">
          {t('registration.previousVerdict')} ·{' '}
          {t(`registration.observed.${draft.reference.observed_outcome}`)}
        </p>
      )}
      {draft.source_quote && (
        <details className="registration-source-quote">
          <summary>{t('registration.sourceExcerpt')}</summary>
          <pre tabIndex={0}>{draft.source_quote}</pre>
        </details>
      )}
      {(notice.length ? notice : draft.issues).length > 0 && (
        <div className="registration-questions">
          <strong>{t('registration.needs')}</strong>
          <ul>
            {(notice.length ? notice : draft.issues).map((q, i) => (
              <li key={i}>{jobError(q)}</li>
            ))}
          </ul>
        </div>
      )}
      {editing ? (
        <div className="registration-form">
          {!!draft.reference.observed_sql && (
            <label className="reference-checkbox">
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(e) => setConfirmed(e.target.checked)}
              />
              {t('registration.sqlConfirmed')}
            </label>
          )}
          <ReferenceEditor
            projectId={projectId}
            seed={{
              ...draft.reference,
              checks: draft.reference.checks?.length
                ? draft.reference.checks
                : [newCheck('status')],
            }}
            onDraftSave={save}
            disabled={busy}
            onCancel={() => {
              setEditing(false);
              onEditingChange(false);
            }}
            saveLabel={t('registration.saveDraft')}
          />
        </div>
      ) : (
        <>
          <p>{draft.reference.question}</p>
          <ul className="registration-expectations">
            {draft.reference.checks?.map((check, i) => (
              <li key={i}>
                <strong>{t(`types.${check.kind}`)}</strong>
                {check.kind === 'status' ? (
                  <span>{t(`answerStatus.${check.value as 'answered'}`)}</span>
                ) : check.value ? (
                  <pre tabIndex={0}>{check.value}</pre>
                ) : check.kind === 'latency' && check.maximum != null ? (
                  <span>{t('maximumLatency', { ms: check.maximum.toLocaleString(locale()) })}</span>
                ) : check.minimum != null && check.minimum === check.maximum ? (
                  <span>{t('exactResult', { value: check.minimum.toLocaleString(locale()) })}</span>
                ) : (
                  <span>
                    {check.minimum ?? '−∞'} ≤ {check.column || '…'} ≤ {check.maximum ?? '∞'}
                  </span>
                )}
              </li>
            ))}
          </ul>
          {draft.reference.observed_sql && (
            <details className="reference-observed">
              <summary>{t('observedSql')}</summary>
              <pre tabIndex={0}>{draft.reference.observed_sql}</pre>
            </details>
          )}
          <div className="evaluation-actions">
            {!draft.registered_case_id && (
              <Button
                variant="secondary"
                disabled={busy}
                onClick={() => {
                  setEditingRevision(draft.revision);
                  setEditingSessionRevision(session.revision);
                  setEditing(true);
                  onEditingChange(true);
                }}
              >
                {t('registration.edit')}
              </Button>
            )}
            <Button variant="secondary" disabled={busy} onClick={onDiscuss}>
              {t('registration.discuss')}
            </Button>
            {!draft.registered_case_id && (
              <Button
                disabled={busy || !draft.ready}
                onClick={() => {
                  onPick();
                  onBack();
                }}
              >
                {t(selected ? 'registration.unselect' : 'registration.select')}
              </Button>
            )}
          </div>
        </>
      )}
    </section>
  );
}
