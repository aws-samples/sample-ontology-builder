import { Database, Hash, MessageCircle, SlidersHorizontal, Text } from 'lucide-react';
import { useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { EvaluationCheck } from '../../lib/evaluations';
import { CHECK_KINDS, NUMERIC_KINDS, PRIMARY_KINDS, checkReady, newCheck } from './reference-form';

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

export function ReferenceCheckSummary({ check }: { check: EvaluationCheck }) {
  const { t, i18n } = useTranslation('evaluation');
  const format = new Intl.NumberFormat(i18n.resolvedLanguage, { maximumSignificantDigits: 8 });
  const value = (n: number) => {
    if (check.kind === 'latency')
      return t('editor.secondsValue', { value: format.format(n / 1000) });
    if (check.kind === 'scan_bytes') {
      const divisor = n >= 1024 ** 3 ? 1024 ** 3 : n >= 1024 ** 2 ? 1024 ** 2 : 1;
      return `${format.format(n / divisor)} ${divisor === 1 ? 'bytes' : divisor === 1024 ** 2 ? 'MiB' : 'GiB'}`;
    }
    if (check.kind === 'row_count') return t('editor.rowsValue', { value: format.format(n) });
    return format.format(n);
  };
  let summary = check.value.trim();
  const ready = checkReady(check);
  if (!ready) summary = t('editor.notSet');
  else if (check.kind === 'status') {
    const status = STATUSES.find((value) => value === check.value);
    summary = status ? t(`answerStatus.${status}`) : check.value;
  } else if (NUMERIC_KINDS.includes(check.kind)) {
    const { minimum, maximum } = check;
    summary =
      minimum != null && maximum != null
        ? minimum === maximum
          ? value(minimum)
          : t('editor.between', { min: value(minimum), max: value(maximum) })
        : minimum != null
          ? t('editor.atLeast', { value: value(minimum) })
          : t('editor.atMost', { value: value(maximum!) });
  }
  return (
    <span className="reference-criterion-summary" data-empty={!ready || undefined} title={summary}>
      {summary}
    </span>
  );
}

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
  const [other, setOther] = useState(false);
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
                </button>
              );
            })}
          </div>
          {hasPrimary && (
            <p className="reference-intent-hint">
              {t(`editor.${TYPES[check.kind as keyof typeof TYPES].hint}`)}
            </p>
          )}
        </>
      ) : null}
      {(other || (primary && !hasPrimary)) && (
        <label className="reference-field reference-kind-field">
          {t('kind')}
          <select
            value={check.kind}
            onChange={(e) => chooseKind(e.target.value as EvaluationCheck['kind'])}
          >
            {CHECK_KINDS.map((kind) => (
              <option key={kind} value={kind}>
                {t(
                  kind === 'latency'
                    ? 'editor.responseTime'
                    : kind === 'scan_bytes'
                      ? 'editor.scanAmount'
                      : `types.${kind}`,
                )}
              </option>
            ))}
          </select>
        </label>
      )}
      <CheckValue key={check.kind} check={check} onChange={onChange} />
      <div className="reference-check-tools">
        <button
          type="button"
          className="reference-other"
          aria-expanded={other || (primary && !hasPrimary)}
          onClick={() => setOther((v) => !v)}
        >
          <SlidersHorizontal size={13} aria-hidden="true" />
          {t(primary ? 'editor.other' : 'editor.changeType')}
        </button>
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
                  {check.kind === 'latency'
                    ? ' (ms)'
                    : check.kind === 'scan_bytes'
                      ? ' (bytes)'
                      : ''}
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
  if (check.kind === 'latency' || check.kind === 'scan_bytes')
    return <PerformanceValue check={check} onChange={onChange} />;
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
  const [range, setRange] = useState(
    check.minimum !== check.maximum && (check.minimum != null || check.maximum != null),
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
  return (
    <div className="reference-value">
      <div className="reference-range-mode" role="group" aria-label={t('editor.number')}>
        <button type="button" aria-pressed={!range} onClick={() => changeMode(false)}>
          {t('editor.exact')}
        </button>
        <button type="button" aria-pressed={range} onClick={() => changeMode(true)}>
          {t('editor.range')}
        </button>
      </div>
      {range ? (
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
          {t('editor.expectedNumber')}
          <input
            type="number"
            step="any"
            placeholder="125"
            value={check.minimum ?? ''}
            onChange={(e) => {
              const value = number(e.target.value);
              onChange({ ...check, minimum: value, maximum: value });
            }}
          />
        </label>
      )}
    </div>
  );
}

function PerformanceValue({
  check,
  onChange,
}: {
  check: EvaluationCheck;
  onChange: (check: EvaluationCheck) => void;
}) {
  const { t } = useTranslation('evaluation');
  const id = useId();
  const latency = check.kind === 'latency';
  const [unit, setUnit] = useState(
    latency ? 1000 : (check.maximum ?? 0) >= 1024 ** 3 ? 1024 ** 3 : 1024 ** 2,
  );
  const units = latency
    ? [
        { value: 1000, label: t('editor.seconds') },
        { value: 1, label: 'ms' },
      ]
    : [
        { value: 1024 ** 2, label: 'MiB' },
        { value: 1024 ** 3, label: 'GiB' },
        { value: 1, label: 'bytes' },
      ];
  const presets = latency ? [5000, 10000, 30000] : [100 * 1024 ** 2, 1024 ** 3, 10 * 1024 ** 3];
  const label = t(latency ? 'editor.responseLimit' : 'editor.scanLimit');
  return (
    <div className="reference-value reference-performance-value">
      <div className="reference-performance-fields">
        {check.minimum != null && (
          <div className="reference-field">
            <label htmlFor={`${id}-minimum`}>{t('minimum')}</label>
            <div className="reference-unit-input">
              <input
                id={`${id}-minimum`}
                type="number"
                min={0}
                step="any"
                inputMode="decimal"
                value={check.minimum / unit}
                onChange={(e) =>
                  onChange({
                    ...check,
                    minimum: e.target.value === '' ? null : Number(e.target.value) * unit,
                  })
                }
              />
              <span>{units.find((u) => u.value === unit)!.label}</span>
            </div>
          </div>
        )}
        <div className="reference-field">
          <label htmlFor={`${id}-maximum`}>{label}</label>
          <div className="reference-unit-input">
            <input
              id={`${id}-maximum`}
              type="number"
              min={0}
              step="any"
              inputMode="decimal"
              placeholder={latency ? String(5000 / unit) : String(1024 ** 3 / unit)}
              value={check.maximum == null ? '' : check.maximum / unit}
              onChange={(e) =>
                onChange({
                  ...check,
                  maximum: e.target.value === '' ? null : Number(e.target.value) * unit,
                })
              }
            />
            <select
              aria-label={t('editor.unitFor', { name: label })}
              value={unit}
              onChange={(e) => setUnit(Number(e.target.value))}
            >
              {units.map((u) => (
                <option key={u.value} value={u.value}>
                  {u.label}
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>
      <div className="reference-presets" role="group" aria-label={t('editor.quickValues')}>
        {presets.map((value) => (
          <button
            type="button"
            key={value}
            aria-pressed={check.maximum === value}
            onClick={() => onChange({ ...check, maximum: value })}
          >
            {latency
              ? t('editor.secondsValue', { value: value / 1000 })
              : value < 1024 ** 3
                ? `${value / 1024 ** 2} MiB`
                : `${value / 1024 ** 3} GiB`}
          </button>
        ))}
      </div>
    </div>
  );
}
