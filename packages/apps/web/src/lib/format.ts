import i18n, { locale } from '../i18n';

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

/** How a value reads: a number as it is, a share of a whole as a percentage, or the gap of two
 * shares in percentage points. */
export type Reading = 'number' | 'percent' | 'percentage_points' | 'usd';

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

/** A gap of two shares, written as a share is, with its unit in the reader's language where the
 * sign was: "-23.3%" -> "-23.3%p" / "-23.3 pp" / "-23.3ポイント". */
const inPoints = (share: string) => i18n.t('common:points', { value: share.replace(/\s*%$/, '') });

/** Keep the source decimal string for Intl, including values above Number.MAX_SAFE_INTEGER. */
const numericText = (value: string): value is `${number}` => toNumber(value) !== null;

function fractionPlaces(value: number | string) {
  const [mantissa, exponent = '0'] = String(value).trim().toLowerCase().split('e');
  const fraction = (mantissa.split('.')[1] ?? '').replace(/0+$/, '');
  return fraction.length - Number(exponent);
}

/** Format a returned decimal before converting it to a binary JS number. */
export function fullNumber(value: number | string): string {
  if (typeof value === 'string' && !numericText(value)) return value;
  // Keep the engine's notation if the significant fraction exceeds Intl's
  // fixed-point limit (for example 1e-120).
  if (fractionPlaces(value) > 100) return String(value);
  return numberFormat({ maximumFractionDigits: 100 }).format(value);
}

export function usd(value: number | string): string {
  if (typeof value === 'string' && !numericText(value)) return value;
  return numberFormat({
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(value);
}

export function toNumber(value: string | null | undefined): number | null {
  if (value === null || value === undefined || value.trim() === '') return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

/** From here a number is written in a short unit. */
export const SHORT_FROM = 1e5;

/** A short unit is counted in separated digits like any number: 87500000 -> "8,750만". */
export const SHORT = { notation: 'compact', useGrouping: true } as const;

/**
 * Large numbers in the screen's own units, three significant digits:
 * 24799765699 -> "248억" / "248億" / "24.8B"; below 100,000 in full: 9300 -> "9,300";
 * below 1, three significant digits, so no value other than 0 reads as 0: 0.0457 -> "0.0457".
 */
export function compactKo(value: number, reading: Reading = 'number'): string {
  if (reading === 'usd') return usd(value);
  if (reading === 'percentage_points') return inPoints(percentText(value, 3, 0));
  if (reading === 'percent') return percentText(value, 3, 0);
  if (Math.abs(value) >= SHORT_FROM) {
    return numberFormat({ ...SHORT, maximumSignificantDigits: 3 }).format(value);
  }
  if (Number.isInteger(value)) return whole().format(value);
  return Math.abs(value) >= 1 ? decimal().format(value) : significant(3).format(value);
}

/**
 * A large number in full, for text that leaves the screen: 184203100.5 -> "184,203,100.5".
 * Two decimals at most, as the screen writes one: 670896.4000000004 -> "670,896.4".
 */
export function wholeDigits(value: string): string {
  return numericText(value) ? decimal().format(value) : value;
}

/** Full digits with separators, for a tooltip or a table cell. */
export function fullKo(value: number, reading: Reading = 'number'): string {
  if (reading === 'usd') return usd(value);
  if (reading === 'percentage_points') return inPoints(percentText(value, 6, 2));
  if (reading === 'percent') return percentText(value, 6, 2);
  return fullNumber(value);
}

/** Requested precision takes precedence over compact units. The detail view
 * keeps any extra digits the engine supplied, even on an older saved answer. */
export function answerNumber(
  value: string,
  reading: Reading,
  decimals: number | undefined,
  full: boolean,
): string {
  if (!numericText(value)) return value;
  if (decimals != null) {
    if (full && fractionPlaces(value) > 100) return value;
    const gap = reading === 'percentage_points';
    const text = numberFormat({
      style: reading === 'usd' ? 'currency' : reading === 'percent' || gap ? 'percent' : 'decimal',
      currency: 'USD',
      minimumFractionDigits: decimals,
      maximumFractionDigits: full ? 100 : decimals,
    }).format(value);
    return gap ? inPoints(text) : text;
  }
  if (reading === 'usd') return usd(value);
  const n = Number(value);
  if (full) return reading === 'number' ? fullNumber(value) : fullKo(n, reading);
  // Keep short, exact fractions legible in a table. Long fractions can be
  // shortened on the card, with all digits available in the detailed result.
  if (reading === 'number' && Math.abs(n) < SHORT_FROM) {
    if (fractionPlaces(value) <= 6) return fullNumber(value);
    if (Math.abs(n) >= 1) return numberFormat({ maximumFractionDigits: 3 }).format(value);
  }
  return compactKo(n, reading);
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

/** How long ago, in the reader's language ("3일 전", "yesterday"); under a minute, just now
 * (the browser's own words for it are "현재 분", "this minute"). */
export function sinceWhen(iso: string, lang: string, now = Date.now()) {
  let value = (new Date(iso).getTime() - now) / 60_000;
  if (Math.abs(value) < 1) return i18n.t('common:justNow', { lng: lang });
  let unit: Intl.RelativeTimeFormatUnit = 'minute';
  for (const [step, size] of STEPS) {
    unit = step;
    if (Math.abs(value) < size) break;
    value /= size;
  }
  return new Intl.RelativeTimeFormat(lang, { numeric: 'auto' }).format(Math.round(value), unit);
}
