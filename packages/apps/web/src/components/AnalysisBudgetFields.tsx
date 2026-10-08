import { useTranslation } from 'react-i18next';
import { ChevronDown } from 'lucide-react';
import {
  BUDGET_PRESETS,
  budgetBytes,
  budgetDraft,
  estimatedUsd,
  formatBudget,
  formatUsd,
  type BudgetDraft,
  type BudgetUnit,
} from '../lib/budget';
import './analysis-budget.css';

/** Shared inputs for an initial analysis budget and an existing source's settings. */
export function AnalysisBudgetFields({
  value,
  onChange,
  minBytes,
  maxBytes,
  hintId,
}: {
  value: BudgetDraft;
  onChange: (next: BudgetDraft) => void;
  minBytes: number;
  maxBytes: number;
  hintId: string;
}) {
  const { t } = useTranslation('sources');
  const bytes = budgetBytes(value);
  const valid = Number.isFinite(bytes) && bytes >= minBytes && bytes <= maxBytes;
  return (
    <>
      <div className="budget-presets" role="group" aria-label={t('settings.budget.presets')}>
        {BUDGET_PRESETS.filter((preset) => preset >= minBytes && preset <= maxBytes).map(
          (preset) => (
            <button
              key={preset}
              type="button"
              aria-pressed={bytes === preset}
              onClick={() => onChange(budgetDraft(preset))}
            >
              {formatBudget(preset)}
            </button>
          ),
        )}
      </div>
      <div className="budget-input">
        <label className="field">
          {t('settings.budget.amount')}
          <input
            type="number"
            inputMode="decimal"
            min={0}
            step="any"
            value={value.amount}
            aria-describedby={hintId}
            aria-invalid={!valid || undefined}
            onChange={(event) => onChange({ ...value, amount: event.target.value })}
          />
        </label>
        <label className="field">
          {t('settings.budget.unit')}
          <span className="budget-unit-select">
            <select
              aria-label={t('settings.budget.unit')}
              value={value.unit}
              onChange={(event) => onChange({ ...value, unit: event.target.value as BudgetUnit })}
            >
              <option value="GiB">GiB</option>
              <option value="TiB">TiB</option>
            </select>
            <ChevronDown size={16} aria-hidden="true" />
          </span>
        </label>
      </div>
      <p className="budget-estimate" aria-live="polite">
        {valid ? (
          <>
            <strong>
              {t('settings.budget.estimate', { cost: formatUsd(estimatedUsd(bytes)) })}
            </strong>
            <span>{t('settings.budget.estimateNote')}</span>
          </>
        ) : (
          <span className="budget-invalid">
            {t('settings.budget.range', {
              min: formatBudget(minBytes),
              max: formatBudget(maxBytes),
            })}
          </span>
        )}
      </p>
    </>
  );
}
