import { Database, Hash, MessageCircle, SlidersHorizontal, Text } from 'lucide-react';
import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { EvaluationCheck } from '../../lib/evaluations';
import { CHECK_KINDS, NUMERIC_KINDS, PRIMARY_KINDS, newCheck } from './reference-form';

const TYPES = {
  status: { icon: MessageCircle, name: 'behavior', hint: 'behaviorHint' },
  rubric: { icon: Text, name: 'meaning', hint: 'meaningHint' },
  number: { icon: Hash, name: 'number', hint: 'numberHint' },
  sql_result: { icon: Database, name: 'sql', hint: 'sqlHint' },
} as const;
const STATUSES = [
  'answered',
  'needs_clarification',
  'not_answerable',
  'split',
  'cancelled',
] as const;

export function ReferenceCheckEditor({
  check,
  primary,
  expanded,
  onChange,
}: {
  check: EvaluationCheck;
  primary: boolean;
  expanded: boolean;
  onChange: (check: EvaluationCheck) => void;
}) {
  const { t } = useTranslation('evaluation');
  const drafts = useRef(new Map<EvaluationCheck['kind'], EvaluationCheck>());
  const [other, setOther] = useState(!PRIMARY_KINDS.some((k) => k === check.kind));
  const chooseKind = (kind: EvaluationCheck['kind']) => {
    drafts.current.set(check.kind, check);
    onChange(drafts.current.get(kind) ?? newCheck(kind));
  };
  if (!expanded) return null;
  const hasPrimary = PRIMARY_KINDS.some((k) => k === check.kind);
  return (
    <div className="reference-criterion-body">
      {primary ? (
        <>
          <div className="reference-intents" role="group" aria-label={t('editor.expectation')}>
            {PRIMARY_KINDS.map((kind) => {
              const option = TYPES[kind];
              const Icon = option.icon;
              return (
                <button
                  type="button"
                  key={kind}
                  aria-pressed={kind === check.kind}
                  onClick={() => {
                    chooseKind(kind);
                    setOther(false);
                  }}
                >
                  <Icon size={18} aria-hidden="true" />
                  <strong>{t(`editor.${option.name}`)}</strong>
                  <span>{t(`editor.${option.hint}`)}</span>
                </button>
              );
            })}
          </div>
          <button
            type="button"
            className="reference-other"
            aria-expanded={other || !hasPrimary}
            onClick={() => setOther((v) => !v)}
          >
            <SlidersHorizontal size={13} aria-hidden="true" />
            {t('editor.other')}
          </button>
        </>
      ) : null}
      {(!primary || other || !hasPrimary) && (
        <label className="reference-field">
          {t('kind')}
          <select
            value={check.kind}
            onChange={(e) => chooseKind(e.target.value as EvaluationCheck['kind'])}
          >
            {CHECK_KINDS.map((kind) => (
              <option key={kind} value={kind}>
                {t(`types.${kind}`)}
              </option>
            ))}
          </select>
        </label>
      )}
      <CheckValue key={check.kind} check={check} onChange={onChange} />
      <details className="reference-check-options">
        <summary>{t('editor.options')}</summary>
        <div className="reference-options-body">
          <label className="reference-checkbox">
            <input
              type="checkbox"
              checked={check.required}
              onChange={(e) => onChange({ ...check, required: e.target.checked })}
            />
            {t('required')}
          </label>
          {check.kind === 'sql_result' && (
            <label className="reference-field">
              {t('ordered')}
              <select
                value={check.ordered == null ? 'auto' : check.ordered ? 'ordered' : 'unordered'}
                onChange={(e) =>
                  onChange({
                    ...check,
                    ordered: e.target.value === 'auto' ? null : e.target.value === 'ordered',
                  })
                }
              >
                <option value="auto">{t('orderPolicy.auto')}</option>
                <option value="ordered">{t('orderPolicy.ordered')}</option>
                <option value="unordered">{t('orderPolicy.unordered')}</option>
              </select>
            </label>
          )}
          {NUMERIC_KINDS.includes(check.kind) && (
            <div className="reference-ranges">
              <label className="reference-field">
                {t('tolerance')}
                <input
                  type="number"
                  min={0}
                  step="any"
                  value={check.tolerance}
                  onChange={(e) => onChange({ ...check, tolerance: Number(e.target.value) })}
                />
              </label>
              {check.kind === 'number' && (
                <label className="reference-field">
                  {t('column')}
                  <input
                    value={check.column}
                    onChange={(e) => onChange({ ...check, column: e.target.value })}
                  />
                </label>
              )}
            </div>
          )}
          {(check.kind === 'rubric' || check.kind === 'semantic') && (
            <>
              <label className="reference-field">
                {t('threshold')}
                <input
                  type="number"
                  min={0}
                  max={1}
                  step={0.05}
                  value={check.threshold}
                  onChange={(e) => onChange({ ...check, threshold: Number(e.target.value) })}
                />
              </label>
              <p className="field-hint">{t('semantics')}</p>
            </>
          )}
        </div>
      </details>
    </div>
  );
}

function CheckValue({
  check,
  onChange,
}: {
  check: EvaluationCheck;
  onChange: (c: EvaluationCheck) => void;
}) {
  const { t } = useTranslation('evaluation');
  if (check.kind === 'status')
    return (
      <label className="reference-field reference-value">
        {t('editor.actionLabel')}
        <select value={check.value} onChange={(e) => onChange({ ...check, value: e.target.value })}>
          {STATUSES.map((s) => (
            <option key={s} value={s}>
              {t(`answerStatus.${s}`)}
            </option>
          ))}
        </select>
      </label>
    );
  if (NUMERIC_KINDS.includes(check.kind)) return <NumberValue check={check} onChange={onChange} />;
  const label =
    check.kind === 'sql_result'
      ? 'sqlLabel'
      : check.kind === 'contains'
        ? 'includeLabel'
        : check.kind === 'not_contains'
          ? 'excludeLabel'
          : check.kind === 'semantic'
            ? 'semanticLabel'
            : 'meaningLabel';
  return (
    <div className="reference-value">
      <label className="reference-field">
        {t(`editor.${label}`)}
        {check.kind === 'contains' || check.kind === 'not_contains' ? (
          <input
            value={check.value}
            onChange={(e) => onChange({ ...check, value: e.target.value })}
          />
        ) : (
          <textarea
            className={check.kind === 'sql_result' ? 'reference-sql' : undefined}
            rows={check.kind === 'sql_result' ? 4 : 3}
            value={check.value}
            placeholder={
              check.kind === 'sql_result' ? 'SELECT … FROM …' : t('editor.meaningPlaceholder')
            }
            spellCheck={check.kind !== 'sql_result'}
            onChange={(e) => onChange({ ...check, value: e.target.value })}
          />
        )}
      </label>
      {check.kind === 'sql_result' && <p className="field-hint">{t('editor.sqlHintDetail')}</p>}
    </div>
  );
}

function NumberValue({
  check,
  onChange,
}: {
  check: EvaluationCheck;
  onChange: (c: EvaluationCheck) => void;
}) {
  const { t } = useTranslation('evaluation');
  const performance = check.kind === 'latency' || check.kind === 'scan_bytes';
  const [range, setRange] = useState(
    !performance &&
      check.minimum !== check.maximum &&
      (check.minimum != null || check.maximum != null),
  );
  const remembered = useRef<{
    exact?: number | null;
    range?: Pick<EvaluationCheck, 'minimum' | 'maximum'>;
  }>({});
  const number = (s: string) => (s === '' ? null : Number(s));
  const changeMode = (next: boolean) => {
    if (next === range) return;
    if (range) {
      remembered.current.range = { minimum: check.minimum, maximum: check.maximum };
      const exact = remembered.current.exact ?? null;
      onChange({ ...check, minimum: exact, maximum: exact });
    } else {
      remembered.current.exact = check.minimum ?? null;
      onChange({
        ...check,
        ...(remembered.current.range ?? { minimum: check.minimum, maximum: check.maximum }),
      });
    }
    setRange(next);
  };
  // Legacy lower bounds remain visible and editable rather than being silently removed.
  const hasLowerPerformanceBound = performance && check.minimum != null;
  return (
    <div className="reference-value">
      {!performance && (
        <div className="reference-range-mode" role="group" aria-label={t('editor.number')}>
          <button type="button" aria-pressed={!range} onClick={() => changeMode(false)}>
            {t('editor.exact')}
          </button>
          <button type="button" aria-pressed={range} onClick={() => changeMode(true)}>
            {t('editor.range')}
          </button>
        </div>
      )}
      {range || hasLowerPerformanceBound ? (
        <div className="reference-ranges">
          {(['minimum', 'maximum'] as const).map((key) => (
            <label key={key} className="reference-field">
              {t(key)}
              <input
                type="number"
                step="any"
                value={check[key] ?? ''}
                onChange={(e) => onChange({ ...check, [key]: number(e.target.value) })}
              />
            </label>
          ))}
        </div>
      ) : (
        <label className="reference-field">
          {performance
            ? t(check.kind === 'latency' ? 'editor.maximumTime' : 'editor.maximumScan')
            : t('editor.expectedNumber')}
          <input
            type="number"
            step="any"
            placeholder={performance ? '5000' : '125'}
            value={(performance ? check.maximum : check.minimum) ?? ''}
            onChange={(e) => {
              const value = number(e.target.value);
              onChange(
                performance
                  ? { ...check, maximum: value }
                  : { ...check, minimum: value, maximum: value },
              );
            }}
          />
        </label>
      )}
    </div>
  );
}
