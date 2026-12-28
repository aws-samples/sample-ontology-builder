import i18n from '../i18n';

/** What a person writes for the ways SQL compares. */
const SIGN: Record<string, string> = { eq: '=', in: '=', '!=': '≠', '<>': '≠', 'not in': '≠' };
Object.assign(SIGN, { '>=': '≥', '<=': '≤' });

/** A day told as its first moment is that day. */
const day = (value: unknown) =>
  String(value).replace(/^(\d{4}-\d{2}-\d{2})[ T]00:00(:00(\.0+)?)?$/, '$1');

/**
 * How a column's values are kept, for a person: a sign where one says it (≠), and what
 * stands after it. Without a sign the words say it by themselves ("one of A, B").
 */
export function conditionParts(
  op: string,
  values: readonly unknown[],
): { sign: string; words: string } {
  const t = i18n.t.bind(i18n);
  const how = op.trim().toLowerCase();
  const shown = values.map(day);
  const all = shown.join(', ');
  const say = (words: string) => ({ sign: '', words });
  if (how === 'is null') return say(t('project:basis.kept.empty'));
  if (how === 'is not null') return say(t('project:basis.kept.filled'));
  if (how === 'between') return say(shown.join(' ~ '));
  if (how === 'like')
    return say(t('project:basis.kept.with', { value: all.replace(/^%|%$/g, '') }));
  if (how === 'in' && shown.length > 1) return say(t('project:basis.kept.oneOf', { values: all }));
  if (how === 'not in' && shown.length > 1)
    return say(t('project:basis.kept.noneOf', { values: all }));
  return { sign: SIGN[how] ?? op, words: all };
}

/** A condition in one line: its column, and how its values are kept. */
export function conditionWords(column: string, op: string, values: readonly unknown[]): string {
  const { sign, words } = conditionParts(op, values);
  return sign ? `${column} ${sign} ${words}` : `${column}: ${words}`;
}

type Kept = { table: string; column: string; op: string; values: readonly unknown[] };

/**
 * The conditions a period leaves to say: those that only repeat where it starts and ends,
 * both of them on one column, are the period itself.
 */
export function besidePeriod<T extends Kept>(
  conditions: readonly T[],
  period: { start: string; end: string } | null | undefined,
): T[] {
  if (!period) return [...conditions];
  const { start, end } = period;
  const last = new Date(`${end}T00:00:00Z`);
  last.setUTCDate(last.getUTCDate() + 1);
  const after = Number.isNaN(last.getTime()) ? '' : last.toISOString().slice(0, 10);
  const how = (x: Kept) => x.op.trim().toLowerCase();
  const ending = (value: unknown) => day(String(value).replace(/[ T]23:59:59(\.\d+)?$/, ''));
  const starts = (x: Kept) => how(x) === '>=' && day(x.values[0]) === start;
  const ends = (x: Kept) =>
    (how(x) === '<=' && ending(x.values[0]) === end) ||
    (how(x) === '<' && day(x.values[0]) === after);
  const whole = (x: Kept) =>
    (how(x) === 'between' && day(x.values[0]) === start && ending(x.values[1]) === end) ||
    (['=', 'eq'].includes(how(x)) && start === end && day(x.values[0]) === start);
  const paired = (x: Kept, other: (y: Kept) => boolean) =>
    conditions.some((y) => y.table === x.table && y.column === x.column && other(y));
  return conditions.filter(
    (x) => !(whole(x) || (starts(x) && paired(x, ends)) || (ends(x) && paired(x, starts))),
  );
}
