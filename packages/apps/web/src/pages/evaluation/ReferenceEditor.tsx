import { useMutation, useQueryClient } from '@tanstack/react-query';
import { ChevronDown, Plus, X } from 'lucide-react';
import { useId, useRef, useState } from 'react';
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
import { ReferenceCheckEditor } from './ReferenceCheckEditor';
import {
  CHECK_KINDS,
  checkReady,
  hasRequiredExpectation,
  newCheck,
  referenceForSave,
} from './reference-form';
import './evaluation.css';

export { newCheck } from './reference-form';
const split = (text: string) => text.split(',').map((v) => v.trim());

export function ReferenceEditor({
  projectId,
  current,
  seed,
  onSaved,
  onCancel,
  onDraftSave,
  saveLabel,
  disabled = false,
}: {
  projectId: string;
  current?: ReferenceCase;
  seed?: Partial<ReferenceInput>;
  onSaved?: (saved: ReferenceCase) => void;
  onCancel: () => void;
  onDraftSave?: (input: ReferenceInput) => Promise<void>;
  saveLabel?: string;
  disabled?: boolean;
}) {
  const { t } = useTranslation('evaluation');
  const client = useQueryClient();
  const prefix = useId();
  const question = useRef<HTMLTextAreaElement>(null);
  const [draft, setDraft] = useState<ReferenceInput>(() => ({
    title: '',
    question: '',
    suite: 'default',
    checks: [newCheck('status')],
    reference_source: 'business',
    ...(current ? referenceInput(current) : {}),
    ...seed,
  }));
  const [checkKeys, setCheckKeys] = useState(() => draft.checks.map((_, i) => `${prefix}-${i}`));
  const counter = useRef(draft.checks.length);
  const [expanded, setExpanded] = useState<string | null>(checkKeys[0]);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState('');
  const field = <K extends keyof ReferenceInput>(key: K, value: ReferenceInput[K]) => {
    setError('');
    setDraft((before) => ({ ...before, [key]: value }));
  };
  const updateCheck = (index: number, check: EvaluationCheck) =>
    field(
      'checks',
      draft.checks.map((c, i) => (i === index ? check : c)),
    );
  const add = (kind: EvaluationCheck['kind']) => {
    const id = `${prefix}-${counter.current++}`;
    field('checks', [...draft.checks, newCheck(kind)]);
    setCheckKeys((keys) => [...keys, id]);
    setExpanded(id);
    setAdding(false);
  };
  const remove = (index: number) => {
    field(
      'checks',
      draft.checks.filter((_, i) => i !== index),
    );
    setCheckKeys((keys) => keys.filter((_, i) => i !== index));
    if (expanded === checkKeys[index]) setExpanded(checkKeys[index === 0 ? 1 : index - 1]);
  };
  const save = useMutation({
    mutationFn: async () => {
      const input = referenceForSave(draft);
      if (onDraftSave) {
        await onDraftSave(input);
        return;
      }
      return evaluationsApi.save(projectId, input, current);
    },
    onSuccess: (saved) => {
      if (!saved) return;
      void client.invalidateQueries({ queryKey: evaluationKeys.cases(projectId) });
      onSaved?.(saved);
    },
  });
  const submit = () => {
    if (!draft.question.trim()) {
      setError(t('editor.questionHint'));
      question.current?.focus();
      return;
    }
    const missing = draft.checks.findIndex((c) => !checkReady(c));
    if (missing >= 0) {
      setExpanded(checkKeys[missing]);
      setError(t('editor.missing', { name: t(`types.${draft.checks[missing].kind}`) }));
      requestAnimationFrame(() =>
        document
          .getElementById(checkKeys[missing])
          ?.querySelector<HTMLElement>('textarea, input:not([type="checkbox"]), select')
          ?.focus(),
      );
      return;
    }
    if (!draft.checks.some((c) => c.required)) {
      setError(t('editor.requiredHint'));
      return;
    }
    if (!onDraftSave && !hasRequiredExpectation(draft.checks)) {
      setError(t('editor.correctnessHint'));
      setAdding(true);
      return;
    }
    save.mutate();
  };
  return (
    <form
      className="reference-editor"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      <div className="reference-question-block">
        <label className="reference-field">
          <span className="reference-section-title">{t('question')}</span>
          <textarea
            ref={question}
            autoFocus
            required
            rows={2}
            maxLength={4000}
            placeholder={t('editor.questionPlaceholder')}
            value={draft.question}
            onChange={(e) => field('question', e.target.value)}
          />
        </label>
        <p>{t('editor.questionHint')}</p>
      </div>
      <section className="reference-expectation-block" aria-label={t('checks')}>
        <h3 className="reference-section-title">{t('editor.expectation')}</h3>
        {draft.checks.map((check, index) => (
          <fieldset
            key={checkKeys[index]}
            id={checkKeys[index]}
            className={`reference-criterion${draft.checks.length === 1 ? ' reference-criterion-single' : ''}`}
          >
            <legend className="visually-hidden">
              {t('editor.criterion', { index: index + 1 })}
            </legend>
            {draft.checks.length > 1 && (
              <div className="reference-criterion-head">
                <button
                  type="button"
                  aria-expanded={expanded === checkKeys[index]}
                  aria-label={t('editor.configure', { name: t(`types.${check.kind}`) })}
                  onClick={() =>
                    setExpanded((id) => (id === checkKeys[index] ? null : checkKeys[index]))
                  }
                >
                  <span className="criterion-number">{index + 1}</span>
                  <strong>{t(`types.${check.kind}`)}</strong>
                  <small>{t(check.required ? 'required' : 'editor.optional')}</small>
                  <ChevronDown size={15} aria-hidden="true" />
                </button>
                <button
                  type="button"
                  className="reference-remove"
                  aria-label={t('editor.remove', { name: t(`types.${check.kind}`) })}
                  onClick={() => remove(index)}
                >
                  <X size={15} aria-hidden="true" />
                </button>
              </div>
            )}
            <ReferenceCheckEditor
              check={check}
              primary={index === 0}
              expanded={draft.checks.length === 1 || expanded === checkKeys[index]}
              onChange={(next) => updateCheck(index, next)}
            />
          </fieldset>
        ))}
        <div className="reference-add">
          <div className="reference-performance-add">
            <button
              type="button"
              disabled={draft.checks.length >= 12}
              onClick={() => add('latency')}
            >
              {t('addLatency')}
            </button>
            <button
              type="button"
              disabled={draft.checks.length >= 12}
              onClick={() => add('scan_bytes')}
            >
              {t('addScan')}
            </button>
          </div>
          <button
            type="button"
            className="reference-add-trigger"
            aria-expanded={adding}
            disabled={draft.checks.length >= 12}
            onClick={() => setAdding((v) => !v)}
          >
            <Plus size={14} aria-hidden="true" />
            {t('editor.add')}
          </button>
          {adding && (
            <div className="reference-add-menu" role="group" aria-label={t('editor.addHint')}>
              <p>{t('editor.addHint')}</p>
              <div>
                {CHECK_KINDS.map((kind) => (
                  <button type="button" key={kind} onClick={() => add(kind)}>
                    {t(`types.${kind}`)}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      </section>
      {draft.observed_sql && (
        <details className="reference-observed">
          <summary>{t('observedSql')}</summary>
          <p className="field-hint">{t('observedSqlHint')}</p>
          <pre>{draft.observed_sql}</pre>
          <Button
            variant="secondary"
            disabled={draft.checks.length >= 12 || draft.observed_outcome === 'incorrect'}
            onClick={() => {
              const id = `${prefix}-${counter.current++}`;
              field('checks', [
                ...draft.checks,
                { ...newCheck('sql_result'), value: draft.observed_sql! },
              ]);
              setCheckKeys((keys) => [...keys, id]);
              setExpanded(id);
            }}
          >
            {t('useObservedSql')}
          </Button>
        </details>
      )}
      <details className="reference-metadata">
        <summary>{t('editor.metadata')}</summary>
        <div className="reference-ranges">
          <label className="reference-field">
            {t('caseTitle')}
            <input
              maxLength={160}
              placeholder={draft.question.trim().slice(0, 160) || t('editor.titleHint')}
              value={draft.title}
              onChange={(e) => field('title', e.target.value)}
            />
            <small>{t('editor.titleHint')}</small>
          </label>
          <label className="reference-field">
            {t('suite')}
            <input
              value={draft.suite === 'default' ? '' : (draft.suite ?? '')}
              placeholder={t('cases')}
              maxLength={120}
              onChange={(e) => field('suite', e.target.value)}
            />
          </label>
        </div>
      </details>
      <details className="reference-metadata">
        <summary>{t('advanced')}</summary>
        <div className="reference-extra">
          <div className="reference-ranges">
            <label className="reference-field">
              {t('asOf')}
              <input
                type="date"
                value={draft.as_of ?? ''}
                onChange={(e) => field('as_of', e.target.value || null)}
              />
            </label>
            <label className="reference-field">
              {t('purpose')}
              <select
                value={draft.purpose ?? 'regression'}
                onChange={(e) => field('purpose', e.target.value as ReferenceInput['purpose'])}
              >
                <option value="regression">{t('purposes.regression')}</option>
                <option value="generalization">{t('purposes.generalization')}</option>
              </select>
            </label>
          </div>
          <label className="reference-field">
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
          <label className="reference-field">
            {t('tables')}
            <input
              value={(draft.tables ?? []).join(', ')}
              onChange={(e) => field('tables', split(e.target.value))}
            />
          </label>
          <label className="reference-field">
            {t('refs')}
            <input
              value={(draft.knowledge_refs ?? []).join(', ')}
              onChange={(e) => field('knowledge_refs', split(e.target.value))}
            />
          </label>
          <label className="reference-field">
            {t('replies')}
            <textarea
              rows={2}
              value={(draft.replies ?? []).join('\n')}
              onChange={(e) => field('replies', e.target.value.split('\n'))}
            />
          </label>
          <label className="reference-field">
            {t('notes')}
            <textarea
              rows={2}
              value={draft.notes ?? ''}
              onChange={(e) => field('notes', e.target.value)}
            />
          </label>
        </div>
      </details>
      {draft.reference_source === 'existing_answer' && (
        <p className="field-hint">{t('referenceOnly')}</p>
      )}
      {(error || save.isError) && (
        <p className="form-error" role="alert">
          {error || save.error?.message}
        </p>
      )}
      <footer className="reference-footer">
        <span>{t('editor.configured', { count: draft.checks.length })}</span>
        <div>
          <Button variant="secondary" onClick={onCancel}>
            {t('cancel')}
          </Button>
          <Button type="submit" disabled={save.isPending || disabled}>
            {save.isPending ? t('saving') : (saveLabel ?? t('save'))}
          </Button>
        </div>
      </footer>
    </form>
  );
}
