import { locale } from '../i18n';

/**
 * Every number the screen writes. A zero reads "0", never "-0": Athena keeps the sign of a
 * DOUBLE's zero (a median of -0.0 alone comes back "-0.0"), and a value below zero can
 * round to one.
 */
const numberFormat = (options: Intl.NumberFormatOptions) =>
  new Intl.NumberFormat(locale(), { ...options, signDisplay: 'negative' });

const whole = () => numberFormat({ maximumFractionDigits: 0 });
const decimal = () => numberFormat({ maximumFractionDigits: 2 });
const significant = (digits: number) => numberFormat({ maximumSignificantDigits: digits });

/** How a value reads: a number as it is, or a share of a whole as a percentage. */
export type Reading = 'number' | 'percent';

/**
 * A share as a percentage: `digits` significant digits below 100% (0.0457 -> "4.57%",
 * 0.0003 -> "0.03%"), whole percents from 100% up (12.345 -> "1,235%").
 */
function percentText(share: number, digits: number, fraction: number): string {
  return numberFormat(
    Math.abs(share) >= 1
      ? { style: 'percent', maximumFractionDigits: fraction }
      : { style: 'percent', maximumSignificantDigits: digits },
  ).format(share);
}

export function toNumber(value: string | null | undefined): number | null {
  if (value === null || value === undefined || value.trim() === '') return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

/**
 * Large numbers in the screen's own units, three significant digits:
 * 24799765699 -> "248억" / "248億" / "24.8B"; below 100,000 in full: 9300 -> "9,300";
 * below 1, three significant digits, so no value other than 0 reads as 0: 0.0457 -> "0.0457".
 */
export function compactKo(value: number, reading: Reading = 'number'): string {
  if (reading === 'percent') return percentText(value, 3, 0);
  if (Math.abs(value) >= 1e5) {
    return numberFormat({ notation: 'compact', maximumSignificantDigits: 3 }).format(value);
  }
  if (Number.isInteger(value)) return whole().format(value);
  return Math.abs(value) >= 1 ? decimal().format(value) : significant(3).format(value);
}

/** Full digits with separators, for a tooltip or a table cell. */
export function fullKo(value: number, reading: Reading = 'number'): string {
  if (reading === 'percent') return percentText(value, 6, 2);
  if (Number.isInteger(value) || Math.abs(value) >= 1000) return whole().format(value);
  return Math.abs(value) >= 1 ? decimal().format(value) : significant(6).format(value);
}

export function percent(share: number): string {
  return `${Math.round(share * 100)}%`;
}

const STEPS: [Intl.RelativeTimeFormatUnit, number][] = [
  ['minute', 60],
  ['hour', 24],
  ['day', 30],
  ['month', 12],
  ['year', Infinity],
];

/** How long ago, in the reader's language ("3일 전", "yesterday"). */
export function sinceWhen(iso: string, lang: string, now = Date.now()) {
  let value = (new Date(iso).getTime() - now) / 60_000;
  let unit: Intl.RelativeTimeFormatUnit = 'minute';
  for (const [step, size] of STEPS) {
    unit = step;
    if (Math.abs(value) < size) break;
    value /= size;
  }
  return new Intl.RelativeTimeFormat(lang, { numeric: 'auto' }).format(Math.round(value), unit);
}
