import { locale } from '../i18n';

export const GIB = 1024 ** 3;
export const TIB = 1024 ** 4;

/**
 * Athena's on-demand list price for what a query scans, $5 per TB, read here per TiB.
 * Only an estimate of what an analysis may cost at most: a run may stop well short of
 * its budget, the profile can pass it by a little (the analysis says by how much), and
 * a region or an agreement may price it otherwise.
 */
export const ATHENA_USD_PER_TIB = 5;

export type BudgetUnit = 'GiB' | 'TiB';

export const UNIT_BYTES: Record<BudgetUnit, number> = { GiB: GIB, TiB: TIB };

/** The budgets offered at a click; any other in range is typed. */
export const BUDGET_PRESETS = [100 * GIB, 500 * GIB, TIB, 2 * TIB, 5 * TIB, 10 * TIB];

export function estimatedUsd(bytes: number): number {
  return (bytes / TIB) * ATHENA_USD_PER_TIB;
}

export function formatUsd(usd: number): string {
  return `$${usd.toLocaleString(locale(), {
    minimumFractionDigits: 0,
    maximumFractionDigits: usd < 10 ? 2 : 0,
  })}`;
}

/** A budget in the unit it reads best in: TiB from 1 TiB up, GiB below. */
export function inUnit(bytes: number): { amount: number; unit: BudgetUnit } {
  const unit: BudgetUnit = bytes >= TIB ? 'TiB' : 'GiB';
  return { amount: Math.round((bytes / UNIT_BYTES[unit]) * 100) / 100, unit };
}

export function formatBudget(bytes: number): string {
  const { amount, unit } = inUnit(bytes);
  return `${amount.toLocaleString(locale(), { maximumFractionDigits: 2 })} ${unit}`;
}

export type BudgetDraft = { amount: string; unit: BudgetUnit };

export function budgetDraft(bytes: number): BudgetDraft {
  const shown = inUnit(bytes);
  return { amount: String(shown.amount), unit: shown.unit };
}

export function budgetBytes(draft: BudgetDraft): number {
  return draft.amount.trim() === ''
    ? NaN
    : Math.round(Number(draft.amount) * UNIT_BYTES[draft.unit]);
}
