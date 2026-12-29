import { expect, test } from 'vitest';
import { sqlOutputs } from './sql-outputs';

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
       100 * COUNT(o.id) AS shown
     FROM orders o`,
    [COUNTED, COUNTED, COUNTED],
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

test.each([
  ['', 'nothing'],
  ['SELECT * FROM orders', 'columns it does not list'],
  ['SELECT id FROM a UNION ALL SELECT id FROM b', 'two queries as one'],
  ['SELECT COUNT(* FROM orders', 'a parenthesis left open'],
  ['SELECT COUNT(*)) FROM orders', 'one too many'],
  ['SHOW TABLES', 'no query'],
  ['WITH a (n) AS (SELECT COUNT(*) FROM b) SELECT n FROM a', 'a list of names of its own'],
])('nothing is said of %s: %s', (sql) => expect(sqlOutputs(sql)).toBeNull());

test('a query named after the table it reads, or after itself, does not go round for ever', () => {
  expect(
    sqlOutputs(
      'WITH orders AS (SELECT id, COUNT(*) AS n FROM orders GROUP BY 1) SELECT id, n FROM orders',
    ),
  ).toEqual([stored('orders', 'id'), COUNTED]);
  const deep = `${'('.repeat(400)}o.id${')'.repeat(400)}`;
  expect(sqlOutputs(`SELECT ${deep} AS id FROM orders o`)).toEqual([null]);
});
