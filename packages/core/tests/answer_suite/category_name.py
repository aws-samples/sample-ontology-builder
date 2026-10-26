"""Synthetic shape of the observed fallback: grouped IDs/counts but no display names.

The production compiler currently refuses the reverse item->group-link path. The
observed Ontop SQL is represented by a fixed query that runs over real fixture rows;
no precomputed count, compiler monkeypatch, live DB, or model service is used.
"""

from dataclasses import replace
from decimal import Decimal

from core.knowledge.model import JoinKnowledge
from core.query.answer import answer
from core.query.path import Path, PathAnswer
from core.query.spec import Dimension, Measure, Top

from .builders import column, knowledge, metric, read, table
from .model import Case, World, WrongAnswer
from .runner import ScriptedModel, database

CATEGORIES = table(
    "demo.categories",
    [column("category_id", "bigint", "identifier"), column("name", "string", "attribute")],
    role="dimension",
    key_columns=["category_id"],
    key_verified=True,
    names={"category_id": "name"},
)
ITEMS = table(
    "demo.items",
    [column("item_id", "bigint", "identifier")],
    role="dimension",
    key_columns=["item_id"],
    key_verified=True,
)
LINKS = table(
    "demo.item_categories",
    [column("item_id", "bigint", "identifier"), column("category_id", "bigint", "identifier")],
    role="other",
    key_columns=["item_id", "category_id"],
    key_verified=True,
)
UNITS = table(
    "demo.units",
    [column("unit_id", "bigint", "identifier"), column("item_id", "bigint", "identifier")],
    role="dimension",
    key_columns=["unit_id"],
    key_verified=True,
)
USES = table(
    "demo.uses",
    [column("use_id", "bigint", "identifier"), column("unit_id", "bigint", "identifier")],
    key_columns=["use_id"],
    key_verified=True,
)
COUNT = metric(USES.id, "use_count", "사용 횟수", "count_distinct", "use_id")


def join(child, parent, key):
    return JoinKnowledge(
        id=f"{child}->{parent}",
        child_table=child,
        parent_table=parent,
        pairs=[(key, key)],
        cardinality="N:1",
        inner_safe=True,
        parent_unique=True,
    )


KNOWN = knowledge(
    [CATEGORIES, ITEMS, LINKS, UNITS, USES],
    [COUNT],
    [
        join(USES.id, UNITS.id, "unit_id"),
        join(UNITS.id, ITEMS.id, "item_id"),
        join(LINKS.id, ITEMS.id, "item_id"),
        join(LINKS.id, CATEGORIES.id, "category_id"),
    ],
)
READING = read(
    "grouped_category_id",
    Measure(metric=COUNT.id, label="사용 횟수"),
    dimensions=[Dimension(table=LINKS.id, column="category_id", label="카테고리")],
    top=Top(n=1),
)
FALLBACK = """SELECT l.category_id, count(DISTINCT u.use_id) AS uses
FROM demo.uses u JOIN demo.units i USING(unit_id)
JOIN demo.item_categories l USING(item_id)
GROUP BY l.category_id ORDER BY uses DESC, l.category_id LIMIT 1"""
GOLD = """SELECT c.name, count(DISTINCT u.use_id) AS uses
FROM demo.uses u JOIN demo.units i USING(unit_id)
JOIN demo.item_categories l USING(item_id) JOIN demo.categories c USING(category_id)
GROUP BY c.category_id, c.name ORDER BY uses DESC, c.category_id LIMIT 1"""
CASE = Case(
    "top_category_name",
    "카테고리별 사용 횟수 1위는?",
    "result_label",
    "Pagila v4: queryspec path.none, Ontop fallback returns category ID and correct count",
    KNOWN,
    (READING,),
    (),
    GOLD,
    (
        WrongAnswer(
            "id_without_name", FALLBACK, "Correct count does not identify the named winner."
        ),
    ),
    ("text", "number"),
)


def world(name, new_count, other_count, expected):
    rows = {
        CATEGORIES.id: [(1, "New"), (2, "Archive")],
        ITEMS.id: [(10,), (20,), (30,)],
        LINKS.id: [(10, 1), (20, 1), (30, 2)],
        UNITS.id: [(100, 10), (200, 20), (300, 30)],
        USES.id: [(i, 100 if i % 2 == 0 else 200) for i in range(new_count)]
        + [(new_count + i, 300) for i in range(other_count)],
    }
    return World(
        name,
        rows,
        (expected,),
        "Two categories and multiple items under one category; the winner may change.",
    )


WORLDS = (
    world("new_8088", 8088, 73, ("New", 8088)),
    world("different_winner", 17, 91, ("Archive", 91)),
)
CASE = replace(CASE, worlds=WORLDS)


class MissingWinnerName(AssertionError):
    """The numeric winner is correct but its required display name is absent."""


def check_winner(result, fixture):
    expected_name, expected_count = fixture.expected[0]
    assert result.status == "answered", (result.message, result.fallthrough)
    assert len(result.rows) == 1, result.rows
    assert Decimal(str(result.rows[0][-1])) == expected_count, result.rows
    if expected_name not in result.rows[0][:-1]:
        raise MissingWinnerName(
            f"Expected {expected_name!r} and {expected_count}, got {result.rows}; "
            f"columns={result.columns}"
        )


def run(fixture):
    executed = []
    with database(CASE, fixture) as db:
        from trino_duckdb import to_duckdb

        from core.analysis.athena import QueryResult

        def sql_run(_table, sql, *_args, **_kwargs):
            executed.append(sql)
            result = db.execute(to_duckdb(sql))
            return QueryResult(
                [c[0] for c in result.description],
                [[None if v is None else str(v) for v in row] for row in result.fetchall()],
                0,
            )

        def fallback(_question, _snapshot, _periods):
            result = sql_run(USES.id, FALLBACK)
            return PathAnswer(
                status="answered", sql=FALLBACK, columns=result.columns, rows=result.rows
            )

        result = answer(
            CASE.question,
            KNOWN.model_copy(deep=True),
            client=ScriptedModel(READING),
            model_id="answer-suite-scripted",
            run_sql=sql_run,
            today=CASE.today,
            check=False,
            later=[Path("ontop", fallback)],
        )
    return result, executed
