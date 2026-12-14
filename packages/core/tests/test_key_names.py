"""A key another path groups by is shown with its entity's name (query/key_names.py).

Rentals by category counted by Ontop through a film-to-category bridge are grouped by
the bridge's category_id; one run's SPARQL may name the category, the next not ("13",
not "New"). The plan names a code it groups by itself; another path's answer does the
same. Synthetic tables; the paths are fakes."""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel
from test_query_semantics import column, join, snapshot, table

from core.analysis.athena import QueryResult
from core.query.answer import answer
from core.query.path import Path as AnswerPath
from core.query.path import PathAnswer

KNOWN = snapshot(
    [
        table("dw.rentals", [column("rental_id", "bigint", "identifier"),
                             column("item_id", "bigint", "identifier")]),
        table("dw.item_genre", [column("item_id", "bigint", "identifier"),
                                column("genre_id", "bigint", "identifier")], role="other"),
        table("dw.genre", [column("genre_id", "bigint", "identifier"),
                           column("name", "string", "attribute", label="장르 이름")],
              role="dimension", key_columns=["genre_id"], names={"genre_id": "name"},
              partition_bytes=4096),
    ],
    [join("dw.item_genre", "dw.genre", ("genre_id", "genre_id"))],
)  # fmt: skip

GROUPED = (
    'SELECT "o"."g" AS "genre_id", "o"."n" AS "rentals" FROM (SELECT t1."genre_id" AS "g", '
    'COUNT(*) AS "n" FROM "dw"."rentals" AS t0, "dw"."item_genre" AS t1 '
    'WHERE t0."item_id" = t1."item_id" GROUP BY t1."genre_id") AS "o"'
)


def through_ontop(sql, rows, columns=("genre_id", "rentals")):
    asked: list[str] = []

    def run_sql(table_id, query, *_):
        asked.append(query)
        if table_id == "dw.genre":
            return QueryResult(["key", "name"], [["13", "New"], ["14", "Sci-Fi"]], 0)
        return QueryResult(list(columns), rows, 0)

    later = AnswerPath(
        engine="ontop",
        run=lambda q, s, p: PathAnswer(
            status="answered", sql=sql, columns=list(columns), rows=rows
        ),
    )
    said = answer(
        "장르별 대여 횟수", KNOWN, client=FakeModel({"answerable": False, "unsupported": "x",
                                               "reason": "표현 못 함"}),
        model_id="m", run_sql=run_sql, today=date(2026, 10, 26), later=[later],
    )  # fmt: skip
    return said, asked


def test_a_key_another_path_grouped_by_is_shown_with_its_entitys_name():
    said, asked = through_ontop(GROUPED, [["13", "8088"], ["14", "8007"], ["99", "1"]])
    assert said.status == "answered"
    assert said.columns == ["genre_id", "장르 이름", "rentals"]
    assert said.rows == [["13", "New", "8088"], ["14", "Sci-Fi", "8007"], ["99", None, "1"]]
    assert "group.named" in {n.code for n in said.notes}
    [names] = [q for q in asked if '"dw"."genre"' in q]
    assert "IN ('13', '14', '99')" in names


def test_an_answer_naming_its_key_already_or_grouping_no_key_is_left_as_it_is():
    named = (
        'SELECT t1."genre_id" AS "genre_id", t2."name" AS "name", COUNT(*) AS "n" '
        'FROM "dw"."item_genre" AS t1, "dw"."genre" AS t2 WHERE t1."genre_id" = t2."genre_id" '
        "GROUP BY 1, 2"
    )
    said, asked = through_ontop(named, [["13", "New", "3"]], ("genre_id", "name", "n"))
    assert said.columns == ["genre_id", "name", "n"] and not any("IN (" in q for q in asked)
    computed = 'SELECT COUNT(*) AS "n" FROM "dw"."rentals"'
    said, _ = through_ontop(computed, [["7"]], ("n",))
    assert said.columns == ["n"] and said.rows == [["7"]]


def test_an_unbound_projection_in_an_anonymous_subquery_keeps_the_fallback_answer():
    sql = 'SELECT genre_id FROM (SELECT genre_id FROM "dw"."item_genre")'
    said, asked = through_ontop(sql, [["13"]], ("genre_id",))

    assert said.status == "answered"
    assert said.columns == ["genre_id"]
    assert said.rows == [["13"]]
    assert not any(" IN (" in query for query in asked)


def test_source_names_can_repeat_across_nested_queries_that_forward_a_key():
    sql = (
        'WITH items AS (SELECT b.genre_id AS k FROM "dw"."item_genre" AS b), '
        "more AS (SELECT b.k FROM items AS b) "
        "SELECT b.k AS genre_id FROM more AS b"
    )
    said, _ = through_ontop(sql, [["13"]], ("genre_id",))

    assert said.columns == ["genre_id", "장르 이름"]
    assert said.rows == [["13", "New"]]
