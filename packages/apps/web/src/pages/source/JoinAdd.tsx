import { useMutation } from '@tanstack/react-query';
import { Gauge, Link2 } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { knowledgeApi, tableTitle, type Change, type TableKnowledge } from '../../lib/knowledge';
import { useDraft } from './DraftContext';
import { EditDialog, Field } from './edit-parts';

type JoinAddChange = Extract<Change, { kind: 'join.add' }>;

/**
 * A join a person adds: a column of one table naming the key of another. It is measured
 * on the data before it goes into the draft, as the analysis measures the joins it finds
 * (core/knowledge/human_joins.py): one most rows find no parent for, or whose parent key
 * repeats, is refused with what was measured. The server measures it again when sent.
 */
export function JoinAddButton({
  projectId,
  tables,
}: {
  projectId: string;
  tables: TableKnowledge[];
}) {
  const { t } = useTranslation('knowledge');
  const draft = useDraft();
  const [open, setOpen] = useState(false);
  const [child, setChild] = useState('');
  const [childColumn, setChildColumn] = useState('');
  const [parent, setParent] = useState('');
  const [parentColumn, setParentColumn] = useState('');
  const measure = useMutation({
    mutationFn: (join: JoinAddChange) => knowledgeApi.measureJoin(projectId, join),
  });
  if (!draft) return null;
  const tableOf = (id: string) => tables.find((x) => x.id === id);
  const asked: JoinAddChange | null =
    child && childColumn && parent && parentColumn
      ? {
          kind: 'join.add',
          child_table: child,
          parent_table: parent,
          pairs: [[childColumn, parentColumn]],
        }
      : null;
  const measured =
    measure.data &&
    asked &&
    measure.data.child_table === asked.child_table &&
    measure.data.parent_table === asked.parent_table &&
    JSON.stringify(measure.data.pairs) === JSON.stringify(asked.pairs)
      ? measure.data
      : null;
  const reset = () => {
    setChild('');
    setChildColumn('');
    setParent('');
    setParentColumn('');
    measure.reset();
  };
  const columns = (id: string) =>
    (tableOf(id)?.columns ?? []).map((c) => (
      <option key={c.name} value={c.name}>
        {c.label || c.name}
      </option>
    ));
  const tableOptions = tables.map((x) => (
    <option key={x.id} value={x.id}>
      {tableTitle(x)}
    </option>
  ));
  const changed = (set: (v: string) => void) => (v: string) => {
    set(v);
    measure.reset();
  };
  return (
    <>
      <button type="button" className="edit-button" onClick={() => setOpen(true)}>
        <Link2 size={13} aria-hidden="true" />
        {t('joinAdd.open')}
      </button>
      <EditDialog
        title={t('joinAdd.title')}
        open={open}
        ready={Boolean(measured?.measured)}
        onClose={() => {
          setOpen(false);
          reset();
        }}
        onSave={() => {
          if (measured?.measured) draft.add(measured);
          reset();
        }}
      >
        <p className="field-hint">{t('joinAdd.hint')}</p>
        <div className="join-add-sides">
          <Field label={t('joinAdd.child')}>
            <select
              value={child}
              onChange={(e) => (changed(setChild)(e.target.value), setChildColumn(''))}
            >
              <option value="">{t('editor.chooseTable')}</option>
              {tableOptions}
            </select>
          </Field>
          <Field label={t('joinAdd.childColumn')}>
            <select value={childColumn} onChange={(e) => changed(setChildColumn)(e.target.value)}>
              <option value="">{t('editor.none')}</option>
              {columns(child)}
            </select>
          </Field>
          <Field label={t('joinAdd.parent')}>
            <select
              value={parent}
              onChange={(e) => (changed(setParent)(e.target.value), setParentColumn(''))}
            >
              <option value="">{t('editor.chooseTable')}</option>
              {tableOptions}
            </select>
          </Field>
          <Field label={t('joinAdd.parentColumn')}>
            <select value={parentColumn} onChange={(e) => changed(setParentColumn)(e.target.value)}>
              <option value="">{t('editor.none')}</option>
              {columns(parent)}
            </select>
          </Field>
        </div>
        <button
          type="button"
          className="edit-button"
          disabled={!asked || measure.isPending}
          onClick={() => asked && measure.mutate(asked)}
        >
          <Gauge size={13} aria-hidden="true" />
          {measure.isPending ? t('joinAdd.measuring') : t('joinAdd.measure')}
        </button>
        {measured?.measured && (
          <p className="join-add-measured" role="status">
            {t('joinAdd.measured', {
              coverage: (measured.measured.coverage * 100).toFixed(1),
              matched: measured.measured.matched_rows.toLocaleString(),
              rows: measured.measured.child_rows.toLocaleString(),
              cardinality: measured.measured.cardinality,
            })}
          </p>
        )}
        {measure.isError && (
          <p className="form-error" role="alert">
            {measure.error.message}
          </p>
        )}
      </EditDialog>
    </>
  );
}
