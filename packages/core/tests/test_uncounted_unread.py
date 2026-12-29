"""The writer of an SQL or a SPARQL is told, once, of the rows a document says are in no figure
where what it wrote counts them and says nothing of them (core.query.uncounted_unread): by what the
query reads, on the made-up survey of test_uncounted_rows."""

import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from rdflib import RDF

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import join, on_duck
from test_repeated_rows_answer import ASKED, LANGUAGES
from test_sparql_loop import Model
from test_uncounted_rows import (
    ALL,
    DESKS,
    MARKS,
    PAIRS,
    QUERIES,
    QUOTE,
    RULE,
    SHEETS,
    SURVEY,
    TOLD,
    UNSEEN,
    WITH_OBJECTS,
    known,
    left_out,
    said,
    survey,
)
from test_uncounted_rows_answer import OF_STATE

from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.rdf import column_property, join_property, table_class
from core.query.direct import WrittenSql, answer_directly
from core.query.sparql import to_sparql
from core.query.uncounted_unread import in_sparql, in_sql, told

T = date(2031, 7, 1)
COUNTED = "SELECT COUNT(*) AS n FROM svy.sheets"


@pytest.mark.parametrize(
    "sql",
    [
        COUNTED,
        "SELECT d.area, COUNT(*) AS n FROM svy.sheets s JOIN svy.desks d ON s.desk_id = d.desk_id "
        "GROUP BY d.area",
        # The rows that belong to those, with their sheet read or not.
        "SELECT AVG(score) AS a FROM svy.marks",
        "SELECT s.desk_id, SUM(m.score) AS a FROM svy.marks m "
        "JOIN svy.sheets s ON m.sheet_id = s.sheet_id GROUP BY s.desk_id",
        # What a query inside reads, or a condition that there is such a row.
        "WITH n AS (SELECT desk_id, pages FROM svy.sheets) SELECT desk_id, SUM(pages) AS p "
        "FROM n GROUP BY desk_id",
        "SELECT COUNT(*) AS n FROM svy.desks d WHERE EXISTS (SELECT 1 FROM svy.sheets s "
        "WHERE s.desk_id = d.desk_id)",
        # Beside a figure of rows that are counted with them all the same.
        "SELECT (SELECT COUNT(*) FROM svy.queries) AS q, (SELECT COUNT(*) FROM svy.sheets) AS n",
        # Kept by what tells none of them: a day, a desk, the number of another thing.
        "SELECT COUNT(*) AS n FROM svy.sheets WHERE day >= DATE '2031-05-01' AND desk_id = 'd1'",
        "SELECT COUNT(*) AS n FROM svy.sheets WHERE form_ref = 'a'",
        "SELECT COUNT(*) AS n FROM svy.sheets WHERE sheet_id > 3",
        "SELECT COUNT(*) AS n FROM svy.sheets WHERE NOT sheet_id = 3",
        "SELECT COUNT(*) AS n FROM svy.sheets WHERE sheet_id % 2 = 1",
        "SELECT COUNT(*) AS n FROM svy.sheets WHERE sheet_id IN (SELECT sheet_id FROM svy.queries)",
    ],
)
def test_a_figure_of_those_rows_that_reads_nothing_that_tells_them_is_told_of(sql: str):
    assert in_sql(TOLD, sql) == [RULE]
    assert in_sql(SURVEY, sql) == []


@pytest.mark.parametrize(
    "sql",
    [
        # It reads what tells them, for its own reason.
        "SELECT COUNT(*) AS n FROM svy.sheets WHERE state NOT IN ('X', 'T')",
        "SELECT COUNT_IF(state = 'D') AS n FROM svy.sheets",
        "SELECT state, COUNT(*) AS n FROM svy.sheets GROUP BY state",
        "WITH n AS (SELECT * FROM svy.sheets) SELECT COUNT(*) AS n FROM n WHERE state = 'X'",
        # Or the day that none but they have.
        "SELECT COUNT(*) AS n FROM svy.sheets s WHERE s.voided_on >= DATE '2031-05-01'",
        # A list, whose rows are each shown as they are.
        "SELECT sheet_id, pages FROM svy.sheets ORDER BY pages",
        "SELECT DISTINCT desk_id FROM svy.sheets",
        # What one sheet holds, by its own number or in what names it.
        "SELECT MAX(pages) AS p FROM svy.sheets WHERE sheet_id = 4",
        "SELECT SUM(score) AS s FROM svy.marks m WHERE m.sheet_id IN (1, 2)",
        # The rows of other tables, which nothing was counted of without them.
        "SELECT COUNT(*) AS n FROM svy.queries",
        "SELECT s.desk_id, COUNT(*) AS n FROM svy.queries q JOIN svy.sheets s "
        "ON q.sheet_id = s.sheet_id GROUP BY s.desk_id",
        "SELECT COUNT(*) AS n FROM svy.desks",
        "SELECT COUNT(*) AS n FROM other.sheets",
        "SELECT COUNT(* FROM svy.sheets",
    ],
)
def test_what_says_something_of_them_or_counts_none_is_told_nothing(sql: str):
    assert in_sql(TOLD, sql) == []


def test_a_rule_of_a_field_is_said_something_of_by_the_column_that_holds_it():
    of_field = left_out(said("extra.blank", "=", "true"), only=())
    view = known(of_field, view=WITH_OBJECTS)
    assert in_sql(view, COUNTED) == [of_field]
    read = f"{COUNTED} WHERE json_extract_scalar(extra, '$.blank') <> 'true'"
    assert in_sql(view, read) == []


def test_the_number_of_what_has_several_of_those_rows_is_no_number_of_one():
    """A desk's row joined with the sheets of that desk: its number tells them, not one of them."""
    view = known(view=survey(joins=[join(DESKS, SHEETS, ("desk_id", "desk_id"))]))
    of_desk = f"{COUNTED} WHERE desk_id IN (SELECT desk_id FROM svy.desks WHERE desk_id = 'd1')"
    assert in_sql(view, of_desk) == [RULE]
    of_one = f"{COUNTED} WHERE sheet_id IN (SELECT sheet_id FROM svy.queries WHERE sheet_id = 3)"
    assert in_sql(view, of_one) == []


def test_only_what_is_borne_out_is_told_of():
    assert in_sql(known(left_out(by=["Answers"])), COUNTED) == []


def test_a_rule_told_by_a_column_the_writer_is_not_given_is_told_to_none():
    plain = query(SURVEY, "(COUNT(?s) AS ?n)", ROWS)
    for rules, told_of in (((UNSEEN,), []), ((UNSEEN, RULE), [RULE])):
        assert in_sql(known(*rules), COUNTED) == told_of
        assert in_sparql(known(*rules), plain) == told_of


def query(view: KnowledgeSnapshot, select: str, *triples: tuple[str, str, str], more: str = ""):
    """A SPARQL query of these patterns; a property is named `table.column`, `join:id` or `a`."""

    def iri(name: str) -> str:
        if name == "a":
            return f"<{RDF.type}>"
        if name.startswith("join:"):
            return f"<{join_property(view, name.removeprefix('join:'))}>"
        table, _, column = name.rpartition(".")
        return f"<{column_property(view, table, column)}>"

    body = " . ".join(f"{s} {iri(p)} {o}" for s, p, o in triples)
    return f"SELECT {select} WHERE {{ {body} . {more} }}"


ROWS = ("?s", "a", f"<{table_class(SURVEY, SHEETS)}>")
[TO_SHEET] = [j.id for j in SURVEY.joins if (j.child_table, j.parent_table) == (MARKS, SHEETS)]
[ASKED_OF] = [j.id for j in SURVEY.joins if (j.child_table, j.parent_table) == (QUERIES, SHEETS)]


@pytest.mark.parametrize(
    ("select", "triples", "more", "is_told"),
    [
        ("(COUNT(?s) AS ?n)", [ROWS], "", True),
        ("(SUM(?p) AS ?n)", [("?s", f"{SHEETS}.pages", "?p")], "", True),
        ("(SUM(?x) AS ?n)", [("?m", f"{MARKS}.score", "?x"), ("?m", f"join:{TO_SHEET}", "?s")],
         "", True),
        # The marks that belong to a sheet, by the relation alone.
        ("(COUNT(?m) AS ?n)", [("?m", f"join:{TO_SHEET}", "?s")], "", True),
        ("(COUNT(?s) AS ?n)", [ROWS, ("?s", f"{SHEETS}.desk_id", "?d")], 'FILTER(?d = "d1")', True),
        # What tells them, the day that only they have, one sheet by its number, a list.
        ("(COUNT(?s) AS ?n)", [ROWS, ("?s", f"{SHEETS}.state", "?t")], 'FILTER(?t != "X")', False),
        ("(COUNT(?v) AS ?n)", [("?s", f"{SHEETS}.voided_on", "?v")], "", False),
        ("(SUM(?p) AS ?n)", [("?s", f"{SHEETS}.pages", "?p"), ("?s", f"{SHEETS}.sheet_id", "4")],
         "", False),
        ("?s ?p", [("?s", f"{SHEETS}.pages", "?p")], "", False),
        # The questions asked of a sheet are counted with it.
        ("(COUNT(?q) AS ?n)",
         [("?q", f"{QUERIES}.minutes", "?m"), ("?q", f"join:{ASKED_OF}", "?s")], "", False),
        ("(COUNT(?s) AS ?n)", [("?s", "a")], "", False),
    ],
)  # fmt: skip
def test_a_sparql_query_is_read_the_same(select: str, triples: Any, more: str, is_told: bool):
    whole = all(len(t) == 3 for t in triples)
    sparql = query(SURVEY, select, *triples, more=more) if whole else "SELECT (COUNT(?s) AS ?n) {"
    assert in_sparql(TOLD, sparql) == ([RULE] if is_told else [])
    assert in_sparql(SURVEY, sparql) == []


def test_what_is_told_is_the_documents_words_and_the_rows():
    [given] = json.loads(told([RULE]).rsplit("\n", 1)[1])
    assert (given["document"], given["says"]) == ("book.md", QUOTE)
    assert given["rows"] == {"table": SHEETS, "column": "state", "op": "in", "value": ["X", "T"]}
    assert given["counted_without_them"] == [SHEETS, MARKS, PAIRS]


def written_as(monkeypatch: Any, question: str, *sqls: str) -> tuple[Any, list[Any]]:
    """The answer of an SQL writer that writes these in turn, and what each was told."""
    failed: list[Any] = []

    def write(*args: Any, **kwargs: Any) -> tuple[WrittenSql, dict[str, int]]:
        failed.append(kwargs.get("failed"))
        return WrittenSql(answerable=True, sql=sqls[len(failed) - 1]), {}

    monkeypatch.setattr("core.query.direct.write_sql", write)
    run = on_duck(TOLD, ALL)
    found = answer_directly(
        question,
        TOLD,
        client=None,
        model_id="m",
        run_sql=lambda base, sql, **_: run(base, sql),
        today=T,
    )
    return found, failed


@LANGUAGES
def test_the_writer_of_an_sql_is_told_once_and_what_it_writes_then_is_the_answer(
    monkeypatch: Any, language: str
):
    left = f"{COUNTED} WHERE state NOT IN ('X', 'T')"
    found, failed = written_as(monkeypatch, ASKED[language], COUNTED, left)
    assert (found.status, found.rows, len(failed)) == ("answered", [["4"]], 2)
    assert failed[0] is None and failed[1][0] == COUNTED and QUOTE in failed[1][1]
    # The question is of those too, by its writer's word: the same query is run as it is.
    found, failed = written_as(monkeypatch, ASKED[language], COUNTED, COUNTED)
    assert (found.status, found.rows, len(failed)) == ("answered", [["7"]], 2)
    # One that says something of them is told nothing.
    found, failed = written_as(monkeypatch, OF_STATE[language], left)
    assert (found.rows, len(failed)) == ([["4"]], 1)


@LANGUAGES
def test_the_writer_of_a_sparql_is_told_once(language: str):
    plain = query(SURVEY, "(COUNT(?s) AS ?n)", ROWS)
    left = query(
        SURVEY, "(COUNT(?s) AS ?n)", ROWS, ("?s", f"{SHEETS}.state", "?t"),
        more='FILTER(?t NOT IN ("X", "T"))',
    )  # fmt: skip
    for then in (left, plain):
        model = Model({"answerable": True, "sparql": plain}, {"answerable": True, "sparql": then})
        written, _ = to_sparql(ASKED[language], TOLD, model, "m", T)
        assert (written.sparql, len(model.sent)) == (then, 2)
        assert QUOTE in model.sent[1][-1]["content"][0]["text"]
    model = Model({"answerable": True, "sparql": left})
    written, _ = to_sparql(OF_STATE[language], TOLD, model, "m", T)
    assert (written.sparql, len(model.sent)) == (left, 1)
