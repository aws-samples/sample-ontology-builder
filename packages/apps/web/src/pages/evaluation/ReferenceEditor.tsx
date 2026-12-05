import { useMutation, useQueryClient } from '@tanstack/react-query';
import {
  Check,
  ChevronDown,
  Clock3,
  Database,
  ListChecks,
  Plus,
  SlidersHorizontal,
  X,
} from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { TextLimit } from '../../components/TextLimit';
import { withinQuestionLimit } from '../../lib/question-limit';
import {
  evaluationsApi,
  evaluationKeys,
  referenceInput,
  type EvaluationCheck,
  type ReferenceCase,
  type ReferenceInput,
} from '../../lib/evaluations';
import { ReferenceCheckEditor, ReferenceCheckSummary } from './ReferenceCheckEditor';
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
  draftId,
}: {
  projectId: string;
  current?: ReferenceCase;
  seed?: Partial<ReferenceInput>;
  onSaved?: (saved: ReferenceCase) => void;
  onCancel: () => void;
  onDraftSave?: (input: ReferenceInput) => Promise<void>;
  saveLabel?: string;
  disabled?: boolean;
  draftId?: string;
}) {
  const { t } = useTranslation('evaluation');
  const client = useQueryClient();
  const prefix = useId();
  const question = useRef<HTMLTextAreaElement>(null);
  const initial: ReferenceInput = {
    title: '',
    question: '',
    suite: 'default',
    checks: [newCheck('status')],
    reference_source: 'business',
    ...(current ? referenceInput(current) : {}),
    ...seed,
  };
  const draftKey = ['project', projectId, 'reference-editor-draft', draftId ?? ''];
  const [draft, setDraft] = useState<ReferenceInput>(
    () => (draftId && client.getQueryData<ReferenceInput>(draftKey)) || initial,
  );
  const kept = useRef(false);
  const signature = JSON.stringify(draft);
  const initialSignature = JSON.stringify(initial);
  useEffect(() => {
    if (!draftId || kept.current) return;
    const key = ['project', projectId, 'reference-editor-draft', draftId];
    client.setQueryDefaults(['project', projectId, 'reference-editor-draft'], { gcTime: Infinity });
    if (signature === initialSignature) client.removeQueries({ queryKey: key, exact: true });
    else client.setQueryData(key, JSON.parse(signature));
  }, [client, projectId, draftId, signature, initialSignature]);
  const [checkKeys, setCheckKeys] = useState(() => draft.checks.map((_, i) => `${prefix}-${i}`));
  const counter = useRef(draft.checks.length);
  const [expanded, setExpanded] = useState<string | null>(checkKeys[0]);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState('');
  // Kept as typed: a choice may hold spaces, the list is the text split at commas.
  const [accepts, setAccepts] = useState(() => (draft.accepts_clarification ?? []).join(', '));
  const readyCount = draft.checks.filter(checkReady).length;
  const nameOf = (kind: EvaluationCheck['kind']) =>
    t(
      kind === 'latency'
        ? 'editor.responseTime'
        : kind === 'scan_bytes'
          ? 'editor.scanAmount'
          : `types.${kind}`,
    );
  const focusCheck = (id: string) =>
    requestAnimationFrame(() =>
      document
        .getElementById(id)
        ?.querySelector<HTMLElement>(
          '.reference-value textarea, .reference-value input, .reference-value select',
        )
        ?.focus(),
    );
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
    focusCheck(id);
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
      if (draftId) {
        kept.current = true;
        client.removeQueries({ queryKey: draftKey, exact: true });
      }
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
    // Past the limit the question stays as written; TextLimit says how long it is.
    if (!withinQuestionLimit(draft.question)) {
      question.current?.focus();
      return;
    }
    const missing = draft.checks.findIndex((c) => !checkReady(c));
    if (missing >= 0) {
      setExpanded(checkKeys[missing]);
      setError(t('editor.missing', { name: nameOf(draft.checks[missing].kind) }));
      focusCheck(checkKeys[missing]);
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
      {draftId && (
        <div className="reference-draft-notice">
          <span>{t('editor.draftKept')}</span>
          {signature !== initialSignature && (
            <button
              type="button"
              disabled={save.isPending}
              onClick={() => {
                setDraft(initial);
                setAccepts((initial.accepts_clarification ?? []).join(', '));
                setError('');
                setAdding(false);
                const keys = initial.checks.map(() => `${prefix}-${counter.current++}`);
                setCheckKeys(keys);
                setExpanded(keys[0]);
                client.removeQueries({ queryKey: draftKey, exact: true });
              }}
            >
              {t('editor.discardDraft')}
            </button>
          )}
        </div>
      )}
      <div className="reference-question-block">
        <div className="reference-field">
          <div className="reference-section-heading">
            <span className="reference-step" aria-hidden="true">
              01
            </span>
            <label htmlFor={`${prefix}-question`} className="reference-section-title">
              {t('question')}
            </label>
          </div>
          <textarea
            id={`${prefix}-question`}
            ref={question}
            autoFocus
            required
            rows={2}
            placeholder={t('editor.questionPlaceholder')}
            aria-describedby={`${prefix}-question-hint`}
            value={draft.question}
            onChange={(e) => field('question', e.target.value)}
          />
          <TextLimit text={draft.question} />
        </div>
        <p id={`${prefix}-question-hint`}>{t('editor.questionHint')}</p>
      </div>
      <section className="reference-expectation-block" aria-label={t('checks')}>
        <div className="reference-section-heading">
          <span className="reference-step" aria-hidden="true">
            02
          </span>
          <h3 className="reference-section-title">{t('editor.expectation')}</h3>
        </div>
        <p className="reference-section-hint">{t('editor.expectationHint')}</p>
        {draft.checks.map((check, index) => (
          <fieldset
            key={checkKeys[index]}
            id={checkKeys[index]}
            className="reference-criterion"
            data-expanded={expanded === checkKeys[index] || undefined}
          >
            <legend className="visually-hidden">
              {t('editor.criterion', { index: index + 1 })}
            </legend>
            <div className="reference-criterion-head">
              <button
                type="button"
                aria-expanded={expanded === checkKeys[index]}
                aria-controls={`${checkKeys[index]}-body`}
                aria-label={t('editor.configure', { name: nameOf(check.kind) })}
                onClick={() =>
                  setExpanded((id) => (id === checkKeys[index] ? null : checkKeys[index]))
                }
              >
                <span className="criterion-number">{index + 1}</span>
                <span className="reference-criterion-title">
                  <strong>{nameOf(check.kind)}</strong>
                  <ReferenceCheckSummary check={check} />
                </span>
                <ChevronDown size={15} aria-hidden="true" />
              </button>
              <span className="reference-requirement" data-required={check.required || undefined}>
                {t(check.required ? 'required' : 'editor.optional')}
              </span>
              {draft.checks.length > 1 && (
                <button
                  type="button"
                  className="reference-remove"
                  aria-label={t('editor.remove', { name: nameOf(check.kind) })}
                  onClick={() => remove(index)}
                >
                  <X size={15} aria-hidden="true" />
                </button>
              )}
            </div>
            <div id={`${checkKeys[index]}-body`} hidden={expanded !== checkKeys[index]}>
              <ReferenceCheckEditor
                check={check}
                primary={index === 0}
                expanded={expanded === checkKeys[index]}
                onChange={(next) => updateCheck(index, next)}
              />
            </div>
          </fieldset>
        ))}
        <div className="reference-add">
          <div className="reference-add-actions">
            <button
              type="button"
              className="reference-add-trigger"
              aria-haspopup="dialog"
              aria-expanded={adding}
              disabled={draft.checks.length >= 12}
              onClick={() => setAdding((v) => !v)}
            >
              <Plus size={14} aria-hidden="true" />
              {t('editor.add')}
            </button>
            {(['latency', 'scan_bytes'] as const).map((kind) => {
              const exists = draft.checks.some((check) => check.kind === kind);
              const Icon = exists ? Check : kind === 'latency' ? Clock3 : Database;
              return (
                <button
                  type="button"
                  key={kind}
                  className="reference-quick-add"
                  aria-label={t(kind === 'latency' ? 'addLatency' : 'addScan')}
                  disabled={exists || draft.checks.length >= 12}
                  data-added={exists || undefined}
                  onClick={() => add(kind)}
                >
                  <Icon size={14} aria-hidden="true" />
                  {t(kind === 'latency' ? 'editor.responseTime' : 'editor.scanAmount')}
                </button>
              );
            })}
          </div>
          <Dialog
            open={adding}
            onClose={() => setAdding(false)}
            title={t('editor.add')}
            className="reference-add-dialog"
          >
            <div className="reference-add-menu" role="group" aria-label={t('editor.addHint')}>
              <p>{t('editor.addHint')}</p>
              <div>
                {CHECK_KINDS.map((kind) => (
                  <button
                    type="button"
                    key={kind}
                    disabled={
                      (kind === 'latency' || kind === 'scan_bytes') &&
                      draft.checks.some((check) => check.kind === kind)
                    }
                    onClick={() => add(kind)}
                  >
                    <strong>{nameOf(kind)}</strong>
                    <Plus size={15} aria-hidden="true" />
                  </button>
                ))}
              </div>
            </div>
          </Dialog>
        </div>
        <label className="reference-field reference-accepts">
          {t('editor.acceptsClarification')}
          <input
            value={accepts}
            maxLength={700}
            placeholder={t('editor.acceptsClarificationPlaceholder')}
            aria-describedby={`${prefix}-accepts-hint`}
            onChange={(e) => {
              setAccepts(e.target.value);
              field('accepts_clarification', split(e.target.value).filter(Boolean));
            }}
          />
          <small id={`${prefix}-accepts-hint`}>{t('editor.acceptsClarificationHint')}</small>
        </label>
      </section>
      <details className="reference-settings">
        <summary>
          <SlidersHorizontal size={15} aria-hidden="true" />
          <span>{t('editor.settings')}</span>
          <small>{t('editor.optionalSettings')}</small>
          <ChevronDown size={15} aria-hidden="true" />
        </summary>
        <div className="reference-settings-body">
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
                  focusCheck(id);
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
        </div>
      </details>
      {(error || save.isError) && (
        <p className="form-error" role="alert">
          {error || save.error?.message}
        </p>
      )}
      <footer className="reference-footer">
        <span className="reference-completion">
          <ListChecks size={16} aria-hidden="true" />
          {t('editor.progress', { ready: readyCount, total: draft.checks.length })}
        </span>
        <div>
          <Button variant="secondary" onClick={onCancel}>
            {t('cancel')}
          </Button>
          <Button
            type="submit"
            disabled={save.isPending || disabled || !withinQuestionLimit(draft.question)}
          >
            {save.isPending ? t('saving') : (saveLabel ?? t('save'))}
          </Button>
        </div>
      </footer>
    </form>
  );
}
