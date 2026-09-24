import { locale } from '../i18n';

const whole = () => new Intl.NumberFormat(locale(), { maximumFractionDigits: 0 });
const decimal = () => new Intl.NumberFormat(locale(), { maximumFractionDigits: 2 });

export function toNumber(value: string | null | undefined): number | null {
  if (value === null || value === undefined || value.trim() === '') return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

/**
 * Large numbers in the screen's own units, three significant digits:
 * 24799765699 -> "248억" / "248億" / "24.8B"; below 100,000 in full: 9300 -> "9,300".
 */
export function compactKo(value: number): string {
  if (Math.abs(value) >= 1e5) {
    return new Intl.NumberFormat(locale(), {
      notation: 'compact',
      maximumSignificantDigits: 3,
    }).format(value);
  }
  return Number.isInteger(value) ? whole().format(value) : decimal().format(value);
}

/** Full digits with separators, for a tooltip or a table cell. */
export function fullKo(value: number): string {
  return Number.isInteger(value) || Math.abs(value) >= 1000
    ? whole().format(value)
    : decimal().format(value);
}

export function percent(share: number): string {
  return `${Math.round(share * 100)}%`;
}
