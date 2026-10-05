import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Pencil, Plus, Trash2, X } from 'lucide-react';
import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { ImpactView } from './ImpactView';
import { locale } from '../../i18n';
import {
  AGGREGATION,
  describeChange,
  knowledgeApi,
  tableTitle,
  type Change,
  type ConceptKnowledge,
  type Impact,
  type KnowledgeSnapshot,
  type MetricFilter,
  type MetricKnowledge,
  type TableKnowledge,
  type TermKnowledge,
} from '../../lib/knowledge';
import { keys } from '../../lib/query-keys';
import { ApiError } from '../../lib/api';

/**
 * Edits gather in a draft while one looks around the knowledge; nothing changes until
 * the draft is reviewed and applied (an editor) or sent as a proposal (a viewer).
 */
type Draft = {
  changes: Change[];
  canApply: boolean;
  /** The knowledge version the draft was begun on; null before it has a change. */
  base: number | null;
  /** Records the version the draft is begun on (once, with its first change). */
  begin: (version: number) => void;
  add: (change: Change) => void;
  remove: (index: number) => void;
  clear: () => void;
};

const DraftContext = createContext<Draft | null>(null);

export function useDraft(): Draft | null {
  return useContext(DraftContext);
}

const draftKey = (projectId: string) => `knoria:draft:${projectId}`;

type Saved = { base: number | null; changes: Change[] };

/**
 * The draft kept for a project, with the version it was begun on. A draft kept before the
 * version was kept (a bare list) has no known base: it is shown as begun on another
 * version, so it is looked at again before it is applied.
 */
function savedDraft(projectId: string): Saved {
  try {
    const saved = JSON.parse(localStorage.getItem(draftKey(projectId)) ?? 'null');
    if (Array.isArray(saved)) return { base: -1, changes: saved };
    if (saved && Array.isArray(saved.changes))
      return { base: saved.base ?? null, changes: saved.changes };
  } catch {
    // An unreadable draft is none.
  }
  return { base: null, changes: [] };
}

/**
 * The draft outlives the window: closing the knowledge view, or reloading the page,
 * keeps what one gathered until it is applied, sent or cleared.
 */
export function DraftProvider({
  projectId,
  canApply,
  children,
}: {
  projectId: string;
  canApply: boolean;
  children: ReactNode;
}) {
  const [draft, setDraft] = useState<Saved>(() => savedDraft(projectId));
  const { changes, base } = draft;
  useEffect(() => {
    if (changes.length)
      localStorage.setItem(draftKey(projectId), JSON.stringify({ base, changes }));
    else localStorage.removeItem(draftKey(projectId));
  }, [projectId, changes, base]);
  return (
    <DraftContext.Provider
      value={{
        changes,
        canApply,
        base,
        begin: (version) => setDraft((d) => (d.base === null ? { ...d, base: version } : d)),
        add: (change) => setDraft((d) => ({ ...d, changes: [...d.changes, change] })),
        remove: (index) =>
          setDraft((d) => {
            const left = d.changes.filter((_, i) => i !== index);
            return left.length ? { ...d, changes: left } : { base: null, changes: [] };
          }),
        clear: () => setDraft({ base: null, changes: [] }),
      }}
    >
      {children}
    </DraftContext.Provider>
  );
}

const words = (text: string) =>
  text
    .split(',')
    .map((w) => w.trim())
    .filter(Boolean);

function EditButton({ label, onClick }: { label: string; onClick: () => void }) {
  const { t } = useTranslation('knowledge');
  return (
    <button type="button" className="edit-button" aria-label={label} onClick={onClick}>
      <Pencil size={13} aria-hidden="true" />
      {t('editor.edit')}
    </button>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="edit-field">
      <span>{label}</span>
      {children}
    </label>
  );
}

function EditDialog({
  title,
  open,
  onClose,
  onSave,
  danger,
  children,
}: {
  title: string;
  open: boolean;
  onClose: () => void;
  onSave: () => void;
  danger?: { label: string; onClick: () => void };
  children: ReactNode;
}) {
  const { t } = useTranslation('knowledge');
  return (
    <Dialog open={open} title={title} onClose={onClose} className="edit-dialog">
      <form
        className="edit-form"
        onSubmit={(event) => {
          event.preventDefault();
          onSave();
          onClose();
        }}
      >
        {children}
        <div className="edit-actions">
          {danger && (
            <button
              type="button"
              className="edit-danger"
              onClick={() => {
                danger.onClick();
                onClose();
              }}
            >
              <Trash2 size={14} aria-hidden="true" />
              {danger.label}
            </button>
          )}
          <Button variant="secondary" type="button" onClick={onClose}>
            {t('editor.cancel')}
          </Button>
          <Button type="submit">{t('editor.addToDraft')}</Button>
        </div>
      </form>
    </Dialog>
  );
}

export function TableEdit({ table }: { table: TableKnowledge }) {
  const { t } = useTranslation('knowledge');
  const draft = useDraft();
  const [open, setOpen] = useState(false);
  const [label, setLabel] = useState(table.label);
  const [description, setDescription] = useState(table.description);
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
        onSave={() =>
          draft.add({
            kind: 'table.update',
            table: table.id,
            ...(label !== table.label && { label }),
            ...(description !== table.description && { description }),
          })
        }
      >
        <Field label={t('editor.name')}>
          <input value={label} onChange={(e) => setLabel(e.target.value)} />
        </Field>
        <Field label={t('editor.description')}>
          <textarea rows={4} value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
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
        onSave={() => {
          const synonymList = words(synonyms);
          const changed =
            label !== current.label ||
            description !== current.description ||
            synonymList.join() !== current.synonyms.join();
          if (changed) {
            draft.add({
              kind: 'column.update',
              table: table.id,
              column,
              ...(label !== current.label && { label }),
              ...(description !== current.description && { description }),
              ...(synonymList.join() !== current.synonyms.join() && { synonyms: synonymList }),
            });
          }
          if ((exclusion || null) !== (current.excludes_rows_when ?? null)) {
            draft.add({ kind: 'exclusion.set', table: table.id, column, value: exclusion || null });
          }
        }}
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
      </EditDialog>
    </>
  );
}

/**
 * Which value, if any, leaves its rows out of every count: switched on, then picked from
 * the values the analysis saw in the column (a typed "y" is not the column's "Y"). Only a
 * column of no values seen is written by hand, and it says why.
 */
function ExclusionPick({
  column,
  values,
  value,
  onChange,
}: {
  column: string;
  values: string[];
  value: string;
  onChange: (value: string) => void;
}) {
  const { t } = useTranslation('knowledge');
  const [on, setOn] = useState(value !== '');
  // A value set before, by hand, that the analysis has not seen: still one to pick.
  const known = value && !values.includes(value) ? [value, ...values] : values;
  const id = `exclude-${column}`;
  return (
    <div className="edit-field exclusion-pick">
      <label className="exclusion-switch">
        <input
          type="checkbox"
          role="switch"
          checked={on}
          onChange={(e) => {
            setOn(e.target.checked);
            if (!e.target.checked) onChange('');
          }}
        />
        <span>{t('editor.excludeRowsWith')}</span>
      </label>
      {on &&
        (known.length ? (
          <fieldset className="exclusion-values" aria-describedby={`${id}-hint`}>
            <legend>{t('editor.excludePick')}</legend>
            {known.map((v) => (
              <label key={v} className="exclusion-value" data-picked={v === value || undefined}>
                <input
                  type="radio"
                  name={id}
                  value={v}
                  checked={v === value}
                  onChange={() => onChange(v)}
                />
                <code>{v}</code>
              </label>
            ))}
            <small id={`${id}-hint`}>
              {value ? t('editor.excludePicked', { value }) : t('editor.excludePickFirst')}
            </small>
          </fieldset>
        ) : (
          <div className="exclusion-typed">
            <small>{t('editor.excludeNoValues')}</small>
            <input
              aria-label={t('editor.excludeTyped')}
              placeholder={t('editor.excludeTyped')}
              value={value}
              onChange={(e) => onChange(e.target.value)}
            />
          </div>
        ))}
    </div>
  );
}

const AGGREGATIONS: MetricKnowledge['aggregation'][] = [
  'sum',
  'count',
  'count_distinct',
  'avg',
  'min',
  'max',
];
const OPS = ['=', '!=', 'in', 'not in', '>', '>=', '<', '<='];

function MetricForm({
  table,
  initial,
  onSave,
  open,
  onClose,
  title,
  danger,
}: {
  table: TableKnowledge;
  initial: Pick<
    MetricKnowledge,
    | 'label'
    | 'description'
    | 'synonyms'
    | 'aggregation'
    | 'target_column'
    | 'filters'
    | 'time_column'
  >;
  onSave: (metric: typeof initial) => void;
  open: boolean;
  onClose: () => void;
  title: string;
  danger?: { label: string; onClick: () => void };
}) {
  const { t } = useTranslation('knowledge');
  const [label, setLabel] = useState(initial.label);
  const [description, setDescription] = useState(initial.description);
  const [synonyms, setSynonyms] = useState(initial.synonyms.join(', '));
  const [aggregation, setAggregation] = useState(initial.aggregation);
  const [target, setTarget] = useState(initial.target_column ?? '');
  const [time, setTime] = useState(initial.time_column ?? '');
  const [filters, setFilters] = useState<MetricFilter[]>(initial.filters);
  const columns = table.columns;
  return (
    <EditDialog
      title={title}
      open={open}
      onClose={onClose}
      danger={danger}
      onSave={() =>
        onSave({
          label,
          description,
          synonyms: words(synonyms),
          aggregation,
          target_column: target || null,
          filters,
          time_column: time || null,
        })
      }
    >
      <Field label={t('editor.name')}>
        <input required value={label} onChange={(e) => setLabel(e.target.value)} />
      </Field>
      <div className="edit-row">
        <Field label={t('editor.aggregation')}>
          <select
            value={aggregation}
            onChange={(e) => setAggregation(e.target.value as MetricKnowledge['aggregation'])}
          >
            {AGGREGATIONS.map((value) => (
              <option key={value} value={value}>
                {AGGREGATION[value]}
              </option>
            ))}
          </select>
        </Field>
        <Field label={t('editor.targetColumn')}>
          <select value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="">{t('editor.rowCountOption')}</option>
            {columns.map((c) => (
              <option key={c.name} value={c.name}>
                {c.label ? `${c.label} · ${c.name}` : c.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label={t('editor.timeColumn')}>
          <select value={time} onChange={(e) => setTime(e.target.value)}>
            <option value="">{t('editor.none')}</option>
            {columns
              .filter((c) => c.role === 'time')
              .map((c) => (
                <option key={c.name} value={c.name}>
                  {c.label ? `${c.label} · ${c.name}` : c.name}
                </option>
              ))}
          </select>
        </Field>
      </div>
      <fieldset className="edit-filters">
        <legend>{t('editor.conditions')}</legend>
        {filters.map((filter, index) => (
          <div key={index} className="edit-filter">
            <select
              aria-label={t('editor.conditionColumn')}
              value={filter.column}
              onChange={(e) =>
                setFilters((all) =>
                  all.map((f, i) => (i === index ? { ...f, column: e.target.value } : f)),
                )
              }
            >
              {columns.map((c) => (
                <option key={c.name} value={c.name}>
                  {c.name}
                </option>
              ))}
            </select>
            <select
              aria-label={t('editor.operator')}
              value={filter.op}
              onChange={(e) =>
                setFilters((all) =>
                  all.map((f, i) => (i === index ? { ...f, op: e.target.value } : f)),
                )
              }
            >
              {OPS.map((op) => (
                <option key={op}>{op}</option>
              ))}
            </select>
            <input
              aria-label={t('editor.value')}
              value={Array.isArray(filter.value) ? filter.value.join(', ') : filter.value}
              onChange={(e) =>
                setFilters((all) =>
                  all.map((f, i) =>
                    i === index
                      ? {
                          ...f,
                          value: f.op.includes('in') ? words(e.target.value) : e.target.value,
                        }
                      : f,
                  ),
                )
              }
            />
            <button
              type="button"
              aria-label={t('editor.removeCondition')}
              onClick={() => setFilters((all) => all.filter((_, i) => i !== index))}
            >
              <X size={14} aria-hidden="true" />
            </button>
          </div>
        ))}
        <button
          type="button"
          className="edit-add"
          onClick={() =>
            setFilters((all) => [...all, { column: columns[0]?.name ?? '', op: '=', value: '' }])
          }
        >
          <Plus size={13} aria-hidden="true" />
          {t('editor.addCondition')}
        </button>
      </fieldset>
      <Field label={t('editor.synonymsComma')}>
        <input value={synonyms} onChange={(e) => setSynonyms(e.target.value)} />
      </Field>
      <Field label={t('editor.description')}>
        <textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
      </Field>
    </EditDialog>
  );
}

export function MetricEdit({ metric, table }: { metric: MetricKnowledge; table: TableKnowledge }) {
  const { t } = useTranslation('knowledge');
  const draft = useDraft();
  const [open, setOpen] = useState(false);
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
          onSave={(edited) =>
            draft.add({
              kind: 'metric.update',
              metric: metric.id,
              label: edited.label,
              description: edited.description,
              synonyms: edited.synonyms,
              aggregation: edited.aggregation,
              filters: edited.filters,
              ...(edited.target_column
                ? { target_column: edited.target_column }
                : { clear_target: true }),
              ...(edited.time_column ? { time_column: edited.time_column } : { clear_time: true }),
            })
          }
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
          initial={{
            label: '',
            description: '',
            synonyms: [],
            aggregation: 'count',
            target_column: null,
            filters: [],
            time_column: table.columns.find((c) => c.role === 'time')?.name ?? null,
          }}
          open={open}
          onClose={() => setOpen(false)}
          onSave={(metric) =>
            draft.add({
              kind: 'metric.add',
              table: table.id,
              name: `user_${Date.now().toString(36)}`,
              definition: metric,
            })
          }
        />
      )}
    </>
  );
}

export function TermEdit({ term }: { term: TermKnowledge }) {
  const { t } = useTranslation('knowledge');
  const draft = useDraft();
  const [open, setOpen] = useState(false);
  const [meaning, setMeaning] = useState(term.meaning);
  const [synonyms, setSynonyms] = useState(term.synonyms.join(', '));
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
        onSave={() =>
          draft.add({
            kind: 'term.update',
            term: term.term,
            meaning,
            synonyms: words(synonyms),
          })
        }
      >
        <Field label={t('editor.meaning')}>
          <textarea rows={3} value={meaning} onChange={(e) => setMeaning(e.target.value)} />
        </Field>
        <Field label={t('editor.otherWords')}>
          <input value={synonyms} onChange={(e) => setSynonyms(e.target.value)} />
        </Field>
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
        onSave={() => {
          const named = words(synonyms);
          if (label !== concept.label || named.join() !== concept.synonyms.join()) {
            draft.add({
              kind: 'concept.update',
              concept: concept.name,
              ...(label !== concept.label && { label }),
              synonyms: named,
            });
          }
          if (into) draft.add({ kind: 'concept.merge', concept: concept.name, into });
        }}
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
      </EditDialog>
    </>
  );
}

/** Choose a table and the columns that, together, name one instance of the concept. */
function ColumnsOfTable({
  tables,
  table,
  columns,
  keySize,
  onTable,
  onColumns,
}: {
  tables: TableKnowledge[];
  table: string;
  columns: string[];
  keySize: number;
  onTable: (table: string) => void;
  onColumns: (columns: string[]) => void;
}) {
  const { t } = useTranslation('knowledge');
  const chosen = tables.find((t) => t.id === table);
  return (
    <>
      <Field label={t('editor.table')}>
        <select
          value={table}
          onChange={(e) => {
            onTable(e.target.value);
            onColumns([]);
          }}
        >
          <option value="">{t('editor.chooseTable')}</option>
          {tables.map((each) => (
            <option key={each.id} value={each.id}>
              {tableTitle(each)} ({each.name})
            </option>
          ))}
        </select>
      </Field>
      {chosen && (
        <fieldset className="edit-columns">
          <legend>
            {keySize > 1 ? t('editor.columnsTogether', { count: keySize }) : t('editor.columns')}
          </legend>
          {chosen.columns.map((c) => (
            <label key={c.name}>
              <input
                type="checkbox"
                checked={columns.includes(c.name)}
                onChange={() =>
                  onColumns(
                    columns.includes(c.name)
                      ? columns.filter((n) => n !== c.name)
                      : [...columns, c.name],
                  )
                }
              />
              {c.label || c.name} <code>{c.name}</code>
            </label>
          ))}
        </fieldset>
      )}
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
        onSave={() => {
          if (table && columns.length) {
            draft.add({ kind: 'concept.bind', concept: concept.name, table, columns });
          }
        }}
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
  const taken = concepts.some((c) => c.name === name);
  const valid = /^[a-z][a-z0-9_]{1,62}$/.test(name) && !taken && label.trim() !== '';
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
          draft.add({ kind: 'concept.add', name, label: label.trim(), synonyms: words(synonyms) });
          if (table && columns.length) {
            draft.add({ kind: 'concept.bind', concept: name, table, columns });
          }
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
}: {
  change: Change;
  children: ReactNode;
  tone?: 'accept' | 'reject';
}) {
  const { t } = useTranslation('knowledge');
  const draft = useDraft();
  if (!draft) return null;
  const queued = draft.changes.some((c) => JSON.stringify(c) === JSON.stringify(change));
  return (
    <button
      type="button"
      className={`draft-button${tone ? ` ${tone}` : ''}`}
      disabled={queued}
      onClick={() => draft.add(change)}
    >
      {queued ? <Check size={13} aria-hidden="true" /> : null}
      {queued ? t('editor.queued') : children}
    </button>
  );
}

/** The bar under the knowledge map while a draft holds changes; review, then apply. */
export function DraftBar({
  projectId,
  snapshot,
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('knowledge');
  const draft = useDraft();
  const queryClient = useQueryClient();
  const [reviewing, setReviewing] = useState(false);
  const [title, setTitle] = useState('');
  // Applying waits for what the change would do: safe, or the person said it is meant.
  const [allowed, setAllowed] = useState(false);
  // The impact read in the review: its token goes with the apply.
  const [read, setRead] = useState<Impact | null>(null);
  const begun = Boolean(draft?.changes.length);
  useEffect(() => {
    if (begun) draft?.begin(snapshot.version);
  }, [begun, draft, snapshot.version]);
  // Begun on another version than the one in force now: what it does is not what it did.
  const moved =
    draft?.base !== null && draft?.base !== undefined && draft.base !== snapshot.version;
  const send = useMutation({
    mutationFn: () =>
      knowledgeApi.propose(projectId, {
        title,
        changes: draft!.changes,
        apply: draft!.canApply,
        // Checked on the version shown now (the review read its impact on it), so the
        // server refuses it if the knowledge moves on before it lands.
        base_version: snapshot.version,
        impact_token: draft!.canApply ? (read?.impact_token ?? null) : null,
      }),
    onSuccess: () => {
      draft!.clear();
      setReviewing(false);
      setTitle('');
      void queryClient.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
    },
    // Refused because the knowledge moved on: read it again, so the review is of what is
    // in force now.
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) {
        void queryClient.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
      }
    },
  });
  if (!draft || draft.changes.length === 0) return null;
  return (
    <>
      <div className="draft-bar" role="status">
        <strong>{t('draft.count', { count: draft.changes.length })}</strong>
        <span>
          {moved
            ? t('draft.moved', {
                base: draft.base! > 0 ? `v${draft.base}` : '?',
                version: snapshot.version,
              })
            : t('draft.notApplied')}
        </span>
        <Button variant="secondary" onClick={draft.clear}>
          {t('draft.discardAll')}
        </Button>
        <Button onClick={() => setReviewing(true)}>
          {draft.canApply ? t('draft.reviewApply') : t('draft.reviewPropose')}
        </Button>
      </div>
      <Dialog
        open={reviewing}
        title={draft.canApply ? t('draft.reviewTitleApply') : t('draft.reviewTitlePropose')}
        onClose={() => setReviewing(false)}
        className="edit-dialog"
      >
        <div className="edit-form">
          <p className="edit-note">
            {draft.canApply
              ? t('draft.applyNote', { version: snapshot.version + 1 })
              : t('draft.proposeNote')}
          </p>
          {moved && (
            <p className="form-error" role="alert">
              {t('draft.moved', {
                base: draft.base! > 0 ? `v${draft.base}` : '?',
                version: snapshot.version,
              })}
            </p>
          )}
          <ol className="draft-list">
            {draft.changes.map((change, index) => (
              <li key={index}>
                <span>{describeChange(change, snapshot)}</span>
                <button
                  type="button"
                  aria-label={t('draft.removeChange')}
                  onClick={() => draft.remove(index)}
                >
                  <X size={14} aria-hidden="true" />
                </button>
              </li>
            ))}
          </ol>
          {draft.canApply && reviewing && (
            <ImpactView
              projectId={projectId}
              changes={draft.changes}
              onAllowed={setAllowed}
              onRead={setRead}
            />
          )}
          <Field label={t('draft.whatChanged')}>
            <input
              placeholder={t('draft.whatChangedPlaceholder')}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
          </Field>
          {send.isError && (
            <p className="form-error" role="alert">
              {send.error.message}
            </p>
          )}
          <div className="edit-actions">
            <Button variant="secondary" onClick={() => setReviewing(false)}>
              {t('draft.keepEditing')}
            </Button>
            <Button
              disabled={send.isPending || (draft.canApply && !allowed)}
              onClick={() => send.mutate()}
            >
              {send.isPending
                ? t('draft.saving')
                : draft.canApply
                  ? t('draft.apply', { version: snapshot.version + 1 })
                  : t('draft.send')}
            </Button>
          </div>
        </div>
      </Dialog>
    </>
  );
}

export function usePendingChanges(projectId: string) {
  return useQuery({
    queryKey: keys.knowledge.changes(projectId),
    queryFn: () => knowledgeApi.changes(projectId),
    select: (data) => data.changes.filter((c) => c.status === 'pending'),
  });
}

export const waitedSince = () =>
  new Intl.DateTimeFormat(locale(), {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });

const NO_CHANGES: Change[] = [];

/**
 * Reviewing the change sets waiting for an editor: which are chosen (everything waiting,
 * new arrivals too, until unticked), whether what they would do allows applying, applying
 * the chosen ones together as one version, and withdrawing one.
 */
export function usePendingReview(projectId: string, origin?: string) {
  const queryClient = useQueryClient();
  const all = usePendingChanges(projectId);
  const pending = origin ? all.data?.filter((c) => c.origin === origin) : all.data;
  const [left, setLeft] = useState<Set<string>>(new Set());
  const [allowed, setAllowed] = useState(false);
  const settle = () => {
    void queryClient.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
  };
  const apply = useMutation({
    mutationFn: (ids: string[]) => knowledgeApi.applyTogether(projectId, ids),
    onSettled: settle,
  });
  const discard = useMutation({
    mutationFn: (id: string) => knowledgeApi.discardChange(projectId, id),
    onSettled: settle,
  });
  const chosen = (pending ?? []).filter((c) => !left.has(c.id)).map((c) => c.id);
  const toggle = (id: string) =>
    setLeft((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  return {
    pending: pending ?? [],
    loading: all.isPending,
    chosen,
    isChosen: (id: string) => !left.has(id),
    toggle,
    allowed,
    setAllowed,
    apply: () => apply.mutate(chosen),
    withdraw: (id: string) => discard.mutate(id),
    busy: apply.isPending || discard.isPending,
    error: (apply.error ?? discard.error)?.message ?? null,
  };
}

/**
 * Change sets waiting for an editor: words taught in conversations and proposals people
 * sent. They are chosen and applied together, so the knowledge moves by one version per
 * review, not one per word.
 */
export function PendingChanges({
  projectId,
  snapshot,
  origin,
  title,
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot;
  /** Only the changes from here: `document:{id}`. */
  origin?: string;
  title?: string;
}) {
  const { t } = useTranslation('knowledge');
  const draft = useDraft();
  const review = usePendingReview(projectId, origin);
  const { pending, chosen, busy } = review;
  if (!pending.length) return null;
  return (
    <section className="pending-changes">
      <h4>
        {title ?? t('pending.title')} {pending.length}
      </h4>
      <p className="inspector-note">{t('pending.note')}</p>
      <ul className="item-list">
        {pending.map((change) => (
          <li key={change.id} className="item proposal">
            <div className="item-body pending-change">
              {draft?.canApply && (
                <input
                  type="checkbox"
                  aria-label={t('pending.include', { title: change.title })}
                  checked={review.isChosen(change.id)}
                  onChange={() => review.toggle(change.id)}
                />
              )}
              <div>
                <strong>{change.title}</strong>
                <small className="pending-origin">
                  {change.origin?.startsWith('conversation:')
                    ? t('pending.fromConversation')
                    : change.origin?.startsWith('document:')
                      ? t('pending.fromDocument')
                      : t('pending.proposal')}{' '}
                  · {change.author} · {waitedSince().format(new Date(change.created_at))}
                </small>
                <ul className="proposal-changes">
                  {change.changes.map((c, i) => (
                    <li key={i}>{describeChange(c, snapshot)}</li>
                  ))}
                </ul>
              </div>
              <button
                type="button"
                className="draft-button reject"
                disabled={busy}
                onClick={() => review.withdraw(change.id)}
              >
                {t('pending.withdraw')}
              </button>
            </div>
          </li>
        ))}
      </ul>
      {draft?.canApply && chosen.length > 0 && (
        <ImpactView
          key={chosen.join(',')}
          projectId={projectId}
          changes={NO_CHANGES}
          applies={chosen}
          onAllowed={review.setAllowed}
        />
      )}
      {draft?.canApply && (
        <div className="pending-apply">
          <Button disabled={busy || chosen.length === 0 || !review.allowed} onClick={review.apply}>
            <Check size={15} aria-hidden="true" />
            {t('pending.applyChosen', { count: chosen.length, version: snapshot.version + 1 })}
          </Button>
        </div>
      )}
      {review.error && (
        <p className="form-error" role="alert">
          {review.error}
        </p>
      )}
    </section>
  );
}
