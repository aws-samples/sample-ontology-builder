import { useQuery } from '@tanstack/react-query';
import { Plus, X } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { keys } from '../../lib/query-keys';
import {
  collectionName,
  contextApi,
  type ContextCollection,
  type ContextTerm,
} from '../../lib/source-context';

export type EditableTerm = { id: string; value: ContextTerm };

function EvidencePicker({
  projectId,
  draftId,
  version,
  collections,
  selected,
  onChange,
  onClose,
}: {
  projectId: string;
  draftId: string;
  version: number;
  collections: string[];
  selected: string[];
  onChange: (values: string[]) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation('sourceContext');
  const [search, setSearch] = useState('');
  const [start, setStart] = useState(0);
  const fields = useQuery({
    queryKey: keys.contextBindings(projectId, draftId, version, start, 'proof', search),
    queryFn: () => contextApi.bindings(projectId, draftId, version, start, 'exact', search, true),
  });
  return (
    <Dialog open title={t('evidence')} onClose={onClose} wide className="context-evidence-picker">
      <p className="field-hint">{t('evidenceHint')}</p>
      <input
        type="search"
        aria-label={t('fieldSearch')}
        placeholder={t('fieldSearch')}
        value={search}
        onChange={(event) => {
          setSearch(event.target.value);
          setStart(0);
        }}
      />
      <ul className="context-proof-fields">
        {fields.data?.bindings
          .filter((binding) => collections.includes(binding.collection.id))
          .map((binding) => (
            <li key={binding.id}>
              <label>
                <input
                  type="checkbox"
                  checked={selected.includes(binding.id)}
                  onChange={(event) =>
                    onChange(
                      event.target.checked
                        ? [...selected, binding.id]
                        : selected.filter((id) => id !== binding.id),
                    )
                  }
                />
                <span>
                  <code>
                    {binding.targets.map((target) => `${target.table}.${target.column}`).join(', ')}
                  </code>
                  <small>{binding.claim.description}</small>
                </span>
              </label>
            </li>
          ))}
      </ul>
      {fields.isPending && <p role="status">{t('loading')}</p>}
      {fields.isError && (
        <p role="alert" className="form-error">
          {fields.error.message}
        </p>
      )}
      <div className="context-pager">
        <Button
          variant="ghost"
          disabled={!start}
          onClick={() => setStart(Math.max(0, start - 100))}
        >
          {t('previous')}
        </Button>
        <Button
          variant="ghost"
          disabled={fields.data?.next == null}
          onClick={() => setStart(fields.data!.next!)}
        >
          {t('next')}
        </Button>
        <Button variant="secondary" onClick={onClose}>
          {t('close')}
        </Button>
      </div>
    </Dialog>
  );
}

export function ContextTerms({
  projectId,
  draftId,
  version,
  collections,
  rows,
  onChange,
  onSave,
  disabled,
  dirty,
}: {
  projectId: string;
  draftId: string;
  version: number;
  collections: ContextCollection[];
  rows: EditableTerm[];
  onChange: (rows: EditableTerm[]) => void;
  onSave: () => void;
  disabled: boolean;
  dirty: boolean;
}) {
  const { t } = useTranslation('sourceContext');
  const [evidenceFor, setEvidenceFor] = useState<string | null>(null);
  const evidenceRow = rows.find((row) => row.id === evidenceFor);
  function update(id: string, values: Partial<ContextTerm>) {
    onChange(
      rows.map((row) => (row.id === id ? { ...row, value: { ...row.value, ...values } } : row)),
    );
  }
  return (
    <form
      className="context-terms"
      onSubmit={(event) => {
        event.preventDefault();
        onSave();
      }}
    >
      {!rows.length && <p className="field-hint">{t('noTerms')}</p>}
      {rows.map(({ id, value }) => (
        <article className="context-term" key={id}>
          <div className="context-term-title">
            <label className="field">
              {t('term')}
              <input
                required
                maxLength={200}
                value={value.term}
                disabled={disabled}
                onChange={(event) => update(id, { term: event.target.value })}
              />
            </label>
            <button
              type="button"
              className="context-icon-button"
              aria-label={t('removeTerm')}
              disabled={disabled}
              onClick={() => onChange(rows.filter((row) => row.id !== id))}
            >
              <X size={16} aria-hidden="true" />
            </button>
          </div>
          <label className="field">
            {t('meaning')}
            <textarea
              required
              rows={2}
              maxLength={4000}
              value={value.meaning}
              disabled={disabled}
              onChange={(event) => update(id, { meaning: event.target.value })}
            />
          </label>
          <div className="context-term-grid">
            <label className="field">
              {t('synonyms')}
              <input
                value={(value.synonyms ?? []).join(',')}
                disabled={disabled}
                onChange={(event) => update(id, { synonyms: event.target.value.split(',') })}
              />
            </label>
            <label className="field">
              {t('requirement')}
              <select
                value={value.requirement ?? 'definition'}
                disabled={disabled}
                onChange={(event) =>
                  update(id, {
                    requirement: event.target.value as ContextTerm['requirement'],
                    proof: 'unknown',
                    evidence_bindings: [],
                  })
                }
              >
                {(['definition', 'resource', 'definition_required', 'lifetime'] as const).map(
                  (kind) => (
                    <option value={kind} key={kind}>
                      {t(`requirements.${kind}`)}
                    </option>
                  ),
                )}
              </select>
            </label>
          </div>
          <div className="field">
            <span>{t('termCollection')}</span>
            <div className="context-collection-chips">
              {(value.collections ?? []).map((collection) => {
                const found = collections.find((c) => c.id === collection);
                return (
                  <span key={collection}>
                    {found ? collectionName(found) : collection}
                    <button
                      type="button"
                      className="context-icon-button"
                      disabled={disabled}
                      aria-label={t('removeFile', {
                        name: found ? collectionName(found) : collection,
                      })}
                      onClick={() =>
                        update(id, {
                          collections: (value.collections ?? []).filter((c) => c !== collection),
                          evidence_bindings: [],
                          proof: 'unknown',
                        })
                      }
                    >
                      <X size={13} aria-hidden="true" />
                    </button>
                  </span>
                );
              })}
            </div>
            <select
              value=""
              aria-label={t('addCollection')}
              disabled={disabled}
              onChange={(event) => {
                if (event.target.value)
                  update(id, { collections: [...(value.collections ?? []), event.target.value] });
              }}
            >
              <option value="">{t('addCollection')}</option>
              {collections
                .filter((c) => !value.collections?.includes(c.id))
                .map((c) => (
                  <option value={c.id} key={c.id}>
                    {collectionName(c)}
                  </option>
                ))}
            </select>
          </div>
          {value.requirement === 'lifetime' && (
            <div className="context-proof">
              <label className="field">
                {t('proof')}
                <select
                  value={value.proof ?? 'unknown'}
                  disabled={disabled}
                  onChange={(event) =>
                    update(id, { proof: event.target.value as ContextTerm['proof'] })
                  }
                >
                  {(['unknown', 'first_event', 'initial_state', 'complete_history'] as const).map(
                    (proof) => (
                      <option value={proof} key={proof}>
                        {t(`proofs.${proof}`)}
                      </option>
                    ),
                  )}
                </select>
              </label>
              <p className="field-hint">{t('proofHint')}</p>
              {value.proof !== 'unknown' && (
                <Button variant="secondary" disabled={disabled} onClick={() => setEvidenceFor(id)}>
                  {t('chooseEvidence', { count: value.evidence_bindings?.length ?? 0 })}
                </Button>
              )}
            </div>
          )}
          {value.citation && (
            <details className="context-citation">
              <summary>{t('evidence')}</summary>
              <blockquote>{value.citation.quote}</blockquote>
            </details>
          )}
        </article>
      ))}
      <div className="context-inline-actions">
        <Button
          variant="ghost"
          disabled={disabled}
          onClick={() =>
            onChange([
              ...rows,
              {
                id: crypto.randomUUID(),
                value: {
                  term: '',
                  meaning: '',
                  collections: [],
                  synonyms: [],
                  requirement: 'definition',
                  proof: 'unknown',
                  evidence_bindings: [],
                },
              },
            ])
          }
        >
          <Plus size={15} aria-hidden="true" />
          {t('addTerm')}
        </Button>
        <Button type="submit" variant="secondary" disabled={disabled || !dirty}>
          {t('saveTerms')}
        </Button>
      </div>
      {evidenceRow && (
        <EvidencePicker
          projectId={projectId}
          draftId={draftId}
          version={version}
          collections={evidenceRow.value.collections ?? []}
          selected={evidenceRow.value.evidence_bindings ?? []}
          onChange={(values) => update(evidenceRow.id, { evidence_bindings: values })}
          onClose={() => setEvidenceFor(null)}
        />
      )}
    </form>
  );
}
