"""What the SQL path runs keeps the rows of the SQL it was given.

Between the SQL a model writes and the SQL that runs stand a dozen rewrites (the letters' case,
an order proven, ratios made exact, the row cap), each read from the parsed SQL and written
again. One lost a NOT, and `name NOT LIKE '%test%'` ran as `name LIKE '%test%'`; another lost
the rows a flag says nothing of. Here each form a condition has in Trino is run as written and
as the path runs it, in each place it can stand, on rows where every column can be empty."""

import itertools
import sys
from datetime import date
from pathlib import Path

import pytest

from core.analysis.athena import QueryResult
from core.query.direct import answer_directly

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel
from test_query_semantics import _ran, column, join, loaded, snapshot, table

VISITS, NOTES = "dw.visits", "dw.notes"
SNAPSHOT = snapshot(
    [
        table(
            VISITS,
            [
                column("id", "bigint", "identifier"),
                column("name", "varchar", "attribute"),
                column("code", "varchar", "code"),
                column("n", "bigint", "measure"),
                column("flag", "boolean", "code"),
                column("day", "date", "time"),
            ],
            key_columns=["id"],
            key_verified=True,
        ),
        table(NOTES, [column("visit", "bigint", "identifier")]),
    ],
    [join(NOTES, VISITS, ("visit", "id"))],
)
DAYS = [None, date(2026, 1, 5), date(2026, 2, 1), date(2026, 3, 9)]
HELD = itertools.product(
    [None, "ann lee", "bob ray", "50% off"], [None, "a", "b"], [None, 0, 1, 3], [None, True, False]
)
ROWS = {
    VISITS: [(i, *held, DAYS[i % 4]) for i, held in enumerate(HELD)],
    NOTES: [(i,) for i in range(0, 144, 5)],
}

CONDITIONS = [
    "v.name LIKE 'ann%'",
    "v.name NOT LIKE 'ann%'",
    "NOT v.name LIKE 'ann%'",
    "v.name LIKE '%lee%'",
    "v.name NOT LIKE '%lee%'",
    "NOT (v.name NOT LIKE '%lee%')",
    "UPPER(v.name) NOT LIKE '%LEE%'",
    "COALESCE(v.name, '') NOT LIKE '%lee%'",
    "v.name LIKE '50!%%' ESCAPE '!'",
    "v.name NOT LIKE '50!%%' ESCAPE '!'",
    "v.name NOT LIKE '%lee%' IS NULL",
    "NOT REGEXP_LIKE(v.name, 'lee')",
    "STRPOS(v.name, 'lee') = 0",
    "v.code = 'a'",
    "v.code <> 'a'",
    "NOT v.code = 'a'",
    "'a' <> v.code",
    "v.code IN ('a', 'c')",
    "v.code NOT IN ('a', 'c')",
    "NOT v.code IN ('a', 'c')",
    "v.code IS NULL",
    "v.code IS NOT NULL",
    "NOT v.code IS NULL",
    "v.code IS DISTINCT FROM 'a'",
    "v.code IS NOT DISTINCT FROM 'a'",
    "NOT v.code IS DISTINCT FROM 'a'",
    "v.n > 0",
    "NOT v.n > 0",
    "1 > v.n",
    "v.n BETWEEN 1 AND 3",
    "v.n NOT BETWEEN 1 AND 3",
    "NOT v.n BETWEEN 1 AND 3",
    "v.flag",
    "NOT v.flag",
    "v.flag = FALSE",
    "v.flag IS TRUE",
    "v.flag IS NOT TRUE",
    "NOT v.flag IS TRUE",
    "v.flag IS FALSE",
    "v.flag IS NOT FALSE",
    "(v.n > 0) IS NOT TRUE",
    "(v.n > 0 AND v.flag) IS NULL",
    "(v.name NOT LIKE '%lee%') = v.flag",
    "v.day >= DATE '2026-02-01'",
    "v.day NOT BETWEEN DATE '2026-01-10' AND DATE '2026-02-10'",
    "v.n > (SELECT AVG(w.n) FROM dw.visits AS w)",
    "v.id IN (SELECT m.visit FROM dw.notes AS m)",
    "v.id NOT IN (SELECT m.visit FROM dw.notes AS m)",
    "EXISTS (SELECT 1 FROM dw.notes AS m WHERE m.visit = v.id)",
    "NOT EXISTS (SELECT 1 FROM dw.notes AS m WHERE m.visit = v.id)",
]
PLACES = [
    "SELECT v.id FROM dw.visits AS v WHERE {}",
    "SELECT v.id FROM dw.visits AS v WHERE NOT ({})",
    "SELECT v.id FROM dw.visits AS v WHERE v.n = 3 OR {} AND v.flag",
    "SELECT v.id, CASE WHEN {} THEN 1 ELSE 0 END AS so FROM dw.visits AS v",
    "SELECT v.code, COUNT(*) AS rows FROM dw.visits AS v WHERE {} GROUP BY v.code",
    "SELECT COUNT(*) FILTER (WHERE {}) AS so FROM dw.visits AS v",
]


@pytest.fixture(scope="module")
def db():
    return loaded(SNAPSHOT, ROWS)


def _as_run(sql: str) -> str:
    ran: list[str] = []

    def run(_table, asked, *_checked):
        ran.append(asked)
        return QueryResult(["n"], [["1"]], 0)

    answer_directly(
        "how many visits",
        SNAPSHOT,
        client=FakeModel({"answerable": True, "sql": sql, "reason": "r"}),
        model_id="m",
        run_sql=run,
        today=date(2026, 4, 1),
    )
    [asked] = ran
    return asked


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("condition", CONDITIONS)
def test_a_condition_keeps_the_rows_it_keeps_as_written(db, condition, place):
    written = place.format(condition)
    kept = sorted(_ran(db, written), key=repr)
    ran = _as_run(written)
    assert sorted(_ran(db, ran), key=repr) == kept, ran
    assert kept
