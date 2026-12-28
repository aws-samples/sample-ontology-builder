/**
 * A question back as it is written: what it asks first, a line at a time, then its points, each
 * on a line that begins with its number, one more than the point before it. Nothing else is a
 * point: a number in brackets inside a sentence stays in its sentence, and a line that only
 * happens to begin with a figure has no other before or after it to be counted with.
 *
 * Every part is a stretch of the text itself, from `start` to `end`. Laid end to end they are the
 * text, so nothing of it is changed or lost by how it is drawn.
 */

type Stretch = { start: number; end: number };
export type AskedPoint = Stretch & {
  /** Where the point's own words begin: before it stand its number and the space after it. */
  words: number;
};
export type AskedPart =
  (Stretch & { kind: 'line' }) | (Stretch & { kind: 'points'; points: AskedPoint[] });

/** "1. ", "1) ", "(1) ", and the full-width "１．" that needs no space after it. */
const NUMBERED = /^\s*[(（]?([0-9０-９]{1,2})(?:[.)]\s+|[．）、]\s*)(?=\S)/u;

const numberOf = (line: string) => {
  const found = NUMBERED.exec(line);
  return found ? { value: Number(found[1].normalize('NFKC')), length: found[0].length } : undefined;
};

export function askedParts(text: string): AskedPart[] {
  // Each line with the break that ends it.
  const lines = text.match(/[^\n]*\n|[^\n]+$/gu) ?? [];
  const numbers = lines.map(numberOf);
  const comes = (value: number, after: number) =>
    numbers.slice(after + 1).some((number) => number?.value === value);
  const parts: AskedPart[] = [];
  let at = 0;
  let count = 0;
  lines.forEach((line, index) => {
    const start = at;
    const end = start + line.length;
    at = end;
    const last = parts.at(-1);
    const list = last?.kind === 'points' ? last : undefined;
    const number = numbers[index];
    const begins = number && (number.value === 1 || comes(number.value + 1, index));
    if (number && (list ? number.value === count + 1 : begins)) {
      const point = { start, end, words: start + number.length };
      count = number.value;
      if (list) {
        list.points.push(point);
        list.end = end;
      } else parts.push({ kind: 'points', start, end, points: [point] });
      return;
    }
    // A line under a point, indented or before the next one, is more of that point. An empty
    // line is only the space it leaves, which the page sets itself.
    if (list && (!line.trim() || /^\s/u.test(line) || comes(count + 1, index))) {
      list.points.at(-1)!.end = end;
      list.end = end;
    } else if (last && !line.trim()) last.end = end;
    else parts.push({ kind: 'line', start, end });
  });
  return parts;
}

/** What is asked before its points: the name of the choices that stand under them all. */
export function askedLead(text: string): string {
  const points = askedParts(text).find((part) => part.kind === 'points');
  return (points && text.slice(0, points.start).trim()) || text;
}
