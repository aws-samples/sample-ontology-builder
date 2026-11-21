import { Plus, X } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import {
  AGGREGATION,
  type MetricFilter,
  type MetricKnowledge,
  type TableKnowledge,
} from '../../lib/knowledge';
import { EditDialog, Field } from './edit-parts';
import {
  AGGREGATIONS,
  blankFilter,
  filterValue,
  metricOfForm,
  OPS,
  type MetricDraft,
} from './knowledge-edits';

/** A metric's form, edited or added: how it counts, over what, under which conditions. */
const shownValue = (value: string | string[]) => (Array.isArray(value) ? value.join(', ') : value);

export function MetricForm({
  table,
  initial,
  onSave,
  open,
  onClose,
  title,
  danger,
  extra,
}: {
  table: TableKnowledge;
  initial: MetricDraft;
  onSave: (metric: MetricDraft) => void;
  open: boolean;
  onClose: () => void;
  title: string;
  danger?: { label: string; onClick: () => void };
  /** More of the form, after its own fields (the metric's words in other languages). */
  extra?: ReactNode;
}) {
  const { t } = useTranslation('knowledge');
  const [label, setLabel] = useState(initial.label);
  const [description, setDescription] = useState(initial.description);
  const [synonyms, setSynonyms] = useState(initial.synonyms.join(', '));
  const [aggregation, setAggregation] = useState(initial.aggregation);
  const [target, setTarget] = useState(initial.target_column ?? '');
  const [time, setTime] = useState(initial.time_column ?? '');
  // Each condition with its value as typed: a list is read from it when saved (or its
  // operator changes), never as each key is pressed, which ate a comma or a space.
  const [filters, setFilters] = useState<(MetricFilter & { text: string })[]>(() =>
    initial.filters.map((f) => ({ ...f, text: shownValue(f.value) })),
  );
  const columns = table.columns;
  return (
    <EditDialog
      title={title}
      open={open}
      onClose={onClose}
      danger={danger}
      onSave={() =>
        onSave(
          metricOfForm({
            label,
            description,
            synonyms,
            aggregation,
            target,
            filters: filters.map(({ text, ...f }) => ({ ...f, value: filterValue(f.op, text) })),
            time,
          }),
        )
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
                  all.map((f, i) =>
                    i === index
                      ? { ...f, op: e.target.value, value: filterValue(e.target.value, f.text) }
                      : f,
                  ),
                )
              }
            >
              {OPS.map((op) => (
                <option key={op}>{op}</option>
              ))}
            </select>
            <input
              aria-label={t('editor.value')}
              value={filter.text}
              onChange={(e) =>
                setFilters((all) =>
                  all.map((f, i) =>
                    i === index
                      ? { ...f, text: e.target.value, value: filterValue(f.op, e.target.value) }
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
          onClick={() => setFilters((all) => [...all, { ...blankFilter(table), text: '' }])}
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
      {extra}
    </EditDialog>
  );
}
