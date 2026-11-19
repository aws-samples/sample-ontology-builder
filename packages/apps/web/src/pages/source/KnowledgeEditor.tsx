import { Check, Pencil, Plus } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import {
  tableTitle,
  decisionKey,
  type Change,
  type ConceptKnowledge,
  type MetricKnowledge,
  type TableKnowledge,
  type TermKnowledge,
} from '../../lib/knowledge';
import { useDraft } from './DraftContext';
import { ColumnsOfTable, EditButton, EditDialog, ExclusionPick, Field } from './edit-parts';
import { isQueued } from './knowledge-draft';
import {
  blankMetric,
  columnChanges,
  conceptAdd,
  conceptBind,
  conceptChanges,
  metricAdd,
  metricUpdate,
  newConceptCheck,
  tableUpdate,
  termAdd,
  termUpdate,
} from './knowledge-edits';
import { LanguageForms, useLanguageForms } from './LanguageForms';
import { MetricForm } from './MetricForm';

// Where the knowledge is edited: each opens its form, and what is saved goes into the
// draft (DraftContext) as the changes it means (knowledge-edits). The draft is reviewed
// and sent in DraftBar; change sets waiting for an editor are PendingChanges.

// The words a form of each kind holds (knowledge/forms.py FIELDS).
const TABLE_FIELDS: ('label' | 'description')[] = ['label', 'description'];
const WORD_FIELDS: ('label' | 'description' | 'synonyms')[] = ['label', 'description', 'synonyms'];

export function TableEdit({ table }: { table: TableKnowledge }) {
  const { t } = useTranslation('knowledge');
  const draft = useDraft();
  const [open, setOpen] = useState(false);
  const [label, setLabel] = useState(table.label);
  const [description, setDescription] = useState(table.description);
  const forms = useLanguageForms(table, 'table', table.id, TABLE_FIELDS);
  if (!draft) return null;
  return (
    <>
      <EditButton
        label={t('editor.editLabel', { name: tableTitle(table) })}
        onClick={() => setOpen(true)}
      />
      <EditDialog
        title={t('editor.tableTitle', { name: table.name })}
        open={open}
        onClose={() => setOpen(false)}
        onSave={() => {
          const own = tableUpdate(table, { label, description });
          if (Object.keys(own).length > 2) draft.add(own);
          forms.changes().forEach((change) => draft.add(change));
        }}
      >
        <Field label={t('editor.name')}>
          <input value={label} onChange={(e) => setLabel(e.target.value)} />
        </Field>
        <Field label={t('editor.description')}>
          <textarea rows={4} value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
        <LanguageForms item={table} forms={forms} fields={TABLE_FIELDS} />
      </EditDialog>
    </>
  );
}

export function ColumnEdit({ table, column }: { table: TableKnowledge; column: string }) {
  const { t } = useTranslation('knowledge');
  const draft = useDraft();
  const current = table.columns.find((c) => c.name === column)!;
  const [open, setOpen] = useState(false);
  const [label, setLabel] = useState(current.label);
  const [description, setDescription] = useState(current.description);
  const [synonyms, setSynonyms] = useState(current.synonyms.join(', '));
  const [exclusion, setExclusion] = useState(current.excludes_rows_when ?? '');
  const forms = useLanguageForms(current, 'column', `${table.id}.${column}`, WORD_FIELDS);
  if (!draft) return null;
  return (
    <>
      <button
        type="button"
        className="edit-inline"
        aria-label={t('editor.editLabel', { name: column })}
        onClick={() => setOpen(true)}
      >
        <Pencil size={12} aria-hidden="true" />
      </button>
      <EditDialog
        title={t('editor.columnTitle', { name: `${table.name}.${column}` })}
        open={open}
        onClose={() => setOpen(false)}
        onSave={() =>
          [
            ...columnChanges(table, column, { label, description, synonyms, exclusion }),
            ...forms.changes(),
          ].forEach((change) => draft.add(change))
        }
      >
        <Field label={t('editor.name')}>
          <input value={label} onChange={(e) => setLabel(e.target.value)} />
        </Field>
        <Field label={t('editor.description')}>
          <textarea rows={3} value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
        <Field label={t('editor.synonymsComma')}>
          <input value={synonyms} onChange={(e) => setSynonyms(e.target.value)} />
        </Field>
        <ExclusionPick
          column={column}
          values={current.values}
          value={exclusion}
          onChange={setExclusion}
        />
        <LanguageForms item={current} forms={forms} fields={WORD_FIELDS} />
      </EditDialog>
    </>
  );
}

export function MetricEdit({ metric, table }: { metric: MetricKnowledge; table: TableKnowledge }) {
  const { t } = useTranslation('knowledge');
  const draft = useDraft();
  const [open, setOpen] = useState(false);
  const forms = useLanguageForms(metric, 'metric', metric.id, WORD_FIELDS);
  if (!draft) return null;
  return (
    <>
      <button
        type="button"
        className="edit-inline"
        aria-label={t('editor.editLabel', { name: metric.label })}
        onClick={() => setOpen(true)}
      >
        <Pencil size={12} aria-hidden="true" />
      </button>
      {open && (
        <MetricForm
          title={t('editor.metricTitle', { label: metric.label })}
          table={table}
          initial={metric}
          open={open}
          onClose={() => setOpen(false)}
          danger={{
            label: t('editor.removeMetric'),
            onClick: () => draft.add({ kind: 'metric.remove', metric: metric.id }),
          }}
          onSave={(edited) => {
            draft.add(metricUpdate(metric.id, edited));
            forms.changes().forEach((change) => draft.add(change));
          }}
          extra={<LanguageForms item={metric} forms={forms} fields={WORD_FIELDS} />}
        />
      )}
    </>
  );
}

export function MetricAddButton({ table }: { table: TableKnowledge }) {
  const { t } = useTranslation('knowledge');
  const draft = useDraft();
  const [open, setOpen] = useState(false);
  if (!draft) return null;
  return (
    <>
      <button type="button" className="edit-button" onClick={() => setOpen(true)}>
        <Plus size={13} aria-hidden="true" />
        {t('editor.addMetric')}
      </button>
      {open && (
        <MetricForm
          title={t('editor.addMetricTitle', { table: tableTitle(table) })}
          table={table}
          initial={blankMetric(table)}
          open={open}
          onClose={() => setOpen(false)}
          onSave={(metric) => draft.add(metricAdd(table, metric, Date.now()))}
        />
      )}
    </>
  );
}

/**
 * A word of the project's own added by a person: what it means, the other words for it,
 * and, if it names some rows, the table, column and values it points at. It goes into
 * the draft, reviewed with its impact before it applies, as every edit does.
 */
export function TermAddButton({
  tables,
  taken,
}: {
  tables: TableKnowledge[];
  /** The words the knowledge holds already (an added word replaces one of the same). */
  taken: string[];
}) {
  const { t } = useTranslation('knowledge');
  const draft = useDraft();
  const [open, setOpen] = useState(false);
  const [term, setTerm] = useState('');
  const [meaning, setMeaning] = useState('');
  const [synonyms, setSynonyms] = useState('');
  const [table, setTable] = useState('');
  const [column, setColumn] = useState('');
  const [values, setValues] = useState('');
  if (!draft) return null;
  const chosen = tables.find((x) => x.id === table);
  const replaces = taken.some((w) => w.toLowerCase() === term.trim().toLowerCase());
  const reset = () => {
    setTerm('');
    setMeaning('');
    setSynonyms('');
    setTable('');
    setColumn('');
    setValues('');
  };
  return (
    <>
      <button type="button" className="edit-button" onClick={() => setOpen(true)}>
        <Plus size={13} aria-hidden="true" />
        {t('editor.addTerm')}
      </button>
      <EditDialog
        title={t('editor.addTermTitle')}
        open={open}
        ready={Boolean(term.trim() && meaning.trim())}
        onClose={() => {
          setOpen(false);
          reset();
        }}
        onSave={() => {
          if (!term.trim() || !meaning.trim()) return;
          draft.add(termAdd({ term, meaning, synonyms }, { table, column, values }, new Date()));
          reset();
        }}
      >
        <Field label={t('editor.termWord')}>
          <input
            value={term}
            required
            placeholder={t('editor.termWordPlaceholder')}
            onChange={(e) => setTerm(e.target.value)}
          />
        </Field>
        {replaces && <p className="field-hint">{t('editor.termReplaces')}</p>}
        <Field label={t('editor.meaning')}>
          <textarea
            rows={3}
            value={meaning}
            required
            placeholder={t('editor.termMeaningPlaceholder')}
            onChange={(e) => setMeaning(e.target.value)}
          />
        </Field>
        <Field label={t('editor.otherWords')}>
          <input value={synonyms} onChange={(e) => setSynonyms(e.target.value)} />
        </Field>
        <p className="field-hint">{t('editor.termRefersHint')}</p>
        <Field label={t('editor.table')}>
          <select
            value={table}
            onChange={(e) => {
              setTable(e.target.value);
              setColumn('');
              setValues('');
            }}
          >
            <option value="">{t('editor.none')}</option>
            {tables.map((x) => (
              <option key={x.id} value={x.id}>
                {tableTitle(x)}
              </option>
            ))}
          </select>
        </Field>
        {chosen && (
          <Field label={t('editor.termColumn')}>
            <select value={column} onChange={(e) => setColumn(e.target.value)}>
              <option value="">{t('editor.none')}</option>
              {chosen.columns.map((c) => (
                <option key={c.name} value={c.name}>
                  {c.label || c.name}
                </option>
              ))}
            </select>
          </Field>
        )}
        {chosen && column && (
          <Field label={t('editor.termValues')}>
            <input
              value={values}
              placeholder={t('editor.termValuesPlaceholder')}
              onChange={(e) => setValues(e.target.value)}
            />
          </Field>
        )}
      </EditDialog>
    </>
  );
}

export function TermEdit({ term }: { term: TermKnowledge }) {
  const { t } = useTranslation('knowledge');
  const draft = useDraft();
  const [open, setOpen] = useState(false);
  const [meaning, setMeaning] = useState(term.meaning);
  const [synonyms, setSynonyms] = useState(term.synonyms.join(', '));
  const forms = useLanguageForms(
    { label: term.term, description: term.meaning, synonyms: term.synonyms, i18n: term.i18n },
    'term',
    term.term,
    WORD_FIELDS,
  );
  if (!draft) return null;
  return (
    <>
      <button
        type="button"
        className="edit-inline"
        aria-label={t('editor.editLabel', { name: term.term })}
        onClick={() => setOpen(true)}
      >
        <Pencil size={12} aria-hidden="true" />
      </button>
      <EditDialog
        title={t('editor.termTitle', { term: term.term })}
        open={open}
        onClose={() => setOpen(false)}
        danger={{
          label: t('editor.removeTerm'),
          onClick: () => draft.add({ kind: 'term.remove', term: term.term }),
        }}
        onSave={() => {
          draft.add(termUpdate(term, { meaning, synonyms }));
          forms.changes().forEach((change) => draft.add(change));
        }}
      >
        <Field label={t('editor.meaning')}>
          <textarea rows={3} value={meaning} onChange={(e) => setMeaning(e.target.value)} />
        </Field>
        <Field label={t('editor.otherWords')}>
          <input value={synonyms} onChange={(e) => setSynonyms(e.target.value)} />
        </Field>
        <LanguageForms item={term} forms={forms} fields={WORD_FIELDS} meaning />
      </EditDialog>
    </>
  );
}

/** A concept's name, other names, or that it is the same thing as another concept. */
export function ConceptEdit({
  concept,
  concepts,
}: {
  concept: ConceptKnowledge;
  concepts: ConceptKnowledge[];
}) {
  const draft = useDraft();
  const [open, setOpen] = useState(false);
  const [label, setLabel] = useState(concept.label);
  const [synonyms, setSynonyms] = useState(concept.synonyms.join(', '));
  const [into, setInto] = useState('');
  const { t } = useTranslation('knowledge');
  const forms = useLanguageForms(concept, 'concept', concept.name, WORD_FIELDS);
  if (!draft) return null;
  return (
    <>
      <EditButton
        label={t('editor.editLabel', { name: concept.label })}
        onClick={() => setOpen(true)}
      />
      <EditDialog
        title={t('editor.conceptTitle', { name: concept.name })}
        open={open}
        onClose={() => setOpen(false)}
        danger={{
          label: t('editor.removeConcept'),
          onClick: () => draft.add({ kind: 'concept.remove', concept: concept.name }),
        }}
        onSave={() =>
          [...conceptChanges(concept, { label, synonyms, into }), ...forms.changes()].forEach(
            (change) => draft.add(change),
          )
        }
      >
        <Field label={t('editor.name')}>
          <input value={label} onChange={(e) => setLabel(e.target.value)} />
        </Field>
        <Field label={t('editor.otherWords')}>
          <input value={synonyms} onChange={(e) => setSynonyms(e.target.value)} />
        </Field>
        <Field label={t('editor.mergeInto')}>
          <select value={into} onChange={(e) => setInto(e.target.value)}>
            <option value="">{t('editor.dontMerge')}</option>
            {concepts
              .filter((c) => c.name !== concept.name)
              .map((c) => (
                <option key={c.name} value={c.name}>
                  {t('editor.mergeIntoOption', { label: c.label, name: c.name })}
                </option>
              ))}
          </select>
        </Field>
        <LanguageForms item={concept} forms={forms} fields={WORD_FIELDS} />
      </EditDialog>
    </>
  );
}

/** "These columns point at a 유저": ties a table's columns to the concept. */
export function ConceptBindButton({
  concept,
  tables,
}: {
  concept: ConceptKnowledge;
  tables: TableKnowledge[];
}) {
  const draft = useDraft();
  const [open, setOpen] = useState(false);
  const [table, setTable] = useState('');
  const [columns, setColumns] = useState<string[]>([]);
  const { t } = useTranslation('knowledge');
  if (!draft) return null;
  return (
    <>
      <button type="button" className="edit-button" onClick={() => setOpen(true)}>
        <Plus size={13} aria-hidden="true" />
        {t('editor.bindColumns')}
      </button>
      <EditDialog
        title={t('editor.bindTitle', { concept: concept.label })}
        open={open}
        onClose={() => setOpen(false)}
        onSave={() =>
          conceptBind(concept.name, table, columns).forEach((change) => draft.add(change))
        }
      >
        <p className="edit-note">{t('editor.bindNote', { concept: concept.label })}</p>
        <ColumnsOfTable
          tables={tables}
          table={table}
          columns={columns}
          keySize={concept.key_size}
          onTable={setTable}
          onColumns={setColumns}
        />
      </EditDialog>
    </>
  );
}

/** A concept the analysis did not find, with the first columns that name it. */
export function ConceptAddButton({
  concepts,
  tables,
}: {
  concepts: ConceptKnowledge[];
  tables: TableKnowledge[];
}) {
  const draft = useDraft();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState('');
  const [label, setLabel] = useState('');
  const [synonyms, setSynonyms] = useState('');
  const [table, setTable] = useState('');
  const [columns, setColumns] = useState<string[]>([]);
  const { t } = useTranslation('knowledge');
  if (!draft) return null;
  const { taken, valid } = newConceptCheck(name, label, concepts);
  return (
    <>
      <button type="button" className="edit-button" onClick={() => setOpen(true)}>
        <Plus size={13} aria-hidden="true" />
        {t('editor.addConcept')}
      </button>
      <EditDialog
        title={t('editor.addConcept')}
        open={open}
        onClose={() => setOpen(false)}
        onSave={() => {
          if (!valid) return;
          conceptAdd({ name, label, synonyms, table, columns }).forEach((change) =>
            draft.add(change),
          );
        }}
      >
        <Field label={t('editor.name')}>
          <input
            value={label}
            placeholder={t('editor.conceptNamePlaceholder')}
            onChange={(e) => setLabel(e.target.value)}
          />
        </Field>
        <Field label={t('editor.identifier')}>
          <input
            value={name}
            placeholder={t('editor.identifierPlaceholder')}
            aria-invalid={Boolean(name) && !valid}
            onChange={(e) => setName(e.target.value.trim())}
          />
        </Field>
        {taken && <p className="form-error">{t('editor.conceptTaken')}</p>}
        <Field label={t('editor.otherWords')}>
          <input value={synonyms} onChange={(e) => setSynonyms(e.target.value)} />
        </Field>
        <ColumnsOfTable
          tables={tables}
          table={table}
          columns={columns}
          keySize={1}
          onTable={setTable}
          onColumns={setColumns}
        />
      </EditDialog>
    </>
  );
}

/** Add one change to the draft with a button: accept, reject, remove. */
export function DraftButton({
  change,
  children,
  tone,
  fingerprint,
  onDecided,
  disabled = false,
}: {
  change: Change;
  children: ReactNode;
  tone?: 'accept' | 'reject';
  fingerprint?: string;
  onDecided?: () => void;
  disabled?: boolean;
}) {
  const { t } = useTranslation('knowledge');
  const draft = useDraft();
  if (!draft) return null;
  const queued =
    isQueued(draft.changes, change) &&
    (!fingerprint || draft.fingerprints?.[decisionKey(change) ?? ''] === fingerprint);
  return (
    <button
      type="button"
      className={`draft-button${tone ? ` ${tone}` : ''}`}
      disabled={queued || disabled}
      onClick={() => {
        draft.add(change, fingerprint);
        onDecided?.();
      }}
    >
      {queued ? <Check size={13} aria-hidden="true" /> : null}
      {queued ? t('editor.queued') : children}
    </button>
  );
}
