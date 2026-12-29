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
type Query = { items: { name: string; parts: Part[] }[]; sources: Source[] };
type Named = ReadonlyMap<string, Query | null>;
/** `number`: one written in the SQL, which says nothing of what it stands beside. */
type Said = SqlOutput | 'number';

const TOKEN =
  /--[^\n]*|\/\*[\s\S]*?\*\/|'(?:[^']|'')*'|"(?:[^"]|"")*"|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|[\p{L}_][\p{L}\p{N}_$]*|\S/gu;

const set = (words: string) => new Set(words.split(' '));
// Functions that give a number of things, or a place among them.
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
  if (from < 0) return null;
  const items = listed(parts.slice(word(parts[1]) === 'distinct' ? 2 : 1, from));
  // "q.* AS (n, code)" names columns it does not list.
  if (items.some((item) => word(item.at(-2)) === 'as' && Array.isArray(item.at(-1)))) return null;
  const rest = parts.slice(from + 1);
  const end = rest.findIndex((part) => CLAUSES.has(word(part)));
  return {
    items: items.map(itemOf),
    sources: split(
      end < 0 ? rest : rest.slice(0, end),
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
