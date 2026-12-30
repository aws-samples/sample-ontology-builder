"""The rows a top or an offset picks of the counted table (definition table top.rows, D41):
the latest snapshot of three taken at one time is one row, the one of the highest key, never
the blend of a group of the rows alike in the dimensions nor the first by another dimension
ascending; the average at that time (its twin) is every tied row's. A table of no key is cut
by every column read, rows alike in them one. Compiled and run on DuckDB as Trino runs it,
each answer held to the oracle too. Synthetic data."""

import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.query.notes import KO
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.bound import BoundDimension, BoundGiven
from core.query.plan.resolve import resolve
from core.query.plan.row_pick import picked_rows
from core.query.spec import QuerySpec, Top

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from test_query_semantics import _ran, column, join, loaded, snapshot, table

T = date(2026, 7, 31)
SNAPS = "feed.snapshots"
VENUES = "feed.venues"
SNAPSHOTS = table(
    SNAPS,
    [
        column("snapshot_no", "bigint", "identifier", label="snapshot number"),
        column("venue", "string", "code", values=["V1", "V2"]),
        column("taken_at", "timestamp", "time"),
        column("ask", "double", "measure"),
        column("bid", "double", "measure"),
        column("mid", "double", "measure"),
    ],
    key_columns=["snapshot_no"],
    key_verified=True,
)
PLACES = table(
    VENUES,
    [
        column("venue", "string", "identifier"),
        column("region", "string", "code"),
        column("fee", "double", "measure"),
    ],
    role="dimension",
    key_columns=["venue"],
    key_verified=True,
)
TO_VENUE = join(SNAPS, VENUES, ("venue", "venue"))
KNOWN = snapshot([SNAPSHOTS, PLACES], [TO_VENUE])
UNKEYED = snapshot(
    [SNAPSHOTS.model_copy(update={"key_columns": [], "key_verified": False}), PLACES], [TO_VENUE]
)
UNCOUNTED = snapshot([SNAPSHOTS.model_copy(update={"key_verified": False}), PLACES], [TO_VENUE])


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 7, 1, hour, minute)


# Spread % = (ask - bid) / mid * 100: 1, 2, then three at 10:00 of 3, 5 and 6.
ROWS = {
    SNAPS: [
        (1, "V1", at(9), 100.5, 99.5, 100.0),
        (2, "V2", at(9, 30), 101.0, 99.0, 100.0),
        (3, "V1", at(10), 101.5, 98.5, 100.0),
        (4, "V1", at(10), 102.5, 97.5, 100.0),
        (5, "V2", at(10), 103.0, 97.0, 100.0),
    ],
    VENUES: [("V1", "east", 0.5), ("V2", "west", 1.5)],
}


def ref(name: str) -> dict:
    return {"column": {"table": SNAPS, "column": name}}


SPREAD = {
    "table": SNAPS,
    "aggregation": "avg",
    "label": "spread",
    "expression": {
        "op": "*",
        "left": {
            "op": "/",
            "left": {"op": "-", "left": ref("ask"), "right": ref("bid")},
            "right": ref("mid"),
        },
        "right": {"number": "100"},
    },
}
LATEST = {"table": SNAPS, "aggregation": "max", "column": "taken_at", "label": "taken"}
EARLIEST = {"table": SNAPS, "aggregation": "min", "column": "taken_at", "label": "taken"}
VENUE = {"table": SNAPS, "column": "venue", "label": "venue"}
TAKEN = {"table": SNAPS, "column": "taken_at", "label": "time"}
NUMBER = {"table": SNAPS, "column": "snapshot_no", "label": "number"}


def spec(*measures: dict, **extra) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, "measures": list(measures), **extra})


def answered(s: QuerySpec, known=KNOWN, rows=ROWS):
    planned = compile_plan(known, s, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(known, rows), planned.sql))
    # The oracle counts it alike (definition table top.rows in oracle/interpreter.py).
    out = differ(known, s, rows)
    assert out.kind == "match", (out.kind, out.detail)
    return planned, [tuple(r) for r in got]


def said(planned) -> dict[str, dict]:
    return {n.code: n.params for n in planned.notes}


def latest_snapshot(n: int = 1, **top) -> QuerySpec:
    return spec(
        SPREAD, LATEST, dimensions=[VENUE, TAKEN], top={"n": n, "measure": 1, "rows": True, **top}
    )


def test_the_latest_row_and_the_average_at_the_latest_time_are_answered_apart():
    """P1: three snapshots share the latest time. The latest snapshot is one of them, the one
    of the highest number (5, V2, 6.0); the average at that time is all three's (14 / 3)."""
    planned, got = answered(latest_snapshot())
    assert got == [("V2", at(10), 6.0, at(10))]
    # The key orders and cuts the rows, carried after the answer's own columns, not shown.
    assert planned.labels == ("venue", "time", "spread", "taken")
    assert planned.carried == ("d2",)
    assert said(planned)["top.ties_key"] == {
        "table": "snapshots",
        "measure": "taken",
        "key": "snapshot number",
    }
    assert '"m1", "d2" FROM (SELECT' in planned.sql
    assert "GROUP BY 1, 2, 3) AS w0 ORDER BY 4 DESC, 5 DESC, 1 ASC, 2 ASC LIMIT 1" in planned.sql
    _, twin = answered(spec(SPREAD, LATEST, dimensions=[TAKEN], top={"n": 1, "measure": 1}))
    assert twin == [(at(10), pytest.approx(14 / 3), at(10))]


def test_a_spec_written_before_picks_groups_as_it_was_compiled():
    """A stored spec of no `rows` (ReplayEngine) groups the rows alike in its dimensions and
    breaks the tie by them ascending, as before: V1 at 10:00 blends snapshots 3 and 4."""
    stored = QuerySpec.model_validate_json(latest_snapshot().model_dump_json(exclude={"top"}))
    stored = stored.model_copy(update={"top": Top.model_validate_json('{"n": 1, "measure": 1}')})
    assert stored.top is not None and not stored.top.rows
    planned, got = answered(stored)
    assert got == [("V1", at(10), 4.0, at(10))]
    assert not {"top.ties_key", "top.ties_columns"} & set(said(planned))


def test_the_second_place_tied_is_the_row_of_the_higher_key():
    """The top 2 by time: 5 first, then of 3 and 4 (tied with it) the higher, 4."""
    _, got = answered(latest_snapshot(2))
    assert got == [("V2", at(10), 6.0, at(10)), ("V1", at(10), 5.0, at(10))]


def test_rows_kept_after_aggregating_are_cut_by_the_key_unshown():
    """A compare keeps groups after aggregating (plan/derived.py): the rows kept are cut
    alike, the key carried after the answer's columns."""
    asked = latest_snapshot(2).model_copy(
        update={
            "compare": [
                QuerySpec.model_validate(
                    {"answerable": True, "compare": [{"measure": 0, "op": "<", "value": 6}]}
                ).compare[0]
            ]
        }
    )
    planned, got = answered(asked)
    assert got == [("V1", at(10), 5.0, at(10)), ("V1", at(10), 3.0, at(10))]
    assert planned.labels == ("venue", "time", "spread", "taken")
    assert "d2" in planned.carried


def test_the_earliest_of_tied_rows_is_the_one_of_the_lowest_key():
    rows = {**ROWS, SNAPS: [*ROWS[SNAPS][2:], (6, "V2", at(10), 100.5, 99.5, 100.0)]}
    planned, got = answered(
        spec(
            SPREAD,
            EARLIEST,
            dimensions=[VENUE],
            top={"n": 2, "measure": 1, "lowest": True, "rows": True},
        ),
        rows=rows,
    )
    assert got == [("V1", 3.0, at(10)), ("V1", 5.0, at(10))]
    assert said(planned)["top.ties_key_low"]["key"] == "snapshot number"


def test_an_offset_skips_rows_in_the_key_s_order():
    _, got = answered(latest_snapshot(1, offset=0).model_copy(update={"offset": 1}))
    assert got == [("V1", at(10), 5.0, at(10))]


def test_a_breakdown_holding_the_key_is_of_rows_and_its_ties_go_by_the_key():
    """No `rows` asked: the groups are rows all the same, their key shown."""
    planned, got = answered(
        spec(SPREAD, LATEST, dimensions=[NUMBER, VENUE], top={"n": 2, "measure": 1})
    )
    assert got == [(5, "V2", 6.0, at(10)), (4, "V1", 5.0, at(10))]
    assert planned.labels == ("number", "venue", "spread", "taken")
    assert said(planned)["top.ties_key"]["key"] == "number"


def test_a_key_not_counted_unique_is_no_key():
    planned, got = answered(
        spec(SPREAD, LATEST, dimensions=[NUMBER], top={"n": 1, "measure": 1}), known=UNCOUNTED
    )
    assert got == [(3, 3.0, at(10))]
    assert not {"top.ties_key", "top.ties_columns"} & set(said(planned))


def test_a_table_of_no_key_is_cut_by_every_column_read_and_alike_rows_are_one():
    rows = {**ROWS, SNAPS: [*ROWS[SNAPS], ROWS[SNAPS][2]]}
    planned, got = answered(latest_snapshot(3), known=UNKEYED, rows=rows)
    # By venue, time, ask, bid, mid, each highest first: V2's, then V1's of ask 102.5, then
    # of 101.5, the two alike in every column one row.
    assert got == [
        ("V2", at(10), 6.0, at(10)),
        ("V1", at(10), 5.0, at(10)),
        ("V1", at(10), 3.0, at(10)),
    ]
    assert planned.carried == ("d2", "d3", "d4")
    assert said(planned)["top.ties_columns"] == {
        "table": "snapshots",
        "measure": "taken",
        "columns": "venue, time, ask, bid, mid",
    }


def test_rows_none_of_whose_columns_is_read_are_one_tied_with_none():
    """How many snapshots there are of a table of no key, asked as one of its rows: nothing tells
    one of them from another. It failed on what to say of the ties."""
    many = {"table": SNAPS, "aggregation": "count", "label": "snapshots"}
    planned, got = answered(spec(many, top={"n": 1, "rows": True}), known=UNKEYED)
    assert got == [(5,)] and planned.carried == ()
    assert not any(code.startswith("top.") for code in said(planned))


def test_a_table_of_no_key_reads_the_columns_a_parent_s_figure_leaves_by():
    """A figure of a parent's column reads it by the row's own column its join leaves from."""
    fee = {
        "table": SNAPS,
        "aggregation": "avg",
        "label": "fee",
        "expression": {"column": {"table": VENUES, "column": "fee"}},
    }
    bound = resolve(UNKEYED, spec(LATEST, fee, top={"n": 1, "rows": True}), today=T)
    assert [(d.column.name, d.source) for d in bound.dimensions] == [
        ("taken_at", "top.rows"),
        ("venue", "top.rows"),
    ]
    assert bound.rows is not None and not bound.rows.keyed
    assert bound.rows.keys == (0, 1) and bound.rows.added == (0, 1)


def test_a_table_of_no_key_reads_a_figure_s_column_then_its_order():
    last_bid = {
        "table": SNAPS,
        "aggregation": "last",
        "column": "bid",
        "by": "taken_at",
        "label": "bid",
    }
    asked = spec(last_bid, dimensions=[VENUE], top={"n": 1, "rows": True})
    bound = resolve(UNKEYED, asked, today=T)
    assert [d.column.name for d in bound.dimensions] == ["venue", "bid", "taken_at"]
    assert bound.rows is not None and bound.rows.keys == (0, 1, 2)
    assert bound.rows.added == (1, 2)


def test_the_key_columns_missing_are_added_after_the_asked_ones():
    bound = resolve(KNOWN, latest_snapshot(), today=T)
    assert bound.rows is not None and bound.rows.keyed
    added = bound.dimensions[-1]
    assert (added.index, added.label, added.column.name, added.source) == (
        2,
        "snapshot number",
        "snapshot_no",
        "top.rows",
    )
    assert added.grain is None and not added.axis
    assert (bound.rows.keys, bound.rows.added, bound.rows.table.id) == ((2,), (2,), SNAPS)


def test_a_key_named_by_no_label_is_said_by_its_name():
    plain = SNAPSHOTS.model_copy(
        update={"columns": [c.model_copy(update={"label": None}) for c in SNAPSHOTS.columns]}
    )
    bound = resolve(snapshot([plain, PLACES], [TO_VENUE]), latest_snapshot(), today=T)
    assert bound.dimensions[-1].label == "snapshot_no"


@pytest.mark.parametrize(
    "dimension",
    [
        {"table": SNAPS, "column": "snapshot_no", "label": "range", "bins": [2, 4]},
        {"table": SNAPS, "column": "taken_at", "label": "day", "time_grain": "day"},
        {"table": VENUES, "column": "venue", "label": "venue"},
        {
            "table": SNAPS,
            "label": "early",
            "labels": {
                "branches": [
                    {
                        "when": {
                            "table": SNAPS,
                            "column": "snapshot_no",
                            "op": "<",
                            "value": "3",
                        },
                        "label": "early",
                    }
                ]
            },
        },
    ],
    ids=["bins", "bucket", "parent", "labels"],
)
def test_a_breakdown_that_is_no_column_as_it_is_holds_no_key(dimension):
    """A range, a bucket, a parent's column or a label of the key is no row's own value."""
    asked = spec(SPREAD, LATEST, dimensions=[dimension], top={"n": 1, "measure": 1})
    assert resolve(KNOWN, asked, today=T).rows is None
    rows_asked = asked.model_copy(update={"top": Top(n=1, measure=1, rows=True)})
    picked = resolve(KNOWN, rows_asked, today=T)
    assert picked.rows is not None and picked.rows.added == (1,)
    assert picked.dimensions[1].column.name == "snapshot_no"


def test_nothing_cut_picks_nothing():
    bound = resolve(KNOWN, spec(SPREAD, dimensions=[NUMBER]), today=T)
    assert bound.rows is None
    dims = bound.dimensions
    assert picked_rows(spec(SPREAD), SNAPSHOTS, dims, bound.measures) == (dims, None)


def test_an_offset_alone_over_the_key_is_of_rows():
    bound = resolve(KNOWN, spec(LATEST, dimensions=[NUMBER], offset=1), today=T)
    assert bound.rows is not None and bound.rows.keys == (0,) and bound.rows.added == ()


@pytest.mark.parametrize(
    "asked",
    [
        {
            "over": {
                "measures": [LATEST],
                "dimensions": [VENUE],
                "top": {"n": 1, "rows": True},
            },
            "measures": [{"table": "over", "aggregation": "count", "label": "n"}],
        },
        {
            "over": {"measures": [LATEST], "dimensions": [VENUE]},
            "measures": [{"table": "over", "aggregation": "count", "label": "n"}],
            "top": {"n": 1, "rows": True},
        },
        {
            "measures": [
                LATEST,
                {"table": VENUES, "aggregation": "count", "label": "venues"},
            ],
            "dimensions": [{"table": VENUES, "column": "region", "label": "region"}],
            "top": {"n": 1, "rows": True},
        },
    ],
    ids=["inner", "over", "across"],
)
def test_rows_of_an_inner_query_over_one_or_across_tables_are_not_planned(asked):
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(KNOWN, QuerySpec.model_validate({"answerable": True, **asked}), today_is=T)
    assert refused.value.code == "plan.unplanned"
    assert refused.value.params["field"] in ("top.rows", "over.top.rows")


def test_each_tie_note_is_said_in_korean():
    for code in ("top.ties_key", "top.ties_key_low", "top.ties_columns", "top.ties_columns_low"):
        assert code in KO


@pytest.mark.parametrize(
    "made",
    [
        {"grain": "month"},
        {"labels": "labels"},
        {"rows_in": "rows"},
        {"bins": (1.0, 2.0)},
        {"given": BoundGiven("dw.sales", "amt", "/", 100)},
    ],
    ids=lambda made: next(iter(made)),
)
def test_a_breakdown_made_of_a_column_is_not_by_the_column(made):
    """A bucket, a label, a presence and a range are each a group of their own, and a number in
    another unit than it is kept in is no value the column holds (bound.plain)."""
    by = {"grain": None, "labels": None, "rows_in": None, "bins": (), "given": None}
    assert BoundDimension.plain.__get__(SimpleNamespace(**by)) is True
    assert BoundDimension.plain.__get__(SimpleNamespace(**{**by, **made})) is False
