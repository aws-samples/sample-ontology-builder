import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Pencil, Plus, Trash2, X } from 'lucide-react';
import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import {
  describeChange,
  knowledgeApi,
  tableTitle,
  type Change,
  type ConceptKnowledge,
  type KnowledgeSnapshot,
  type MetricFilter,
  type MetricKnowledge,
  type TableKnowledge,
  type TermKnowledge,
} from '../../lib/knowledge';

/**
 * Edits gather in a draft while one looks around the knowledge; nothing changes until
 * the draft is reviewed and applied (an editor) or sent as a proposal (a viewer).
 */
type Draft = {
  changes: Change[];
  canApply: boolean;
  add: (change: Change) => void;
  remove: (index: number) => void;
  clear: () => void;
};

const DraftContext = createContext<Draft | null>(null);

export function useDraft(): Draft | null {
  return useContext(DraftContext);
}

const draftKey = (projectId: string) => `knoria:draft:${projectId}`;

function savedDraft(projectId: string): Change[] {
  try {
    const saved = JSON.parse(localStorage.getItem(draftKey(projectId)) ?? '[]');
    return Array.isArray(saved) ? saved : [];
  } catch {
    return [];
  }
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
  const [changes, setChanges] = useState<Change[]>(() => savedDraft(projectId));
  useEffect(() => {
    if (changes.length) localStorage.setItem(draftKey(projectId), JSON.stringify(changes));
    else localStorage.removeItem(draftKey(projectId));
  }, [projectId, changes]);
  return (
    <DraftContext.Provider
      value={{
        changes,
        canApply,
        add: (change) => setChanges((current) => [...current, change]),
        remove: (index) => setChanges((current) => current.filter((_, i) => i !== index)),
        clear: () => setChanges([]),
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
  return (
    <button type="button" className="edit-button" aria-label={label} onClick={onClick}>
      <Pencil size={13} aria-hidden="true" />
      편집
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
            취소
          </Button>
          <Button type="submit">변경에 담기</Button>
        </div>
      </form>
    </Dialog>
  );
}

export function TableEdit({ table }: { table: TableKnowledge }) {
  const draft = useDraft();
  const [open, setOpen] = useState(false);
  const [label, setLabel] = useState(table.label);
  const [description, setDescription] = useState(table.description);
  if (!draft) return null;
  return (
    <>
      <EditButton label={`${tableTitle(table)} 편집`} onClick={() => setOpen(true)} />
      <EditDialog
        title={`테이블 · ${table.name}`}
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
        <Field label="이름">
          <input value={label} onChange={(e) => setLabel(e.target.value)} />
        </Field>
        <Field label="설명">
          <textarea rows={4} value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
      </EditDialog>
    </>
  );
}

export function ColumnEdit({ table, column }: { table: TableKnowledge; column: string }) {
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
        aria-label={`${column} 편집`}
        onClick={() => setOpen(true)}
      >
        <Pencil size={12} aria-hidden="true" />
      </button>
      <EditDialog
        title={`컬럼 · ${table.name}.${column}`}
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
        <Field label="이름">
          <input value={label} onChange={(e) => setLabel(e.target.value)} />
        </Field>
        <Field label="설명">
          <textarea rows={3} value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
        <Field label="동의어 (쉼표로 구분)">
          <input value={synonyms} onChange={(e) => setSynonyms(e.target.value)} />
        </Field>
        <Field label="이 값인 행은 모든 집계에서 빼기">
          <input
            list={`values-${column}`}
            placeholder="비우면 빼지 않음 (예: Y)"
            value={exclusion}
            onChange={(e) => setExclusion(e.target.value)}
          />
          <datalist id={`values-${column}`}>
            {current.values.map((v) => (
              <option key={v} value={v} />
            ))}
          </datalist>
        </Field>
      </EditDialog>
    </>
  );
}

const AGGREGATIONS: [MetricKnowledge['aggregation'], string][] = [
  ['sum', '합계'],
  ['count', '행 수'],
  ['count_distinct', '고유 개수'],
  ['avg', '평균'],
  ['min', '최솟값'],
  ['max', '최댓값'],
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
      <Field label="이름">
        <input required value={label} onChange={(e) => setLabel(e.target.value)} />
      </Field>
      <div className="edit-row">
        <Field label="계산">
          <select
            value={aggregation}
            onChange={(e) => setAggregation(e.target.value as MetricKnowledge['aggregation'])}
          >
            {AGGREGATIONS.map(([value, name]) => (
              <option key={value} value={value}>
                {name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="대상 컬럼">
          <select value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="">(행 수)</option>
            {columns.map((c) => (
              <option key={c.name} value={c.name}>
                {c.label ? `${c.label} · ${c.name}` : c.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="기간 기준 컬럼">
          <select value={time} onChange={(e) => setTime(e.target.value)}>
            <option value="">없음</option>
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
        <legend>조건</legend>
        {filters.map((filter, index) => (
          <div key={index} className="edit-filter">
            <select
              aria-label="조건 컬럼"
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
              aria-label="연산"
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
              aria-label="값"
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
              aria-label="조건 지우기"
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
          조건 추가
        </button>
      </fieldset>
      <Field label="동의어 (쉼표로 구분)">
        <input value={synonyms} onChange={(e) => setSynonyms(e.target.value)} />
      </Field>
      <Field label="설명">
        <textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
      </Field>
    </EditDialog>
  );
}

export function MetricEdit({ metric, table }: { metric: MetricKnowledge; table: TableKnowledge }) {
  const draft = useDraft();
  const [open, setOpen] = useState(false);
  if (!draft) return null;
  return (
    <>
      <button
        type="button"
        className="edit-inline"
        aria-label={`${metric.label} 편집`}
        onClick={() => setOpen(true)}
      >
        <Pencil size={12} aria-hidden="true" />
      </button>
      {open && (
        <MetricForm
          title={`지표 · ${metric.label}`}
          table={table}
          initial={metric}
          open={open}
          onClose={() => setOpen(false)}
          danger={{
            label: '지표 삭제',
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
  const draft = useDraft();
  const [open, setOpen] = useState(false);
  if (!draft) return null;
  return (
    <>
      <button type="button" className="edit-button" onClick={() => setOpen(true)}>
        <Plus size={13} aria-hidden="true" />
        지표 추가
      </button>
      {open && (
        <MetricForm
          title={`지표 추가 · ${tableTitle(table)}`}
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
        aria-label={`${term.term} 편집`}
        onClick={() => setOpen(true)}
      >
        <Pencil size={12} aria-hidden="true" />
      </button>
      <EditDialog
        title={`용어 · ${term.term}`}
        open={open}
        onClose={() => setOpen(false)}
        danger={{
          label: '용어 삭제',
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
        <Field label="뜻">
          <textarea rows={3} value={meaning} onChange={(e) => setMeaning(e.target.value)} />
        </Field>
        <Field label="같은 뜻의 다른 말 (쉼표로 구분)">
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
  if (!draft) return null;
  return (
    <>
      <EditButton label={`${concept.label} 편집`} onClick={() => setOpen(true)} />
      <EditDialog
        title={`개념 · ${concept.name}`}
        open={open}
        onClose={() => setOpen(false)}
        danger={{
          label: '개념 삭제',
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
        <Field label="이름">
          <input value={label} onChange={(e) => setLabel(e.target.value)} />
        </Field>
        <Field label="같은 뜻의 다른 말 (쉼표로 구분)">
          <input value={synonyms} onChange={(e) => setSynonyms(e.target.value)} />
        </Field>
        <Field label="같은 것을 가리키는 다른 개념과 합치기">
          <select value={into} onChange={(e) => setInto(e.target.value)}>
            <option value="">합치지 않음</option>
            {concepts
              .filter((c) => c.name !== concept.name)
              .map((c) => (
                <option key={c.name} value={c.name}>
                  {c.label} ({c.name})로 합치기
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
  const chosen = tables.find((t) => t.id === table);
  return (
    <>
      <Field label="테이블">
        <select
          value={table}
          onChange={(e) => {
            onTable(e.target.value);
            onColumns([]);
          }}
        >
          <option value="">테이블 고르기</option>
          {tables.map((t) => (
            <option key={t.id} value={t.id}>
              {tableTitle(t)} ({t.name})
            </option>
          ))}
        </select>
      </Field>
      {chosen && (
        <fieldset className="edit-columns">
          <legend>
            컬럼{keySize > 1 ? ` — 이 개념은 컬럼 ${keySize}개가 함께 하나를 가리킵니다` : ''}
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
  if (!draft) return null;
  return (
    <>
      <button type="button" className="edit-button" onClick={() => setOpen(true)}>
        <Plus size={13} aria-hidden="true" />
        식별 컬럼 잇기
      </button>
      <EditDialog
        title={`${concept.label} · 식별 컬럼 잇기`}
        open={open}
        onClose={() => setOpen(false)}
        onSave={() => {
          if (table && columns.length) {
            draft.add({ kind: 'concept.bind', concept: concept.name, table, columns });
          }
        }}
      >
        <p className="edit-note">
          고른 컬럼의 값이 {concept.label} 하나를 가리킨다고 알려 줍니다. 반영하면 그 테이블도 이
          개념으로 이어지고, 같은 값은 어느 테이블에서든 같은 개체가 됩니다.
        </p>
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
  if (!draft) return null;
  const taken = concepts.some((c) => c.name === name);
  const valid = /^[a-z][a-z0-9_]{1,62}$/.test(name) && !taken && label.trim() !== '';
  return (
    <>
      <button type="button" className="edit-button" onClick={() => setOpen(true)}>
        <Plus size={13} aria-hidden="true" />
        개념 추가
      </button>
      <EditDialog
        title="개념 추가"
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
        <Field label="이름">
          <input value={label} placeholder="예: 길드" onChange={(e) => setLabel(e.target.value)} />
        </Field>
        <Field label="영문 식별자 (소문자·숫자·_)">
          <input
            value={name}
            placeholder="예: guild"
            aria-invalid={Boolean(name) && !valid}
            onChange={(e) => setName(e.target.value.trim())}
          />
        </Field>
        {taken && <p className="form-error">이미 있는 개념입니다.</p>}
        <Field label="같은 뜻의 다른 말 (쉼표로 구분)">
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
      {queued ? '변경에 담김' : children}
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
  const draft = useDraft();
  const queryClient = useQueryClient();
  const [reviewing, setReviewing] = useState(false);
  const [title, setTitle] = useState('');
  const send = useMutation({
    mutationFn: () =>
      knowledgeApi.propose(projectId, {
        title,
        changes: draft!.changes,
        apply: draft!.canApply,
      }),
    onSuccess: () => {
      draft!.clear();
      setReviewing(false);
      setTitle('');
      void queryClient.invalidateQueries({ queryKey: ['knowledge', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['knowledge-changes', projectId] });
    },
  });
  if (!draft || draft.changes.length === 0) return null;
  return (
    <>
      <div className="draft-bar" role="status">
        <strong>변경 {draft.changes.length}개</strong>
        <span>아직 반영되지 않았습니다.</span>
        <Button variant="secondary" onClick={draft.clear}>
          모두 취소
        </Button>
        <Button onClick={() => setReviewing(true)}>
          검토하고 {draft.canApply ? '반영' : '제안'}
        </Button>
      </div>
      <Dialog
        open={reviewing}
        title={draft.canApply ? '변경을 검토하고 반영' : '변경을 제안'}
        onClose={() => setReviewing(false)}
        className="edit-dialog"
      >
        <div className="edit-form">
          <p className="edit-note">
            {draft.canApply
              ? `반영하면 새 지식 버전(v${snapshot.version + 1})이 되고, 다음 질문부터 쓰입니다. 다시 분석해도 사람이 고친 내용이 이깁니다.`
              : '편집 권한이 있는 사람이 검토해 반영합니다.'}
          </p>
          <ol className="draft-list">
            {draft.changes.map((change, index) => (
              <li key={index}>
                <span>{describeChange(change, snapshot)}</span>
                <button type="button" aria-label="이 변경 빼기" onClick={() => draft.remove(index)}>
                  <X size={14} aria-hidden="true" />
                </button>
              </li>
            ))}
          </ol>
          <Field label="무엇을 바꿨나요 (선택)">
            <input
              placeholder="예: 매출 정의에서 테스트 계정 제외"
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
              더 고치기
            </Button>
            <Button disabled={send.isPending} onClick={() => send.mutate()}>
              {send.isPending
                ? '저장 중'
                : draft.canApply
                  ? `반영하기 (v${snapshot.version + 1})`
                  : '제안 보내기'}
            </Button>
          </div>
        </div>
      </Dialog>
    </>
  );
}

export function usePendingChanges(projectId: string) {
  return useQuery({
    queryKey: ['knowledge-changes', projectId],
    queryFn: () => knowledgeApi.changes(projectId),
    select: (data) => data.changes.filter((c) => c.status === 'pending'),
  });
}

const waitedSince = new Intl.DateTimeFormat('ko', {
  month: 'short',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
});

/**
 * Change sets waiting for an editor: words taught in conversations and proposals people
 * sent. They are chosen and applied together, so the knowledge moves by one version per
 * review, not one per word.
 */
export function PendingChanges({
  projectId,
  snapshot,
  origin,
  title = '반영을 기다리는 변경',
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot;
  /** Only the changes from here: `document:{id}`. */
  origin?: string;
  title?: string;
}) {
  const draft = useDraft();
  const queryClient = useQueryClient();
  const all = usePendingChanges(projectId);
  const pending = {
    data: origin ? all.data?.filter((c) => c.origin === origin) : all.data,
  };
  // Everything waiting is chosen until unticked, new arrivals too.
  const [left, setLeft] = useState<Set<string>>(new Set());
  const settle = () => {
    void queryClient.invalidateQueries({ queryKey: ['knowledge', projectId] });
    void queryClient.invalidateQueries({ queryKey: ['knowledge-changes', projectId] });
  };
  const apply = useMutation({
    mutationFn: (ids: string[]) => knowledgeApi.applyTogether(projectId, ids),
    onSettled: settle,
  });
  const discard = useMutation({
    mutationFn: (id: string) => knowledgeApi.discardChange(projectId, id),
    onSettled: settle,
  });
  if (!pending.data?.length) return null;
  const chosen = pending.data.filter((c) => !left.has(c.id)).map((c) => c.id);
  const toggle = (id: string) =>
    setLeft((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const busy = apply.isPending || discard.isPending;
  return (
    <section className="pending-changes">
      <h4>
        {title} {pending.data.length}
      </h4>
      <p className="inspector-note">
        대화에서 배운 용어와 사람이 보낸 제안입니다. 가르친 사람의 질문에는 이미 쓰이고, 반영하면
        모두의 질문에 쓰입니다. 골라서 한 번에 반영하면 버전은 하나만 올라갑니다.
      </p>
      <ul className="item-list">
        {pending.data.map((change) => (
          <li key={change.id} className="item proposal">
            <div className="item-body pending-change">
              {draft?.canApply && (
                <input
                  type="checkbox"
                  aria-label={`${change.title} 반영에 포함`}
                  checked={!left.has(change.id)}
                  onChange={() => toggle(change.id)}
                />
              )}
              <div>
                <strong>{change.title}</strong>
                <small className="pending-origin">
                  {change.origin?.startsWith('conversation:')
                    ? '대화에서'
                    : change.origin?.startsWith('document:')
                      ? '문서에서'
                      : '제안'}{' '}
                  · {change.author} · {waitedSince.format(new Date(change.created_at))}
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
                onClick={() => discard.mutate(change.id)}
              >
                거두기
              </button>
            </div>
          </li>
        ))}
      </ul>
      {draft?.canApply && (
        <div className="pending-apply">
          <Button disabled={busy || chosen.length === 0} onClick={() => apply.mutate(chosen)}>
            <Check size={15} aria-hidden="true" />
            선택한 {chosen.length}건 반영 (v{snapshot.version + 1})
          </Button>
        </div>
      )}
      {(apply.isError || discard.isError) && (
        <p className="form-error" role="alert">
          {(apply.error ?? discard.error)?.message}
        </p>
      )}
    </section>
  );
}
