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

/** One term in full: its word, meaning, other names, what to check and its data. */
function TermEditor({
  row: { id, value },
  collections,
  definitions,
  alternatives,
  disabled,
  update,
  remove,
  onEvidence,
}: {
  row: EditableTerm;
  collections: ContextCollection[];
  /** Each material's definition, where they differ. */
  definitions: string[];
  alternatives: ContextTerm[];
  disabled: boolean;
  update: (id: string, values: Partial<ContextTerm>) => void;
  remove: () => void;
  onEvidence: () => void;
}) {
  const { t } = useTranslation('sourceContext');
  return (
    <article className="context-term">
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
          onClick={remove}
        >
          <X size={16} aria-hidden="true" />
        </button>
      </div>
      {definitions.length > 1 && (
        <div
          className="context-options context-options-stacked"
          role="group"
          aria-label={t('pickDefinition', { term: value.term })}
        >
          <p className="field-hint">{t('pickDefinitionHint')}</p>
          {definitions.map((meaning, index) => (
            <button
              type="button"
              key={index}
              className="context-option"
              disabled={disabled}
              onClick={() => {
                const selected = alternatives.find((choice) => choice.meaning === meaning);
                update(
                  id,
                  selected
                    ? {
                        meaning,
                        collections: selected.collections,
                        synonyms: selected.synonyms,
                        citation: selected.citation,
                        citations: selected.citations ?? [],
                      }
                    : { meaning, collections: [], citation: null, citations: [] },
                );
              }}
            >
              <span className="context-option-name">{meaning}</span>
              <span className="context-evidence">{t('useDefinition')}</span>
            </button>
          ))}
        </div>
      )}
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
            <Button variant="secondary" disabled={disabled} onClick={onEvidence}>
              {t('chooseEvidence', { count: value.evidence_bindings?.length ?? 0 })}
            </Button>
          )}
        </div>
      )}
      {(value.citations?.length || value.citation) && (
        <details className="context-citation">
          <summary>{t('evidence')}</summary>
          {(value.citations?.length ? value.citations : value.citation ? [value.citation] : []).map(
            (citation, index) => (
              <blockquote key={index}>
                {citation.quote}
                <small>
                  {[citation.document_id, citation.sheet, citation.cell]
                    .filter(Boolean)
                    .join(' · ')}
                </small>
              </blockquote>
            ),
          )}
        </details>
      )}
    </article>
  );
}

/** A settled term in one line, opened to edit in place. */
function TermLine({
  row,
  collections,
  onEdit,
}: {
  row: EditableTerm;
  collections: ContextCollection[];
  onEdit: () => void;
}) {
  const { t } = useTranslation('sourceContext');
  const { value } = row;
  const named = (value.collections ?? []).map((id) => collections.find((c) => c.id === id));
  return (
    <li className="context-line context-term-line">
      <span className="context-term-word">
        <strong>{value.term || t('term')}</strong>
        {value.requirement !== 'definition' && (
          <span className="context-chip" data-tone="info">
            {t(`requirements.${value.requirement ?? 'definition'}`)}
          </span>
        )}
      </span>
      <span className="context-term-meaning" title={value.meaning}>
        {value.meaning}
      </span>
      <span className="context-line-meta">
        {named.map((collection, index) => (
          <span className="context-chip" key={index}>
            {collection ? collection.label || collection.name : value.collections?.[index]}
          </span>
        ))}
      </span>
      <Button
        variant="ghost"
        className="context-line-action"
        aria-label={t('editTerm', { term: value.term })}
        onClick={onEdit}
      >
        {t('change')}
      </Button>
    </li>
  );
}

/** The terms tab: the ones the person has to settle open, the rest one line each. */
export function ContextTerms({
  projectId,
  draftId,
  version,
  collections,
  rows,
  needsPerson,
  definitions,
  alternatives = {},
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
  needsPerson: (term: ContextTerm) => boolean;
  /** Terms two materials define differently: each one's definition, to keep one. */
  definitions: Record<string, string[]>;
  alternatives?: Record<string, ContextTerm[]>;
  onChange: (rows: EditableTerm[]) => void;
  onSave: () => void;
  disabled: boolean;
  dirty: boolean;
}) {
  const { t } = useTranslation('sourceContext');
  const [evidenceFor, setEvidenceFor] = useState<string | null>(null);
  const [editing, setEditing] = useState<Set<string>>(new Set());
  const evidenceRow = rows.find((row) => row.id === evidenceFor);
  function update(id: string, values: Partial<ContextTerm>) {
    // Settled by this change, it stays open where the person is working on it.
    if (!editing.has(id)) setEditing(new Set([...editing, id]));
    onChange(
      rows.map((row) => (row.id === id ? { ...row, value: { ...row.value, ...values } } : row)),
    );
  }
  // A term stays open once opened, and a new one is open: it has nothing to show yet.
  const opened = (row: EditableTerm) =>
    editing.has(row.id) || needsPerson(row.value) || !row.value.term;
  const open = rows.filter(opened);
  const settled = rows.filter((row) => !opened(row));
  const editor = (row: EditableTerm) => (
    <TermEditor
      key={row.id}
      row={row}
      collections={collections}
      definitions={
        (alternatives[row.value.term]?.length ?? 0) > 1
          ? alternatives[row.value.term].map((choice) => choice.meaning)
          : (definitions[row.value.term] ?? [])
      }
      alternatives={alternatives[row.value.term] ?? []}
      disabled={disabled}
      update={update}
      remove={() => onChange(rows.filter((other) => other.id !== row.id))}
      onEvidence={() => setEvidenceFor(row.id)}
    />
  );
  return (
    <form
      className="context-terms"
      onSubmit={(event) => {
        event.preventDefault();
        onSave();
      }}
    >
      {!rows.length && <p className="field-hint">{t('noTerms')}</p>}
      {!!open.length && (
        <section className="context-group" data-tone="warning" aria-labelledby="context-terms-open">
          <header>
            <span className="context-group-title" id="context-terms-open">
              {t(
                open.some((row) => needsPerson(row.value))
                  ? 'termGroups.open'
                  : 'termGroups.editing',
              )}
            </span>
            <span className="context-count">{open.length}</span>
          </header>
          {open.some((row) => needsPerson(row.value)) && (
            <p className="field-hint">{t('termGroups.openHint')}</p>
          )}
          {open.map(editor)}
        </section>
      )}
      {!!settled.length && (
        <section className="context-group" data-tone="success" aria-labelledby="context-terms">
          <header>
            <span className="context-group-title" id="context-terms">
              {t('termGroups.settled')}
            </span>
            <span className="context-count">{settled.length}</span>
          </header>
          <p className="field-hint">{t('termGroups.settledHint')}</p>
          <ul className="context-lines">
            {settled.map((row) => (
              <TermLine
                key={row.id}
                row={row}
                collections={collections}
                onEdit={() => setEditing(new Set([...editing, row.id]))}
              />
            ))}
          </ul>
        </section>
      )}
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
                  citations: [],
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
