type Entry = { id: string; a: number; b: number; valueA: string; valueB: string };
type Comparison = { key: string; left: string; right: string; tag: string; entries: Entry[] };

// Parse only a final, paired annotation. Earlier parentheses can be part of a metric name.
function annotated(text: string) {
  const trimmed = text.trim();
  const match = /\(([^()]+)\)$|（([^（）]+)）$/u.exec(trimmed);
  if (!match) return null;
  const label = trimmed.slice(0, match.index).trim();
  const tag = (match[1] ?? match[2]).trim();
  return label && tag ? { label, tag } : null;
}

const markers = {
  ko: { title: /^(?:전체\s*)?순위$/u, rank: /^([1-9]\d*)\s*위$/u },
  en: { title: /^(?:overall\s+)?rank(?:ing)?$/iu, rank: /^rank(?:\s+|\s*#\s*)([1-9]\d*)$/iu },
  ja: { title: /^(?:全体)?順位$/u, rank: /^(?:第\s*)?([1-9]\d*)\s*位$/u },
};

const score = /^[+−-]?(?:\d+|[1-9]\d{0,2}(?:,\d{3})+)(?:\.\d+)?$/u;

function ordinal(tag: string) {
  const match = /^([1-9]\d*)(st|nd|rd|th)$/iu.exec(tag);
  if (!match) return null;
  const rank = Number(match[1]);
  const suffix = /1[123]$/u.test(match[1]) ? 'th' : (['th', 'st', 'nd', 'rd'][rank % 10] ?? 'th');
  return match[2].toLowerCase() === suffix ? rank : null;
}

function readCell(text: string, marker: RegExp) {
  const note = annotated(text);
  if (!note) {
    const bare = /\s[#＃]\s*([1-9]\d*)$/u.exec(text.trimEnd());
    if (!bare) return null;
    const value = text.slice(0, bare.index).trim();
    const rank = Number(bare[1]);
    return score.test(value) && Number.isSafeInteger(rank) ? { value, rank, style: 'bare' } : null;
  }
  const { label: value, tag } = note;
  if (!score.test(value)) return null;
  const numbered = /^[#＃]\s*([1-9]\d*)$/u.exec(tag);
  const named = marker.exec(tag);
  const rank =
    numbered || named
      ? Number(numbered?.[1] ?? named?.[1])
      : marker === markers.en.rank
        ? ordinal(tag)
        : null;
  if (rank === null || !Number.isSafeInteger(rank)) return null;
  return { value, rank, style: numbered ? 'numbered' : named ? 'named' : 'ordinal' };
}

/** Only compare explicit ranks. A plain table remains authoritative if even one
 * row is ambiguous. Keep the source order, tied ranks and original score text. */
export function comparisonRanks(headers: string[], rows: string[][]): Comparison | null {
  if (headers.length !== 3 || !rows.length) return null;
  const key = headers[0].trim();
  const left = annotated(headers[1]);
  const right = annotated(headers[2]);
  if (!key || !left || !right) return null;
  const names = [key, left.label, right.label].map((s) => s.normalize().toLowerCase());
  if (new Set(names).size !== names.length) return null;
  const marker = Object.values(markers).find(
    ({ title }) => title.test(left.tag) && title.test(right.tag),
  );
  if (!marker || rankScope(left.tag) !== rankScope(right.tag)) return null;

  const seen = new Set<string>();
  const entries: Entry[] = [];
  let style: string | undefined;
  for (const row of rows) {
    if (row.length !== 3) return null;
    const id = row[0].trim();
    if (!/[\p{L}\p{N}]/u.test(id) || seen.has(id.normalize())) return null;
    seen.add(id.normalize());
    const a = readCell(row[1], marker.rank);
    const b = readCell(row[2], marker.rank);
    if (!a || !b || a.style !== b.style || (style && style !== a.style)) return null;
    style = a.style;
    entries.push({ id, a: a.rank, b: b.rank, valueA: a.value, valueB: b.value });
  }
  return { key, left: left.label, right: right.label, tag: left.tag, entries };
}

// Compare the supplied decimal digits without rounding long values through a float.
function decimal(text: string | null) {
  if (text === null || !score.test(text)) return null;
  const [integer, fraction = ''] = text.replace(/^[+−-]|,/gu, '').split('.');
  const whole = integer.replace(/^0+(?=\d)/u, '');
  const tail = fraction.replace(/0+$/u, '');
  const negative = /^[−-]/u.test(text) && (whole !== '0' || tail !== '');
  return (negative ? '-' : '') + whole + '.' + tail;
}

// Keep a plain rank distinct from one explicitly computed on the full population.
function rankScope(tag: string) {
  return tag
    .trim()
    .replace(/^の/u, '')
    .replace(/\s+/gu, '')
    .toLowerCase()
    .replace(/ranking$/u, 'rank');
}

function ranksFor(columns: string[], measure: string) {
  return columns.filter((label) => {
    if (!label.startsWith(measure)) return false;
    const suffix = label.slice(measure.length);
    if (/^の?(?:全体)?順位$/u.test(suffix)) return true;
    return /^\s/u.test(suffix) && Object.values(markers).some((m) => m.title.test(suffix.trim()));
  });
}

/** The measures of a table that each stand beside their own rank ("Score", "Score rank"). */
export const rankedMeasures = (columns: string[]) =>
  columns.filter((measure) => ranksFor(columns, measure).length === 1);

/** The figure a rank belongs to, by its name ("Score rank", "Score"), where the rows put in
 * order by that rank run one way along it: from the highest, or from the lowest. */
export function rankedMeasure(columns: string[], rows: (string | null)[][], rank: number) {
  const [measure, ...others] = columns.flatMap((label, i) => {
    const ranks = ranksFor(columns, label);
    return ranks.length === 1 && ranks[0] === columns[rank] ? [i] : [];
  });
  if (measure === undefined || others.length) return null;
  const values = rows.map((row) => (row[measure] === null ? NaN : Number(row[measure])));
  const runs = (way: 1 | -1) =>
    values.every((value, i) => i === 0 || (value - values[i - 1]) * way >= 0);
  const [down, up] = [runs(-1), runs(1)];
  return down === up ? null : { at: measure, lowest: up };
}

/** The whole comparison must trace to one table, even if a different source
 * agrees with just one row, one measure, or one of the two rankings. */
export function supportedRanks(
  { key, left, right, tag, entries }: Comparison,
  sources: { columns: string[]; rows: (string | null)[][] }[],
): Comparison | false {
  if (!entries.length || new Set(entries.map((e) => e.id)).size !== entries.length) return false;
  let found: Comparison | false = false;
  for (const { columns, rows } of sources) {
    if (rows.length !== entries.length) continue;
    const refs = [key, left, right].map((label) => columns.indexOf(label));
    if (refs.includes(-1)) continue;
    const [id, a, b] = refs;
    const data = new Map(rows.map((row) => [row[id], row]));
    if (data.size !== entries.length || !entries.every((e) => data.has(e.id))) continue;
    const ra = ranksFor(columns, left);
    const rb = ranksFor(columns, right);
    if (!ra.length || !rb.length) continue;
    if (found || ra.length !== 1 || rb.length !== 1 || new Set(columns).size !== columns.length)
      return false;
    const aTag = ra[0].slice(left.length).trim().replace(/^の/u, '');
    const bTag = rb[0].slice(right.length).trim().replace(/^の/u, '');
    // The report may abbreviate two whole-population ranks. Keep the
    // source qualifier on screen. Never add that claim to unqualified data.
    const scope = rankScope(aTag);
    if (scope !== rankScope(bTag)) return false;
    const bare = scope.replace(/^(?:overall|전체|全体)/u, '');
    if (rankScope(tag) !== scope && rankScope(tag) !== bare) return false;
    const rankA = columns.indexOf(ra[0]);
    const rankB = columns.indexOf(rb[0]);
    if (new Set([...refs, rankA, rankB]).size !== 5) return false;
    for (const e of entries) {
      const row = data.get(e.id)!;
      const scoreA = decimal(e.valueA);
      const scoreB = decimal(e.valueB);
      if (
        row.length !== columns.length ||
        !scoreA ||
        !scoreB ||
        decimal(row[a]) !== scoreA ||
        decimal(row[b]) !== scoreB ||
        ![e.a, e.b].every((rank) => Number.isSafeInteger(rank) && rank > 0) ||
        row[rankA] !== String(e.a) ||
        row[rankB] !== String(e.b)
      )
        return false;
    }
    found = { key, left, right, tag: aTag, entries };
  }
  return found;
}
