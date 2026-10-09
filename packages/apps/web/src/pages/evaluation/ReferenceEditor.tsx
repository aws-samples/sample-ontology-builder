import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Plus, X } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import {
  evaluationsApi,
  evaluationKeys,
  referenceInput,
  type EvaluationCheck,
  type ReferenceCase,
  type ReferenceInput,
} from '../../lib/evaluations';
import './evaluation.css';

const KINDS: EvaluationCheck['kind'][] = [
  'status',
  'sql_result',
  'number',
  'row_count',
  'contains',
  'not_contains',
  'rubric',
  'semantic',
  'latency',
  'scan_bytes',
];
const STATUSES = [
  'answered',
  'needs_clarification',
  'not_answerable',
  'split',
  'cancelled',
] as const;
const NUMERIC = ['number', 'row_count', 'latency', 'scan_bytes'];
export function newCheck(kind: EvaluationCheck['kind']): EvaluationCheck {
  return {
    kind,
    value: kind === 'status' ? 'answered' : '',
    required: true,
    column: '',
    tolerance: 0,
    threshold: 0.8,
    ordered: false,
    ...(NUMERIC.includes(kind) ? { minimum: 0 } : {}),
  };
}
const split = (text: string) => text.split(',').map((v) => v.trim());

export function ReferenceEditor({
  projectId,
  current,
  seed,
  onSaved,
  onCancel,
}: {
  projectId: string;
  current?: ReferenceCase;
  seed?: Partial<ReferenceInput>;
  onSaved: (saved: ReferenceCase) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation('evaluation');
  const client = useQueryClient();
  const [draft, setDraft] = useState<ReferenceInput>(() => {
    const input: Partial<ReferenceInput> = current ? referenceInput(current) : {};
    return {
      title: '',
      question: '',
      suite: t('cases'),
      checks: [newCheck('status')],
      reference_source: 'business',
      ...input,
      ...seed,
    };
  });
  const field = <K extends keyof ReferenceInput>(key: K, value: ReferenceInput[K]) =>
    setDraft((before) => ({ ...before, [key]: value }));
  const updateCheck = (at: number, check: EvaluationCheck) =>
    field(
      'checks',
      draft.checks.map((c, i) => (i === at ? check : c)),
    );
  const save = useMutation({
    mutationFn: () =>
      evaluationsApi.save(
        projectId,
        {
          ...draft,
          tables: draft.tables?.filter(Boolean),
          knowledge_refs: draft.knowledge_refs?.filter(Boolean),
          replies: draft.replies?.filter((r) => r.trim()),
        },
        current,
      ),
    onSuccess: (saved) => {
      void client.invalidateQueries({ queryKey: evaluationKeys.cases(projectId) });
      onSaved(saved);
    },
  });
  return (
    <form
      className="reference-editor"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <label>
        {t('caseTitle')}
        <input
          required
          maxLength={160}
          value={draft.title}
          onChange={(e) => field('title', e.target.value)}
        />
      </label>
      <label>
        {t('question')}
        <textarea
          required
          rows={3}
          maxLength={4000}
          value={draft.question}
          onChange={(e) => field('question', e.target.value)}
        />
      </label>
      <label>
        {t('suite')}
        <input
          required
          value={draft.suite ?? ''}
          maxLength={120}
          onChange={(e) => field('suite', e.target.value)}
        />
      </label>
      <h4>{t('checks')}</h4>
      {draft.checks.map((check, index) => (
        <fieldset key={index} className="reference-check">
          <legend>
            {t('checks')} {index + 1}
          </legend>
          <div className="reference-check-head">
            <label>
              {t('kind')}
              <select
                value={check.kind}
                onChange={(e) =>
                  updateCheck(index, newCheck(e.target.value as EvaluationCheck['kind']))
                }
              >
                {KINDS.map((kind) => (
                  <option key={kind} value={kind}>
                    {t(`types.${kind}`)}
                  </option>
                ))}
              </select>
            </label>
            <label className="reference-checkbox">
              <input
                type="checkbox"
                checked={check.required ?? true}
                onChange={(e) => updateCheck(index, { ...check, required: e.target.checked })}
              />
              {t('required')}
            </label>
            <button
              type="button"
              aria-label={t('removeCheck')}
              disabled={draft.checks.length === 1}
              onClick={() =>
                field(
                  'checks',
                  draft.checks.filter((_, i) => i !== index),
                )
              }
            >
              <X size={15} />
            </button>
          </div>
          {check.kind === 'status' ? (
            <label>
              {t('value')}
              <select
                value={check.value ?? 'answered'}
                onChange={(e) => updateCheck(index, { ...check, value: e.target.value })}
              >
                {STATUSES.map((s) => (
                  <option key={s} value={s}>
                    {t(`answerStatus.${s}`)}
                  </option>
                ))}
              </select>
            </label>
          ) : NUMERIC.includes(check.kind) ? (
            <div className="reference-ranges">
              {(['minimum', 'maximum', 'tolerance'] as const).map((key) => (
                <label key={key}>
                  {t(key)}
                  <input
                    type="number"
                    step="any"
                    value={check[key] ?? ''}
                    onChange={(e) =>
                      updateCheck(index, {
                        ...check,
                        [key]:
                          e.target.value === ''
                            ? key === 'tolerance'
                              ? 0
                              : null
                            : Number(e.target.value),
                      })
                    }
                  />
                </label>
              ))}
              {check.kind === 'number' && (
                <label>
                  {t('column')}
                  <input
                    value={check.column ?? ''}
                    onChange={(e) => updateCheck(index, { ...check, column: e.target.value })}
                  />
                </label>
              )}
            </div>
          ) : (
            <label>
              {t('value')}
              <textarea
                rows={check.kind === 'sql_result' ? 5 : 2}
                required
                value={check.value ?? ''}
                spellCheck={check.kind !== 'sql_result'}
                onChange={(e) => updateCheck(index, { ...check, value: e.target.value })}
              />
            </label>
          )}
          {check.kind === 'sql_result' && (
            <label className="reference-checkbox">
              <input
                type="checkbox"
                checked={check.ordered ?? false}
                onChange={(e) => updateCheck(index, { ...check, ordered: e.target.checked })}
              />
              {t('ordered')}
            </label>
          )}
          {(check.kind === 'semantic' || check.kind === 'rubric') && (
            <>
              <label>
                {t('threshold')}
                <input
                  type="number"
                  min={0}
                  max={1}
                  step={0.05}
                  value={check.threshold ?? 0.8}
                  onChange={(e) =>
                    updateCheck(index, { ...check, threshold: Number(e.target.value) })
                  }
                />
              </label>
              <p className="field-hint">{t('semantics')}</p>
            </>
          )}
        </fieldset>
      ))}
      <Button
        variant="secondary"
        disabled={draft.checks.length >= 12}
        onClick={() => field('checks', [...draft.checks, newCheck('contains')])}
      >
        <Plus size={14} />
        {t('addCheck')}
      </Button>
      <details>
        <summary>{t('advanced')}</summary>
        <div className="reference-extra">
          <label>
            {t('purpose')}
            <select
              value={draft.purpose ?? 'regression'}
              onChange={(e) => field('purpose', e.target.value as ReferenceInput['purpose'])}
            >
              <option value="regression">{t('purposes.regression')}</option>
              <option value="generalization">{t('purposes.generalization')}</option>
            </select>
          </label>
          <label>
            {t('asOf')}
            <input
              type="date"
              value={draft.as_of ?? ''}
              onChange={(e) => field('as_of', e.target.value || null)}
            />
          </label>
          <label>
            {t('provenance')}
            <select
              value={draft.reference_source ?? 'business'}
              onChange={(e) =>
                field('reference_source', e.target.value as ReferenceInput['reference_source'])
              }
            >
              {(['business', 'existing_answer', 'model_proposal'] as const).map((p) => (
                <option key={p} value={p}>
                  {t(`source.${p}`)}
                </option>
              ))}
            </select>
          </label>
          <label>
            {t('tables')}
            <input
              value={(draft.tables ?? []).join(', ')}
              onChange={(e) => field('tables', split(e.target.value))}
            />
          </label>
          <label>
            {t('refs')}
            <input
              value={(draft.knowledge_refs ?? []).join(', ')}
              onChange={(e) => field('knowledge_refs', split(e.target.value))}
            />
          </label>
          <label>
            {t('replies')}
            <textarea
              value={(draft.replies ?? []).join('\n')}
              onChange={(e) => field('replies', e.target.value.split('\n'))}
            />
          </label>
          <label>
            {t('notes')}
            <textarea value={draft.notes ?? ''} onChange={(e) => field('notes', e.target.value)} />
          </label>
        </div>
      </details>
      {draft.reference_source === 'existing_answer' && (
        <p className="field-hint">{t('referenceOnly')}</p>
      )}
      {save.isError && (
        <p className="form-error" role="alert">
          {save.error.message}
        </p>
      )}
      <div className="evaluation-actions">
        <Button variant="secondary" onClick={onCancel}>
          {t('cancel')}
        </Button>
        <Button type="submit" disabled={save.isPending}>
          {t(save.isPending ? 'saving' : 'save')}
        </Button>
      </div>
    </form>
  );
}
