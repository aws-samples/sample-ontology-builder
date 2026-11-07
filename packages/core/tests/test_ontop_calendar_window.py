"""Calendar groups select latest rows before the cap, then show them chronologically."""

from datetime import date

import duckdb
import pytest

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.rdf import column_property
from core.query.ontop_head import projected
from core.query.ontop_order import (
    analyze_projection,
    calendar_window,
    checked_ordinary_keys,
    default_order,
)
from core.query.result_window import TimeAxisUnproved, trim_window

TABLE = TableKnowledge(
    id="db.events",
    source_id="source",
    database="db",
    name="events",
    role="event",
    columns=[
        ColumnKnowledge(name="day", type="date", role="time"),
        ColumnKnowledge(name="other_day", type="date", role="time"),
        ColumnKnowledge(name="region", type="varchar"),
        ColumnKnowledge(name="amount", type="bigint", role="measure"),
    ],
)
SNAPSHOT = KnowledgeSnapshot(
    project_id="calendar-window",
    version=1,
    created_at="2026-11-08T00:00:00Z",
    analysis_runs=[],
    tables=[TABLE],
    joins=[],
    code_domains=[],
    concepts=[],
    metrics=[],
)
DAY = column_property(SNAPSHOT, TABLE.id, "day")
OTHER = column_property(SNAPSHOT, TABLE.id, "other_day")
REGION = column_property(SNAPSHOT, TABLE.id, "region")
AMOUNT = column_property(SNAPSHOT, TABLE.id, "amount")
SPARQL = (
    "SELECT ?day ?region (SUM(?amount) AS ?total) WHERE { "
    f"?r <{DAY}> ?day; <{REGION}> ?region; <{AMOUNT}> ?amount "
    "} GROUP BY ?day ?region"
)
HEAD = (
    "ans1(day, region, total)\n"
    "CONSTRUCT [day, region, total] "
    "[day/RDF(DATEToVARCHAR(k),xsd:date), region/RDF(r,xsd:string), "
    "total/RDF(s,xsd:integer)]\nNATIVE [k, r, s]"
)
NATIVE = "SELECT day AS k, region AS r, SUM(amount) AS s FROM db.events GROUP BY day, region"


def test_calendar_contract_is_separate_from_existing_ordinary_keys_and_public_roles():
    categorical = analyze_projection(SPARQL, HEAD, SNAPSHOT)
    assert categorical.time_axis is None and categorical.time_order is None
    assert checked_ordinary_keys(projected(HEAD, NATIVE), categorical, SNAPSHOT) == (
        ("total", True),
        ("day", False),
        ("region", False),
    )
    analysis = analyze_projection(SPARQL, HEAD, SNAPSHOT, time_axis="day")
    assert analysis.status == "supported"
    assert analysis.outputs == (("day", "dimension"), ("region", "dimension"), ("total", "measure"))
    assert analysis.time_order is not None
    assert analysis.time_order.time_column == "day"
    assert analysis.time_order.group_columns == ("day", "region")


@pytest.mark.parametrize("clause", [" ORDER BY DESC(?total)", " LIMIT 3", " OFFSET 1"])
def test_authored_sparql_selection_is_never_reinterpreted_as_latest(clause):
    analysis = analyze_projection(SPARQL + clause, HEAD, SNAPSHOT, time_axis="day")
    assert analysis.time_order is None
    assert calendar_window(projected(HEAD, NATIVE), analysis, SNAPSHOT) is None


@pytest.mark.parametrize("clause", [" ORDER BY s DESC", " LIMIT 3", " OFFSET 1"])
def test_native_selection_is_preserved_even_when_sparql_did_not_show_it(clause):
    analysis = analyze_projection(SPARQL, HEAD, SNAPSHOT, time_axis="day")
    assert analysis.time_order is not None
    query = projected(HEAD, NATIVE + clause)
    before = query.sql("trino")
    assert calendar_window(query, analysis, SNAPSHOT) is None
    assert query.sql("trino") == before


def test_a_time_label_or_rdf_type_does_not_prove_the_native_value():
    string_table = TABLE.model_copy(
        update={
            "columns": [TABLE.columns[0].model_copy(update={"type": "varchar"}), *TABLE.columns[1:]]
        }
    )
    strings = SNAPSHOT.model_copy(update={"tables": [string_table]})
    assert analyze_projection(SPARQL, HEAD, strings).time_order is None
    with pytest.raises(TimeAxisUnproved):
        analyze_projection(SPARQL, HEAD, strings, time_axis="day")
    with pytest.raises(TimeAxisUnproved):
        analyze_projection(
            SPARQL, HEAD.replace("xsd:date", "xsd:string"), SNAPSHOT, time_axis="day"
        )
    analysis = analyze_projection(SPARQL, HEAD, SNAPSHOT, time_axis="day")
    text = NATIVE.replace("day AS k", "CAST(day AS VARCHAR) AS k")
    with pytest.raises(TimeAxisUnproved):
        calendar_window(projected(HEAD, text), analysis, SNAPSHOT)
    categorical = analyze_projection(SPARQL, HEAD, SNAPSHOT)
    assert checked_ordinary_keys(projected(HEAD, text), categorical, SNAPSHOT) == ()


def test_two_calendar_axes_are_not_resolved_by_output_position():
    query = (
        "SELECT ?day ?other (SUM(?amount) AS ?total) WHERE { "
        f"?r <{DAY}> ?day; <{OTHER}> ?other; <{AMOUNT}> ?amount "
        "} GROUP BY ?day ?other"
    )
    head = HEAD.replace("region", "other").replace("r,xsd:string", "r,xsd:date")
    assert analyze_projection(query, head, SNAPSHOT).time_order is None
    for selected in ("day", "other"):
        chosen = analyze_projection(query, head, SNAPSHOT, time_axis=selected)
        assert chosen.time_order is not None
        assert chosen.time_order.time_column == selected


@pytest.mark.parametrize("axis", ["", "?day", "DAY", "total", "region", "missing"])
@pytest.mark.parametrize("suffix", ["", " ORDER BY DESC(?total) LIMIT 3"])
def test_invalid_explicit_axis_is_not_ignored_even_with_an_authored_order(axis, suffix):
    with pytest.raises(TimeAxisUnproved):
        analyze_projection(SPARQL + suffix, HEAD, SNAPSHOT, time_axis=axis)


def test_latest_subset_and_full_grain_tie_are_chosen_before_display_order():
    from core.query.result_window import apply_window

    analysis = analyze_projection(SPARQL, HEAD, SNAPSHOT, time_axis="day")
    assert analysis.time_order is not None
    query = projected(HEAD, NATIVE)
    actual = apply_window(query, analysis.time_order, limit=3)
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA db")
        db.execute("CREATE TABLE db.events(day DATE, region VARCHAR, amount BIGINT)")
        db.executemany(
            "INSERT INTO db.events VALUES (?, ?, ?)",
            [
                ("2026-01-01", "A", 10),
                ("2026-01-02", "B", 100),
                ("2026-01-03", "B", 1),
                ("2026-01-03", "A", 2),
                ("2026-01-04", "A", 0),
                ("2026-01-05", "B", -20),
            ],
        )
        rows = db.execute(actual.sql).fetchall()
        categorical = analyze_projection(SPARQL, HEAD, SNAPSHOT)
        category_sql = default_order(
            query, checked_ordinary_keys(query, categorical, SNAPSHOT)
        ).sql("trino")
        ranked = db.execute(category_sql + " LIMIT 3").fetchall()
    assert rows == [
        (date(2026, 1, 3), "B", 1),  # The oldest overflow row, removed before publication.
        (date(2026, 1, 3), "A", 2),
        (date(2026, 1, 4), "A", 0),
        (date(2026, 1, 5), "B", -20),
    ]
    assert trim_window(actual.sql, rows, actual.window) == (rows[1:], True)
    assert not actual.window.countable_from_sql
    assert ranked == [
        (date(2026, 1, 2), "B", 100),
        (date(2026, 1, 1), "A", 10),
        (date(2026, 1, 3), "A", 2),
    ]
