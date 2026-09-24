const whole = new Intl.NumberFormat('ko', { maximumFractionDigits: 0 });
const decimal = new Intl.NumberFormat('ko', { maximumFractionDigits: 2 });

export function toNumber(value: string | null | undefined): number | null {
  if (value === null || value === undefined || value.trim() === '') return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

/** 24799765699 -> "248억", 3156594562 -> "31.6억", 9300 -> "9,300". */
export function compactKo(value: number): string {
  const abs = Math.abs(value);
  if (abs >= 1e12) return `${decimal.format(value / 1e12)}조`;
  if (abs >= 1e8) return `${decimal.format(Number((value / 1e8).toPrecision(3)))}억`;
  if (abs >= 1e5) return `${decimal.format(Number((value / 1e4).toPrecision(3)))}만`;
  return Number.isInteger(value) ? whole.format(value) : decimal.format(value);
}

/** Full digits with separators, for a tooltip or a table cell. */
export function fullKo(value: number): string {
  return Number.isInteger(value) || Math.abs(value) >= 1000
    ? whole.format(value)
    : decimal.format(value);
}

export function percent(share: number): string {
  return `${Math.round(share * 100)}%`;
}
