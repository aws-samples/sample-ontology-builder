import { expect, test } from 'vitest';
import { sqlOutputs, sqlRows } from './sql-outputs';

const stored = (table: string, column: string) => ({ table, column });
const COUNTED = 'amount';

test.each<[string, string, ReturnType<typeof sqlOutputs>]>([
  [
    'counts, sums and ranks are amounts; what they are of is a column as it is stored',
    `SELECT o.region AS "Region", COUNT(*) AS n, ROUND(AVG(o.units), 2) avg_units,
       COALESCE(SUM(o.units) FILTER (WHERE o.kept), 0) AS "Sum, from all",
       RANK() OVER (PARTITION BY o.region ORDER BY SUM(o.units) DESC) AS place
     FROM shop.orders AS o GROUP BY o.region ORDER BY n DESC LIMIT 5;`,
    [stored('orders', 'region'), COUNTED, COUNTED, COUNTED, COUNTED],
  ],
  [
    'the largest ID is an ID, and a year or a month made of one is not worked out',
    `SELECT MAX(o."Order ID") AS latest, CAST(o.store_id AS BIGINT) AS store, YEAR(o.at) AS y,
       YEAR(o.at) * 100 + MONTH(o.at) AS ym, o.year_key * 100 AS yk, 7 AS seven
     FROM "Orders" o`,
    [stored('orders', 'order id'), stored('orders', 'store_id'), null, null, null, null],
  ],
  [
    'what is worked out of stored numbers is an amount',
    `SELECT (o.paid - o.refunded) / o.units AS net, DATE_DIFF('day', o.at, o.sent) + 1 AS days,
       100 * COUNT(o.id) AS shown, COUNT(o.id) + 1 next, o.year_key * 100 yk
     FROM orders o`,
    [COUNTED, COUNTED, COUNTED, COUNTED, null],
  ],
  [
    'a column is followed through the queries it is read from',
    `WITH sold AS (SELECT store_id, COUNT(*) AS n FROM sales GROUP BY 1),
       every AS (SELECT s.*, 1 AS one FROM sold s)
     SELECT e.store_id, e.n, x.total, t.opened
     FROM every e
     JOIN (SELECT id, SUM(amount) AS total FROM (SELECT * FROM bills) GROUP BY id) x ON x.id = e.store_id
     LEFT JOIN stores t USING (store_id)`,
    [stored('sales', 'store_id'), COUNTED, COUNTED, stored('stores', 'opened')],
  ],
  [
    'one value of several is what each of them says',
    `SELECT CASE WHEN o.paid > 0 THEN o.paid ELSE 0 END AS paid,
       CASE WHEN o.a THEN o.id ELSE o.other_id END AS mixed,
       CASE WHEN o.a THEN 1 WHEN o.b THEN 2 END AS grade,
       LEAST(3, (CASE WHEN o.a = 'x' THEN 1 ELSE 0 END) + (CASE WHEN o.b THEN 1 ELSE 0 END)) AS issues,
       IF(o.a, COUNT(*), 0) AS n
     FROM orders o`,
    [stored('orders', 'paid'), null, null, COUNTED, COUNTED],
  ],
  [
    'a query that stands for one value is what its one column is',
    `WITH kept AS (SELECT COALESCE(SUM(b.trips), 0) AS n FROM best b),
       whole AS (SELECT (SELECT COUNT(*) FROM trips) AS n, (SELECT MAX(id) FROM trips) AS latest)
     SELECT w.n - k.n AS dropped, w.latest, (SELECT n FROM kept) AS again,
       COALESCE((SELECT SUM(paid) FROM trips), 0) AS paid, (SELECT o.id) AS own,
       (SELECT id, paid FROM trips) AS two, (SELECT * FROM trips) AS every, (SELECT 1) AS one
     FROM kept k CROSS JOIN whole w CROSS JOIN trips o`,
    [COUNTED, stored('trips', 'id'), COUNTED, COUNTED, null, null, null, null],
  ],
  [
    'words between quotes and in comments are not the query',
    `SELECT '(, from' AS note, -- ) from nowhere
       COUNT(*) /* , AVG(x) */ AS "a, b" FROM orders`,
    [null, COUNTED],
  ],
  [
    'a name that may be of either table, or of rows a function gives, says nothing',
    `SELECT id, u.v FROM orders o CROSS JOIN UNNEST(o.list) AS u(v)`,
    [null, null],
  ],
])('%s', (_name, sql, outputs) => expect(sqlOutputs(sql)).toEqual(outputs));

const GROUPED = 'SELECT COUNT(*) AS code, trader_id AS n FROM trades GROUP BY trader_id';
const TRADER = stored('trades', 'trader_id');

test.each<[string, string, ReturnType<typeof sqlOutputs>]>([
  // A list after an alias names the columns by their places, whatever each was called inside.
  ['a query', `SELECT q.code, q.n FROM (${GROUPED}) AS q(n, code)`, [TRADER, COUNTED]],
  ['one called without AS', `SELECT code, n FROM ((${GROUPED})) q (n, code)`, [TRADER, COUNTED]],
  [
    'columns that had no name',
    'SELECT n, id FROM (SELECT COUNT(*), trader_id FROM trades) q(n, id)',
    [COUNTED, TRADER],
  ],
  [
    'quoted names, in capitals or not',
    `SELECT Q."CODE", q."건수", q."a ""b""" FROM (SELECT COUNT(*) AS code, trader_id, SUM(paid) FROM trades GROUP BY 2) AS "q"("건수", Code, "A ""B""")`,
    [TRADER, COUNTED, COUNTED],
  ],
  ['a named query', `WITH q(n, code) AS (${GROUPED}) SELECT code, n FROM q`, [TRADER, COUNTED]],
  [
    'a named query, named again',
    `WITH q AS (${GROUPED}) SELECT z.code, z.n FROM q AS z(n, code)`,
    [TRADER, COUNTED],
  ],
  [
    'named queries of named queries',
    `WITH a(n, code) AS (${GROUPED}), b(n, code) AS (SELECT code, n FROM a)
     SELECT z.n, z.code, b.n FROM b JOIN (WITH a(x, y) AS (SELECT n, code FROM b) SELECT y, x FROM a) z(n, code) ON z.n = b.n`,
    [COUNTED, TRADER, TRADER],
  ],
  [
    'every column of a list',
    `SELECT z.code, z.n FROM (SELECT q.*, 1 AS one FROM (${GROUPED}) q(n, code)) z`,
    [TRADER, COUNTED],
  ],
])('a list of names gives columns theirs by place: %s', (_name, sql, outputs) =>
  expect(sqlOutputs(sql)).toEqual(outputs),
);

// Nothing is said where the places cannot be told, and never by the name a column had inside.
test.each([
  ['fewer names than columns', `(${GROUPED}) AS q(code)`],
  ['more names than columns', `(${GROUPED}) AS q(code, n, more)`],
  ['columns that are not counted', '(SELECT *, COUNT(*) OVER () AS n FROM trades) AS q(code, n)'],
  ['one column for all', '(SELECT * FROM trades) AS q(code)'],
  ['names with a type', `(${GROUPED}) AS q(n bigint, code bigint)`],
  ['written rows', '(VALUES (101, 2), (102, 1)) AS q(code, n)'],
  ['two queries as one', `(${GROUPED} UNION ALL ${GROUPED}) AS q(n, code)`],
  ['a query for each row', `trades t CROSS JOIN LATERAL (${GROUPED}) AS q(n, code)`],
  ['rows of a list', 'trades t CROSS JOIN UNNEST(t.ids, t.counts) AS q(n, code)'],
  [
    'rows of a list with their places',
    'trades t CROSS JOIN UNNEST(t.ids) WITH ORDINALITY AS q(code, n)',
  ],
  ['rows of a function', 'TABLE(sequence(1, 9)) AS q(code)'],
  ['a stored table', 'trades AS q(n, code)'],
  ['all columns of a query', `(SELECT t.* AS (n, code) FROM (${GROUPED}) t) AS q`],
  ['a part of the rows', `(${GROUPED}) AS q TABLESAMPLE BERNOULLI (10)`],
  [
    'a pattern over rows',
    `(${GROUPED}) MATCH_RECOGNIZE (MEASURES A.n AS code PATTERN (A) DEFINE A AS true) AS q`,
  ],
  [
    'a pattern over rows with names of their own',
    `(${GROUPED}) AS t(n, code) MATCH_RECOGNIZE (MEASURES A.n AS code PATTERN (A) DEFINE A AS true) AS q`,
  ],
])('of a list of names whose places cannot be told, nothing is said: %s', (_name, source) => {
  expect(sqlOutputs(`SELECT q.code, q.n FROM ${source}`)).toEqual([null, null]);
  expect(sqlOutputs(`SELECT code, n FROM ${source}`)).toEqual([null, null]);
});

test.each([
  ['', 'nothing'],
  ['SELECT * FROM orders', 'columns it does not list'],
  ['SELECT id FROM a UNION ALL SELECT id FROM b', 'two queries as one'],
  ['SELECT COUNT(* FROM orders', 'a parenthesis left open'],
  ['SELECT COUNT(*)) FROM orders', 'one too many'],
  ['SHOW TABLES', 'no query'],
  ['WITH RECURSIVE a(n) AS (SELECT 1) SELECT n FROM a', 'a query that reads itself'],
])('nothing is said of %s: %s', (sql) => expect(sqlOutputs(sql)).toBeNull());

test('a query named after the table it reads, or after itself, does not go round for ever', () => {
  expect(
    sqlOutputs(
      'WITH orders AS (SELECT id, COUNT(*) AS n FROM orders GROUP BY 1) SELECT id, n FROM orders',
    ),
  ).toEqual([stored('orders', 'id'), COUNTED]);
  expect(
    sqlOutputs(
      'WITH orders AS (SELECT COUNT(*) AS id FROM shop.orders) SELECT id FROM shop.orders',
    ),
  ).toEqual([stored('orders', 'id')]);
  const deep = `${'('.repeat(400)}o.id${')'.repeat(400)}`;
  expect(sqlOutputs(`SELECT ${deep} AS id FROM orders o`)).toEqual([null]);
});

const ALL = Infinity;
const by = (at: number, lowest = false, placed = false) => ({ at, lowest, placed });

test.each<[string, ReturnType<typeof sqlRows>]>([
  [
    'SELECT a AS x, sum(b) AS y FROM t GROUP BY 1 ORDER BY 2 DESC LIMIT 5',
    { limit: 5, kept: ALL, order: by(1) },
  ],
  [
    'SELECT a AS x, sum(b) AS y FROM t GROUP BY 1 ORDER BY sum(b), a LIMIT 3',
    { limit: 3, kept: ALL, order: by(1, true) },
  ],
  [
    'WITH q AS (SELECT a, b FROM t) SELECT q.a AS a, q.b AS "B" FROM q ORDER BY q.b DESC NULLS LAST LIMIT 4',
    { limit: 4, kept: ALL, order: by(1) },
  ],
  ['SELECT a AS x, b AS y FROM t ORDER BY b DESC', { limit: ALL, kept: ALL, order: by(1) }],
  ['SELECT a AS x, b AS y FROM t ORDER BY c DESC LIMIT 5', { limit: 5, kept: ALL, order: null }],
  ['SELECT * FROM t ORDER BY b DESC LIMIT 5', { limit: 5, kept: ALL, order: null }],
  ['SELECT a AS x, b AS y FROM t ORDER BY 7 LIMIT 5', { limit: 5, kept: ALL, order: null }],
  ['SELECT a AS x FROM t GROUP BY 1', { limit: ALL, kept: ALL, order: null }],
])('how many rows it gives and in what order: %s', (sql, rows) => {
  expect(sqlRows(sql)).toEqual(rows);
});

test.each<[string, number]>([
  ['SELECT a, n FROM (SELECT a, n FROM t ORDER BY n DESC LIMIT 5) ORDER BY a', 5],
  ['SELECT a, n FROM t WHERE a IN (SELECT a FROM u ORDER BY n LIMIT 7)', 7],
  ['SELECT a, n FROM (SELECT a, n, RANK() OVER (ORDER BY n DESC) AS rk FROM t) WHERE rk <= 3.0', 3],
  ['SELECT a, n FROM (SELECT a, n, RANK() OVER (ORDER BY n DESC) rk FROM t) q WHERE q.rk = 1', 1],
  // The three first of each region.
  [
    'WITH q AS (SELECT a, n, ROW_NUMBER() OVER (PARTITION BY region ORDER BY n DESC) AS rn FROM t) SELECT a, n FROM q WHERE rn < 4',
    4,
  ],
  ['SELECT a FROM (SELECT a, NTILE(4) OVER (ORDER BY n) AS q FROM t) WHERE q IN (1, 2)', 1],
  ['SELECT a FROM (SELECT a, RANK() OVER (ORDER BY n) AS q FROM t) WHERE q > 3', 1],
  // The newest row of each lift, and no more rows than a screen takes.
  [
    'WITH q AS (SELECT a, n, ROW_NUMBER() OVER (PARTITION BY a ORDER BY at DESC) AS rn FROM t) SELECT a, n FROM q WHERE rn = 1',
    ALL,
  ],
  [
    'SELECT "d0", "m0" FROM (SELECT "d0", "m0", ROW_NUMBER() OVER (ORDER BY "d0" DESC) AS "kept_at" FROM t) AS kept0 WHERE "kept_at" <= 1001 ORDER BY "kept_at" = 1001 DESC, "d0" ASC',
    1001,
  ],
  ['SELECT a, RANK() OVER (ORDER BY n DESC) AS rk FROM t', ALL],
])('how many of an order it kept on its way: %s', (sql, kept) => {
  expect(sqlRows(sql)!.kept).toBe(kept);
});

test('an order by a place in an order, however it is worked out', () => {
  const ranked = (over: string, order: string, place = 'q.r') =>
    sqlRows(
      `WITH q AS (SELECT a, n, RANK() OVER (${over}) AS r FROM t) SELECT q.a AS a, ${place} AS p FROM q ORDER BY ${order} LIMIT 5`,
    )!.order;
  expect(ranked('ORDER BY n DESC', 'p')).toEqual(by(1, true, true));
  expect(ranked('ORDER BY n DESC', '2 DESC', 'CAST(q.r AS INTEGER)')).toEqual(by(1, false, true));
  // Those of no value apart, all the others are one order; those of each region are not.
  expect(ranked('PARTITION BY (n IS NULL) ORDER BY n DESC', 'p')).toEqual(by(1, true, true));
  expect(ranked('PARTITION BY region ORDER BY n DESC', 'p')).toBeNull();
  expect(ranked('ORDER BY n DESC', 'a')).toEqual(by(0, true));
});

test('rows it skips, or a query it does not read, are the first of nothing', () => {
  const skips = { limit: 1, kept: ALL, order: null };
  expect(sqlRows('SELECT a, n FROM t ORDER BY n DESC OFFSET 5 LIMIT 5')).toEqual(skips);
  expect(sqlRows('SELECT a, n FROM t ORDER BY n DESC FETCH FIRST 5 ROWS ONLY')).toEqual(skips);
  expect(sqlRows('SELECT a FROM t LIMIT ALL')).toEqual(skips);
  for (const sql of ['', 'SELECT count(* FROM t']) expect(sqlRows(sql)).toBeNull();
});
