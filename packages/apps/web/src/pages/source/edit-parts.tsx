import { Pencil, Trash2 } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { tableTitle, type TableKnowledge } from '../../lib/knowledge';
import { exclusionChoices, toggleColumn } from './knowledge-edits';

// The pieces the edit forms are drawn with: what they hold is the form's, and what it
// means as a change is knowledge-edits.

export function EditButton({ label, onClick }: { label: string; onClick: () => void }) {
  const { t } = useTranslation('knowledge');
  return (
    <button type="button" className="edit-button" aria-label={label} onClick={onClick}>
      <Pencil size={13} aria-hidden="true" />
      {t('editor.edit')}
    </button>
  );
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="edit-field">
      <span>{label}</span>
      {children}
    </label>
  );
}

/** A form in a dialog: saved, it adds to the draft and closes; its danger removes. */
export function EditDialog({
  title,
  open,
  onClose,
  onSave,
  danger,
  ready = true,
  children,
}: {
  title: string;
  open: boolean;
  onClose: () => void;
  onSave: () => void;
  danger?: { label: string; onClick: () => void };
  /** Whether what is filled in can be saved: until then saving waits. */
  ready?: boolean;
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
          <Button type="submit" disabled={!ready}>
            {t('editor.addToDraft')}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/**
 * Which value, if any, leaves its rows out of every count: switched on, then picked from
 * the values the analysis saw in the column (a typed "y" is not the column's "Y"). Only a
 * column of no values seen is written by hand, and it says why.
 */
export function ExclusionPick({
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
  const known = exclusionChoices(value, values);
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

/** Choose a table and the columns that, together, name one instance of the concept. */
export function ColumnsOfTable({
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
                onChange={() => onColumns(toggleColumn(columns, c.name))}
              />
              {c.label || c.name} <code>{c.name}</code>
            </label>
          ))}
        </fieldset>
      )}
    </>
  );
}
