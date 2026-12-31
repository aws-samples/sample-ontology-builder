/**
 * What a query says each of its output columns is, read from its structure and never from a
 * name: an amount it counts, adds up or works out, or a column as it is stored, followed
 * through the queries it reads from. An integer's type alone does not say: a count is one, and
 * so is the number of an order. What is not certain is null.
 */
export type SqlOutput = 'amount' | { table: string; column: string } | null;

/** A word or a sign, or all that stands between two parentheses. */
type Part = string | Part[];
type Source = { alias: string; table?: string; query?: Query | null };
type Query = { items: { name: string; parts: Part[] }[]; sources: Source[]; named: Named };
/** The queries a name stands for where one is read (WITH). */
type Named = ReadonlyMap<string, Query | null>;
/** `number`: one written in the SQL, which says nothing of what it stands beside. */
type Said = SqlOutput | 'number';

const TOKEN =
  /--[^\n]*|\/\*[\s\S]*?\*\/|'(?:[^']|'')*'|"(?:[^"]|"")*"|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|[\p{L}_][\p{L}\p{N}_$]*|\S/gu;

const set = (words: string) => new Set(words.split(' '));
// Functions that give a number of things, or a place among them.
const RANKS = set('cume_dist dense_rank ntile percent_rank rank row_number');
const COUNTS = set(
  'approx_distinct avg cardinality count count_if date_diff dense_rank ntile rank row_number sum',
);
// Functions that give back a value they were given: the first one says what it is.
const KEEPS = set(
  'abs any_value arbitrary cast ceil ceiling first_value floor lag last_value lead max max_by min min_by nullif round try try_cast',
);
// Functions that give back one of the values they were given.
const EITHER = set('coalesce greatest least');
const CLAUSES = set('where group having order limit offset window fetch');
const UNIONS = set('union intersect except');
const JOINS = set('join inner left right full outer cross natural');
// No answer's SQL nests this deep: a name that leads back to itself stops here.
const DEEPEST = 24;

const word = (part: Part | undefined) => (typeof part === 'string' ? part.toLowerCase() : '');
const isName = (part: Part | undefined): part is string =>
  typeof part === 'string' && /^["\p{L}_]/u.test(part);
const nameOf = (part: Part | undefined) =>
  word(part).startsWith('"') ? word(part).slice(1, -1).replaceAll('""', '"') : word(part);

function nested(sql: string): Part[] | null {
  const open: Part[][] = [[]];
  for (const [token] of sql.matchAll(TOKEN)) {
    if (token.startsWith('--') || token.startsWith('/*') || token === ';') continue;
    if (token === '(') open.push([]);
    else if (token !== ')') open[open.length - 1].push(token);
    else {
      const closed = open.pop()!;
      if (!open.length) return null;
      open[open.length - 1].push(closed);
    }
  }
  return open.length === 1 ? open[0] : null;
}

function split(parts: Part[], at: (part: Part) => boolean): Part[][] {
  const found: Part[][] = [[]];
  for (const part of parts) {
    if (at(part)) found.push([]);
    else found[found.length - 1].push(part);
  }
  return found.filter((some) => some.length);
}
const listed = (parts: Part[]) => split(parts, (part) => part === ',');
/** `*` or `t.*`: columns it does not list. */
const isEvery = (item: { parts: Part[] }) => item.parts.at(-1) === '*';

/**
 * A query's columns under the names a list gives them ("AS q (n, code)"), by their places:
 * what each was called inside is gone. Nothing is known of them where the places cannot be
 * told: another number of names, more than a name in one, or a `*`, which counts no columns.
 */
function renamed(query: Query | null, list: Part | undefined): Query | null {
  if (list === undefined) return query;
  const names = Array.isArray(list) ? listed(list) : [];
  if (
    names.length !== query?.items.length ||
    query.items.some(isEvery) ||
    names.some((one) => one.length > 1)
  )
    return null;
  return {
    ...query,
    items: query.items.map((item, i) => ({ ...item, name: nameOf(names[i][0]) })),
  };
}

function sourceOf(from: Part[], named: Named): Source {
  let at = 0;
  while (from[at + 1] === '.') at += 2;
  const [first, after] = [from[at], from.slice(at + 1)];
  const own = nameOf(first);
  const alias = nameOf(after.filter(isName).at(-1)) || own;
  const query = Array.isArray(first) ? queryOf(first, named) : at ? undefined : named.get(own);
  if (query === undefined)
    // A stored table, but not where its columns are named again or a function (unnest) gives
    // them: which is which, only the database knows.
    return after.some(Array.isArray) ? { alias, query: null } : { alias, table: own };
  // After its alias a list, and no more: match_recognize gives columns of its own.
  const [, list, more] = word(after[0]) === 'as' ? after.slice(1) : after;
  return { alias, query: more === undefined ? renamed(query, list) : null };
}

/** What is selected and the name it is given, with "as" or without. */
function itemOf(item: Part[]): Query['items'][number] {
  const [before, last] = [item.at(-2), item.at(-1)];
  // What stands before a bare name ends an expression: a name, a number or a parenthesis.
  const ended = Array.isArray(before) || isName(before) || /^\d/.test(word(before));
  const bare = isName(last) && word(last) !== 'end' && ended;
  const words = word(before) === 'as' ? 2 : bare ? 1 : 0;
  return { name: nameOf(last), parts: item.slice(0, item.length - words) };
}

function queryOf(all: Part[], outer: Named): Query | null {
  let parts = all;
  const named = new Map(outer);
  if (word(parts[0]) === 'with') {
    let at = 1;
    do {
      const [name, next] = parts.slice(at, at + 2);
      const list = Array.isArray(next) ? next : undefined;
      at += list ? 2 : 1;
      const [as, body] = parts.slice(at, at + 2);
      if (word(as) !== 'as' || !Array.isArray(body)) return null;
      named.set(nameOf(name), renamed(queryOf(body, named), list));
      at += 3;
    } while (parts[at - 1] === ',');
    parts = parts.slice(at - 1);
  }
  if (parts.length === 1 && Array.isArray(parts[0])) return queryOf(parts[0], named);
  if (word(parts[0]) !== 'select' || parts.some((part) => UNIONS.has(word(part)))) return null;
  const from = parts.findIndex((part) => word(part) === 'from');
  const ahead = (some: Part[]) => {
    const end = some.findIndex((part) => CLAUSES.has(word(part)));
    return end < 0 ? some : some.slice(0, end);
  };
  // One that reads no table gives what is written in it: "SELECT (SELECT count(*) FROM t) AS n".
  const given = from < 0 ? ahead(parts) : parts.slice(0, from);
  const items = listed(given.slice(word(parts[1]) === 'distinct' ? 2 : 1));
  // "q.* AS (n, code)" names columns it does not list.
  if (items.some((item) => word(item.at(-2)) === 'as' && Array.isArray(item.at(-1)))) return null;
  return {
    named,
    items: items.map(itemOf),
    sources: split(
      from < 0 ? [] : ahead(parts.slice(from + 1)),
      (part) => part === ',' || JOINS.has(word(part)),
    ).map((one) => {
      const on = one.findIndex((part) => ['on', 'using'].includes(word(part)));
      return sourceOf(on < 0 ? one : one.slice(0, on), named);
    }),
  };
}

/** The column `name` of a query's sources (of the one called `of`). */
function columnOf(query: Query, name: string, of: string | null, depth: number): Said {
  const sources = query.sources.filter((source) => of === null || source.alias === of);
  const giving = sources.flatMap(({ query: inner }) =>
    (inner?.items ?? [])
      .filter((item) => item.name === name && !isEvery(item))
      .map((item) => ({ inner: inner!, item })),
  );
  if (giving.length === 1) return outputOf(giving[0].inner, giving[0].item.parts, depth + 1);
  if (giving.length || sources.length !== 1) return null;
  const [source] = sources;
  if (source.table) return { table: source.table, column: name };
  // Not listed, so one of all it passes on (SELECT *).
  const every = source.query?.items.filter(isEvery) ?? [];
  if (!source.query || every.length !== 1) return null;
  const from = every[0].parts.length > 1 ? nameOf(every[0].parts[0]) : null;
  return depth > DEEPEST ? null : columnOf(source.query, name, from, depth + 1);
}

/** What a CASE can give: its branches, never what it asks. */
function branches(parts: Part[]): Part[][] {
  const given: Part[][] = [];
  let taking = false;
  for (const part of parts) {
    const at = word(part);
    if (at === 'then' || at === 'else') given.push([]);
    if (['then', 'else', 'when', 'end'].includes(at)) taking = at === 'then' || at === 'else';
    else if (taking) given[given.length - 1].push(part);
  }
  return given;
}

/** One value of several: what each of them that says anything says. */
function oneOf(given: Said[]): Said {
  const [first = 'number', ...others] = given.filter((one) => one !== 'number');
  return others.every((one) => JSON.stringify(one) === JSON.stringify(first)) ? first : null;
}

function outputOf(query: Query, all: Part[], depth: number): Said {
  if (depth > DEEPEST) return null;
  const over = all.findIndex((part) => ['over', 'filter', 'within'].includes(word(part)));
  const parts = over > 0 ? all.slice(0, over) : all;
  const read = (some: Part[]) => outputOf(query, some, depth + 1);
  if (word(parts[0]) === 'case')
    return parts.filter((part) => word(part) === 'case').length === 1 &&
      word(parts.at(-1)) === 'end'
      ? oneOf(branches(parts).map(read))
      : null;
  const sides = split(parts, (part) => ['+', '-', '*', '/', '%'].includes(word(part)));
  if (sides.length > 1) {
    const said = sides.map(read);
    // A stored number beside a written one may still be a code (a year times 100).
    const mixed = said.includes('number') && said.some((one) => one !== 'number');
    return !said.includes(null) && (said.includes('amount') || !mixed) ? 'amount' : null;
  }
  const [head, second, third] = sides[0] ?? [];
  if (second === undefined) {
    if (Array.isArray(head) && ['select', 'with'].includes(word(head[0]))) {
      // A query that stands for its one value, and reads the names given before it.
      const inner = queryOf(head, query.named);
      return inner?.items.length === 1 ? outputOf(inner, inner.items[0].parts, depth + 1) : null;
    }
    if (Array.isArray(head)) return read(head);
    if (/^\d/.test(word(head)) || word(head) === 'null') return 'number';
    return isName(head) ? columnOf(query, nameOf(head), null, depth) : null;
  }
  if (!isName(head) || sides[0].length > 3) return null;
  if (second === '.' && isName(third)) return columnOf(query, nameOf(third), nameOf(head), depth);
  if (!Array.isArray(second) || third !== undefined) return null;
  if (COUNTS.has(word(head))) return 'amount';
  const [first, ...others] = listed(second);
  if (word(head) === 'if') return oneOf(others.map(read));
  if (EITHER.has(word(head))) return oneOf(listed(second).map(read));
  if (!KEEPS.has(word(head)) || !first) return null;
  const as = first.findIndex((part) => word(part) === 'as');
  return read(as < 0 ? first : first.slice(0, as));
}

/** Each output column of `sql`, in order; null where the query is not read. */
export function sqlOutputs(sql: string): SqlOutput[] | null {
  const parts = nested(sql);
  const query = parts && queryOf(parts, new Map());
  if (!query || query.items.some(isEvery)) return null;
  return query.items.map((item) => {
    const said = outputOf(query, item.parts, 0);
    return said === 'number' ? null : said;
  });
}

const number = (part: Part | undefined) =>
  /^\d+(\.\d+)?$/.test(word(part)) ? Number(word(part)) : NaN;

/** Whether places are told in each group of rows apart (`PARTITION BY id`). Beside rows of no
 * value, all the others are still one order. */
function inGroups(rows: Part | undefined): boolean {
  if (!Array.isArray(rows)) return true;
  const at = rows.findIndex((part) => word(part) === 'partition');
  const by = rows[at + 2];
  const empty = Array.isArray(by) && word(by.at(-2)) === 'is' && word(by.at(-1)) === 'null';
  return at >= 0 && !empty;
}

/** What each place in an order (`rank() OVER (…)`) is told among, for those written here. */
function placesIn(parts: Part[]): (Part | undefined)[] {
  return parts.flatMap((part, i) => {
    if (Array.isArray(part)) return placesIn(part);
    const [given, over, rows] = parts.slice(i + 1, i + 4);
    return RANKS.has(word(part)) && Array.isArray(given) && word(over) === 'over' ? [rows] : [];
  });
}

/** The same for an output, followed to the queries it is worked out in. */
function placesOf(query: Query, parts: Part[], seen = new Set<Part[]>()): (Part | undefined)[] {
  if (seen.has(parts)) return [];
  seen.add(parts);
  const read = (some: Part[]): (Part | undefined)[] =>
    some.flatMap((part, i) => {
      if (Array.isArray(part)) return read(part);
      if (!isName(part) || Array.isArray(some[i + 1]) || some[i + 1] === '.') return [];
      const of = some[i - 1] === '.' ? nameOf(some[i - 2]) : null;
      return query.sources
        .filter(({ alias }) => of === null || alias === of)
        .flatMap(({ query: inner }) =>
          (inner?.items ?? [])
            .filter((item) => item.name === nameOf(part))
            .flatMap((item) => placesOf(inner!, item.parts, seen)),
        );
    });
  return [...placesIn(parts), ...read(parts)];
}

/** Every list of parts in a query, the innermost as well. */
const lists = (parts: Part[]): Part[][] => [
  parts,
  ...parts.flatMap((part) => (Array.isArray(part) ? lists(part) : [])),
];

/**
 * How many of the first rows of an order are kept on the way, the fewest: by a LIMIT in a
 * query it reads, or by the place of a row (`rk <= 5`); Infinity where none are. The first of
 * each thing (`PARTITION BY id`, `= 1`) is one row read of it, not the first of them all.
 */
function firstsKept(parts: Part[]): number {
  const [, ...inner] = lists(parts);
  const limits = inner.flatMap((some) =>
    some.flatMap((part, i) => (word(part) === 'limit' ? [number(some[i + 1])] : [])),
  );
  const ranked = [parts, ...inner].flatMap((some) => {
    const from = some.findIndex((part) => word(part) === 'from');
    const at = some.findIndex((part) => word(part) === 'select');
    return at < 0 || from < at
      ? []
      : listed(some.slice(at + 1, from)).flatMap((item) => {
          const places = placesIn(item);
          return places.length ? [{ name: nameOf(item.at(-1)), each: places.some(inGroups) }] : [];
        });
  });
  const kept = ranked.flatMap(({ name, each }) =>
    [parts, ...inner].flatMap((some) =>
      some.flatMap((part, i) => {
        if (!isName(part) || nameOf(part) !== name) return [];
        const sign = some
          .slice(i + 1, i + 3)
          .filter((one) => ['<', '>', '='].includes(word(one)))
          .join('');
        if (!sign) return ['between', 'in'].includes(word(some[i + 1])) ? [1] : [];
        const rows = number(some[i + 1 + sign.length]);
        if (each && sign === '=' && rows === 1) return [];
        return [sign.startsWith('>') ? 1 : rows];
      }),
    ),
  );
  return Math.min(Infinity, ...[...limits, ...kept].map((rows) => (Number.isNaN(rows) ? 1 : rows)));
}

export type SqlRows = {
  /** How many rows it gives at most; Infinity where it does not say. */
  limit: number;
  /** The fewest first rows of an order it kept on its way to them; Infinity where none. */
  kept: number;
  /** The output its rows are put in order by first. `placed`: itself a place among them all, so
   * the lowest of it come first whichever way they were ranked. */
  order: { at: number; lowest: boolean; placed: boolean } | null;
};

/** Which rows a query gives, and in what order; null where it is not read. */
export function sqlRows(sql: string): SqlRows | null {
  const parts = nested(sql);
  if (!parts?.length) return null;
  const query = queryOf(parts, new Map());
  const ends = parts.findLastIndex((part) => word(part) === 'limit');
  const from = parts.findLastIndex((part) => word(part) === 'order');
  const limit = ends < 0 ? Infinity : number(parts[ends + 1]);
  const skips = parts.some((part) => ['offset', 'fetch'].includes(word(part)));
  const given = { limit: skips || Number.isNaN(limit) ? 1 : limit, kept: firstsKept(parts) };
  if (!query || skips || query.items.some(isEvery) || from < 0 || word(parts[from + 1]) !== 'by')
    return { ...given, order: null };
  const [first = []] = listed(parts.slice(from + 2, ends < from ? undefined : ends));
  const way = first.findIndex((part) => ['asc', 'desc', 'nulls'].includes(word(part)));
  const by = way < 0 ? first : first.slice(0, way);
  const last = by.at(-1);
  const plain = by.length === 1 || (by.length === 3 && by[1] === '.');
  const at = /^\d+$/.test(word(by[0]))
    ? by.length - 1 || Number(word(by[0])) - 1
    : query.items.findIndex(
        (item) =>
          (plain && isName(last) && item.name === nameOf(last)) ||
          JSON.stringify(item.parts) === JSON.stringify(by),
      );
  const places = query.items[at] ? placesOf(query, query.items[at].parts) : [];
  return {
    ...given,
    order:
      query.items[at] && !places.some(inGroups)
        ? { at, lowest: word(first[way]) !== 'desc', placed: places.length > 0 }
        : null,
  };
}
