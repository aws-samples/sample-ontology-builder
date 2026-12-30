import { mostlyFilled, storedColumn, type ColumnFormat } from '../../lib/answer-columns';
import { besideColumn } from '../../lib/answer-values';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer } from '../../lib/questions';

// A table this wide does not fit beside its first columns.
const WIDE = 6;
// Fewer names than this in a row are a sentence, not a list of what to show.
const LISTED = 3;
// Between two names of a list stands a comma, a dot or a short word, and no more.
const BETWEEN = 6;

const escaped = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const plain = (text: string) => text.normalize('NFKC');

/** Where the text names each column: by its name however it is spaced, or by the short form its
 * name gives ("Weighted score (WS)"). A longer name is read before one that begins it. */
function mentions(text: string, columns: string[]) {
  const said = columns
    .flatMap((label, at) => {
      const name = plain(label).trim();
      const short = /\(([A-Z][A-Z0-9]{1,7})\)$/u.exec(name)?.[1] ?? '';
      return [name, short].map((one) => ({ at, said: one }));
    })
    .filter(({ said }) => said.length > 1)
    .toSorted((a, b) => b.said.length - a.said.length);
  const spaced = (name: string) => name.split(/\s*([()])\s*|\s+/u).filter(Boolean);
  const pattern = said.map((one) => `(${spaced(one.said).map(escaped).join('\\s*')})`).join('|');
  if (!pattern) return [];
  return [...plain(text).matchAll(new RegExp(`(?<![\\p{L}\\p{N}])(?:${pattern})`, 'giu'))].map(
    (match) => ({
      at: said[match.slice(1).findIndex((group) => group !== undefined)].at,
      from: match.index,
      to: match.index + match[0].length,
    }),
  );
}

/** Whether the text says any word of a name. One in letters that stand apart begins there. */
function saysWordOf(text: string, name: string): boolean {
  return plain(name)
    .toLowerCase()
    .split(/[^\p{L}\p{N}]+/u)
    .filter(Boolean)
    .some((word) =>
      new RegExp(
        `${/^[\p{Script=Latin}\p{N}]/u.test(word) ? '(?<![\\p{L}\\p{N}])' : ''}${escaped(word)}`,
        'u',
      ).test(text),
    );
}

/**
 * The names of a column the calculation brought along for certain: what the server added to
 * name a value shown beside it, or what the knowledge has as the ID of a record. Null for any
 * other: a unit, a group or a day may be needed to read the figures, or be what was meant.
 */
function broughtAlong(
  answer: Answer,
  index: number,
  snapshot: KnowledgeSnapshot | undefined,
): string[] | null {
  const label = answer.columns[index];
  const of = besideColumn(answer, index);
  if (of !== null) {
    const named = answer.columns[of];
    return [label.startsWith(named) ? label.slice(named.length) : label];
  }
  const stored = storedColumn(answer, index, snapshot);
  return stored?.role === 'identifier'
    ? [
        label,
        stored.label,
        ...stored.synonyms,
        ...Object.values(stored.i18n ?? {}).flatMap((form) => [form.label, ...form.synonyms]),
      ]
    : null;
}

/**
 * The columns a wide table was asked to show, where the question lists them by name and others
 * the calculation brought along stand among them; null where that is not certain, and the
 * table stays as it came. Certain is a list in the question that names every figure of the
 * table and what they belong to, and no word of the others. What a row is about always stays
 * first, and the name of a value beside it.
 */
export function askedColumns(
  answer: Answer,
  formats: ColumnFormat[],
  said: string[],
  snapshot?: KnowledgeSnapshot,
): number[] | null {
  const { columns } = answer;
  if (columns.length < WIDE || new Set(columns).size !== columns.length) return null;
  const figures = columns.flatMap((_, i) =>
    formats[i].kind === 'measure' || formats[i].amount ? [i] : [],
  );
  if (!figures.length) return null;
  for (const text of said) {
    const lists: Set<number>[] = [];
    let end = -Infinity;
    for (const { at, from, to } of mentions(text, columns)) {
      if (from - end > BETWEEN) lists.push(new Set());
      lists.at(-1)!.add(at);
      end = to;
    }
    const list = lists.find(
      (one) => one.size >= LISTED && one.size > figures.length && figures.every((i) => one.has(i)),
    );
    if (!list) continue;
    const asked = columns.flatMap((_, i) => (i === 0 || list.has(i) ? [i] : []));
    const names = (i: number) =>
      asked.includes(besideColumn(answer, i) ?? -1) && mostlyFilled(answer, i);
    const kept = columns.flatMap((_, i) => (asked.includes(i) || names(i) ? [i] : []));
    const extra = columns.flatMap((_, i) => (kept.includes(i) ? [] : [i]));
    const named = asked.map((i) => columns[i]);
    // What the question says besides the names it lists.
    const besides = said
      .map((one) =>
        mentions(one, named).reduce(
          (rest, { from, to }) => rest.slice(0, from) + ' '.repeat(to - from) + rest.slice(to),
          plain(one),
        ),
      )
      .join('\n')
      .toLowerCase();
    // Brought along behind all that was asked, they are in no one's way.
    return extra.length &&
      extra[0] < asked.at(-1)! &&
      extra.every((i) =>
        broughtAlong(answer, i, snapshot)?.every((name) => !saysWordOf(besides, name)),
      )
      ? kept
      : null;
  }
  return null;
}
