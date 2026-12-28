"""What the rows of one thing are alike in, read of the data once (core.knowledge.rows_alike):
computed on rows, each count held by hand. Synthetic tables only."""

import math
from datetime import date, datetime
from typing import Any

import pytest
from test_query_semantics import _ran, column, join, loaded, snapshot, table

from core.analysis.athena import QueryFailed, QueryResult
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.rows_alike import Hung, RowsAlike, hanging, read_alike

SHEETS, MARKS, QUERIES, DESKS = "svy.sheets", "svy.marks", "svy.queries", "svy.desks"
DAY = date(2031, 5, 4)


def ident(name: str, kind: str = "bigint") -> Any:
    return column(name, kind, "identifier")


SURVEY = snapshot(
    [
        table(
            SHEETS,
            [
                ident("sheet_id"),
                ident("form_ref", "string"),
                ident("desk_id", "string"),
                column("read_at", "timestamp", "time"),
                column("state", "string", "code"),
                column("pages", "bigint", "measure"),
                column("weight", "double", "measure"),
                column("said", "array<string>", "attribute"),
                column("spot", "varchar", "attribute"),
            ],
            key_columns=["sheet_id"],
            key_verified=True,
        ),
        table(
            MARKS,
            [
                ident("mark_id"),
                ident("sheet_id"),
                ident("question"),
                column("score", "bigint", "measure"),
            ],
            key_columns=["mark_id"],
            key_verified=True,
        ),
        table(
            QUERIES,
            [ident("query_id"), ident("sheet_id"), column("why", "string", "attribute")],
            key_columns=["query_id"],
            key_verified=True,
        ),
        table(DESKS, [ident("desk_id", "string")], key_columns=["desk_id"], key_verified=True),
    ],
    [
        join(SHEETS, DESKS, ("desk_id", "desk_id")),
        join(MARKS, SHEETS, ("sheet_id", "sheet_id")),
        join(QUERIES, SHEETS, ("sheet_id", "sheet_id")),
    ],
)


def with_table(name: str, **more: Any) -> KnowledgeSnapshot:
    """The survey with one of its tables otherwise."""
    tables = [t.model_copy(update=more) if t.id == name else t for t in SURVEY.tables]
    return SURVEY.model_copy(update={"tables": tables})


def in_duck(view: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """The same tables, a list as DuckDB writes its type."""
    held = [
        t.model_copy(
            update={
                "columns": [
                    c.model_copy(update={"type": "varchar[]"}) if c.name == "said" else c
                    for c in t.columns
                ]
            }
        )
        for t in view.tables
    ]
    return view.model_copy(update={"tables": held})


def at(hour: int) -> datetime:
    return datetime(2031, 5, 4, hour)


def sheet(n: int, ref: str | None, desk: str | None = "d1", hour: int = 9, **more: Any) -> tuple:
    of = {"state": "D", "pages": 4, "weight": 1.5, "said": ["yes", "no"], "spot": "x", **more}
    return (n, ref, desk, at(hour), *of.values())


class Asks:
    """A source of these rows, and the queries it was asked, each within the bytes it had."""

    def __init__(
        self,
        rows: dict[str, list[tuple]],
        view: KnowledgeSnapshot = SURVEY,
        costs: int = 10,
        fails: tuple[int, ...] = (),
    ):
        self.db, self.costs, self.fails = loaded(in_duck(view), rows), costs, fails
        self.asked: list[tuple[str, int]] = []

    def __call__(self, cap: int) -> Any:
        def run(sql: str) -> QueryResult:
            self.asked.append((sql, cap))
            if len(self.asked) in self.fails:
                raise QueryFailed("SYNTAX", scanned_bytes=3)
            found = [[None if v is None else str(v) for v in r] for r in _ran(self.db, sql)]
            return QueryResult(columns=[], rows=found, scanned_bytes=self.costs)

        return run


def of(rows: list[tuple], *each: str, view: KnowledgeSnapshot = SURVEY, **more: Any) -> RowsAlike:
    asks = Asks({SHEETS: rows, **more.pop("others", {})}, view)
    return read_alike(view, SHEETS, each or ("form_ref",), asks, 10**6, read_on=DAY, **more)


def test_each_column_is_counted_by_the_things_whose_rows_differ_in_it():
    found = of(
        [
            sheet(1, "a"),
            sheet(2, "a"),
            sheet(3, "b", hour=9),
            sheet(4, "b", hour=10),
            sheet(5, "b", hour=10, pages=5),
            sheet(6, "c", pages=7),
            sheet(7, "c", pages=8),
            sheet(8, "lone", pages=9),
            sheet(9, None, pages=1),  # what says which thing it is of is lacking: of none
            sheet(10, None, pages=2),
        ]
    )
    assert (found.things, found.rows, found.same) == (3, 7, 1)
    assert found.apart == {"read_at": 1, "pages": 2}
    assert found.alike == ["desk_id", "state", "weight", "said", "spot"]
    assert (found.outcome, found.read_on, found.scanned_bytes) == ("read", DAY, 30)
    assert not found.written_again


def test_a_value_that_one_row_lacks_is_a_difference_and_one_they_all_lack_is_none():
    lacks = {"pages": None, "weight": None, "said": None, "state": None}
    found = of([sheet(1, "a", **lacks), sheet(2, "a", **lacks)])
    assert (found.apart, found.same) == ({}, 1)
    for name in lacks:
        found = of([sheet(1, "a", **{name: None}), sheet(2, "a")])
        assert (found.apart, found.same) == ({name: 1}, 0), name
    found = of([sheet(1, "a", desk=None), sheet(2, "a")])
    assert found.apart == {"desk_id": 1}


@pytest.mark.parametrize(
    ("values", "differs"),
    [
        ([math.nan, math.nan], False),
        ([math.nan, 1.5], True),
        ([1.5, math.nan, 1.5], True),
        ([1.5, 1.5, 1.5], False),
        ([1.5, 2.5], True),
    ],
)
def test_what_is_no_number_is_a_value_of_its_own(values: list[float], differs: bool):
    """On Trino it equals nothing, itself among it: neither its least nor its largest is asked
    where there is one (DuckDB takes it for one value, so the SQL is looked at too)."""
    asks = Asks({SHEETS: [sheet(n, "a", weight=w) for n, w in enumerate(values)]})
    found = read_alike(SURVEY, SHEETS, ["form_ref"], asks, 10**6)
    assert found.apart == ({"weight": 1} if differs else {})
    numbers = 'COUNT_IF(IS_NAN("weight")) = 0 THEN MIN("weight") <> MAX("weight")'
    assert numbers in asks.asked[0][0] and asks.asked[0][0].count('MIN("weight")') == 1


def test_a_list_is_compared_as_a_whole():
    found = of([sheet(1, "a", said=["yes", "no"]), sheet(2, "a", said=["no", "yes"])])
    assert found.apart == {"said": 1}


def test_a_column_whose_type_has_no_comparison_is_alike_in_none_that_is_known():
    [*others, spot] = SURVEY.table(SHEETS).columns
    shape = spot.model_copy(update={"type": "geometry"})
    shapes = with_table(SHEETS, columns=[*others, shape])
    rows = [sheet(1, "a"), sheet(2, "a"), sheet(3, "b"), sheet(4, "b")]
    asks = Asks({SHEETS: rows})
    found = read_alike(shapes, SHEETS, ["form_ref"], asks, 10**6)
    # Of every other column they are alike, which bears the rule out all the same.
    assert (found.apart, found.same, found.written_again) == ({"spot": 2}, 2, True)
    assert "spot" not in asks.asked[0][0]


def test_rows_are_of_one_thing_by_every_column_that_says_so():
    rows = [
        sheet(1, "a", "d1"),
        sheet(2, "a", "d2"),
        sheet(3, "a", "d1"),
        sheet(4, "a", None),
        sheet(5, "a", None),
    ]
    found = of(rows, "form_ref", "desk_id")
    assert (found.things, found.rows) == (1, 2) and "desk_id" not in found.alike


def test_what_puts_the_rows_in_order_is_to_differ():
    rows = [sheet(1, "a", hour=9), sheet(2, "a", hour=10), sheet(3, "b"), sheet(4, "b", pages=9)]
    assert of(rows).same == 0
    found = of(rows, order=["read_at"])
    assert (found.same, found.apart) == (1, {"read_at": 1, "pages": 1})
    # A table that holds nothing else has rows alike throughout.
    bare = with_table(SHEETS, columns=SURVEY.table(SHEETS).columns[:4])
    bare = bare.model_copy(update={"joins": []})
    found = of([r[:4] for r in rows], "form_ref", "desk_id", view=bare, order=["read_at"])
    assert (found.things, found.same, found.apart) == (2, 2, {"read_at": 1})


def test_columns_each_row_has_its_own_of_are_not_compared():
    of_two = with_table(SHEETS, unique_sets=[["pages"], ["state", "weight"]])
    found = of([sheet(1, "a", pages=1), sheet(2, "a", pages=2)], view=of_two)
    assert found.apart == {} and "pages" not in found.alike and "state" in found.alike


def test_nothing_that_repeats_says_nothing():
    found = of([sheet(1, "a"), sheet(2, "b")])
    assert (found.things, found.rows, found.same) == (0, 0, 0)
    assert (found.read, found.written_again, found.hung) == (True, False, [])


# ---- the rows of other tables -------------------------------------------------------------

TWICE = [sheet(1, "a"), sheet(2, "a"), sheet(3, "b"), sheet(4, "b"), sheet(5, "lone")]


def hung(rows: list[tuple], sheets: list[tuple] = TWICE) -> Hung:
    """What is read of the marks of those sheets."""
    found = of(sheets, others={MARKS: rows})
    [marks] = [h for h in found.hung if h.table == MARKS]
    assert marks.join == f"{MARKS}->{SHEETS}"
    return marks


def test_rows_written_again_with_the_rows_they_belong_to_go_along_with_them():
    marks = [(1, 1, 10, 3), (2, 1, 11, 4), (3, 2, 10, 3), (4, 2, 11, 4), (5, 3, 10, 5)]
    marks += [(6, 4, 10, 5), (7, 5, 10, 1)]
    assert (hung(marks).how, hung(marks).things) == ("along", 2)
    # As often under each: a mark written twice under one is no copy of one written once.
    assert hung([*marks, (8, 1, 10, 3)]).how == "mixed"
    assert hung([*marks, (8, 1, 10, 3), (9, 2, 10, 3)]).how == "along"
    # Another score is another mark, and one that lacks its score is one like another.
    assert hung([(1, 1, 10, 3), (2, 2, 10, 4)]).how == "mixed"
    assert hung([(1, 1, 10, None), (2, 2, 10, None)]).how == "along"


def test_rows_of_one_of_them_alone_are_rows_of_their_own():
    found = hung([(1, 1, 10, 3), (2, 1, 11, 4), (3, 4, 10, 5), (4, 5, 10, 5)])
    assert (found.how, found.things) == ("own", 2)
    # Of one thing along and of another its own: nothing says which of those rows count.
    assert hung([(1, 1, 10, 3), (2, 2, 10, 3), (3, 3, 10, 5)]).how == "mixed"


def test_of_three_rows_two_of_which_have_the_same_rows_there_not_all_were_written_again():
    three = [sheet(1, "a"), sheet(2, "a"), sheet(3, "a")]
    assert hung([(1, 1, 10, 3), (2, 2, 10, 3)], three).how == "mixed"
    assert hung([(1, 1, 10, 3), (2, 2, 10, 3), (3, 3, 10, 3)], three).how == "along"


def test_rows_that_belong_to_none_of_them_are_none():
    assert hung([(1, 5, 10, 3), (2, None, 10, 3)]) == Hung(
        join=f"{MARKS}->{SHEETS}", table=MARKS, how="none"
    )


def test_only_rows_that_name_these_by_their_counted_key_hang_on_them():
    assert [j.child_table for j in hanging(SURVEY, SURVEY.table(SHEETS))] == [MARKS, QUERIES]
    assert [j.child_table for j in hanging(SURVEY, SURVEY.table(DESKS))] == [SHEETS]

    def changed(**more: Any) -> list[str]:
        joins = [j.model_copy(update=more) if j.child_table == MARKS else j for j in SURVEY.joins]
        view = SURVEY.model_copy(update={"joins": joins})
        return [j.child_table for j in hanging(view, view.table(SHEETS))]

    assert changed(pairs=[("sheet_id", "pages")]) == [QUERIES]
    assert changed(pairs=[("sheet_id", "sheet_id"), ("question", "pages")]) == [QUERIES]
    assert changed(pairs=[("sheet_id", "form_ref")]) == [QUERIES]  # no comparison, and no key
    assert changed(child_table=SHEETS) == [QUERIES]
    assert changed(parent_repeats=True) == [QUERIES]
    unknown = SURVEY.table(SHEETS).model_copy(update={"key_verified": False})
    assert hanging(SURVEY, unknown) == []
    view = with_table(MARKS, source_id="another")
    assert [j.child_table for j in hanging(view, view.table(SHEETS))] == [QUERIES]


def test_a_join_of_the_table_with_itself_changes_nothing_that_is_read():
    """A sheet that names the one it was read in again as, joined to it or not."""
    sheets = SURVEY.table(SHEETS)
    names = {"columns": [*sheets.columns, ident("read_as")]}
    view = with_table(SHEETS, **names)
    own = join(SHEETS, SHEETS, ("read_as", "sheet_id"))
    found, asked = [], []
    for joins in (view.joins, [*view.joins, own]):
        read = view.model_copy(update={"joins": joins})
        rows = [(*sheet(1, "a"), None), (*sheet(2, "a"), 1), (*sheet(3, "b"), None)]
        asks = Asks({SHEETS: rows, MARKS: [(1, 1, 1, 5), (2, 2, 1, 5)]}, read)
        found.append(read_alike(read, SHEETS, ("form_ref",), asks, 10**6, read_on=DAY))
        asked.append(asks.asked)
    assert found[0] == found[1] and asked[0] == asked[1]
    assert (found[0].outcome, found[0].things, found[0].apart) == ("read", 1, {"read_as": 1})


# ---- what may be read ------------------------------------------------------------------------


def test_what_is_scanned_is_one_budget_and_past_it_nothing_is_known():
    asks = Asks({SHEETS: TWICE}, costs=40)
    found = read_alike(SURVEY, SHEETS, ["form_ref"], asks, 100)
    assert [cap for _, cap in asks.asked] == [100, 60, 20] and found.scanned_bytes == 120
    asks = Asks({SHEETS: TWICE}, costs=60)
    found = read_alike(SURVEY, SHEETS, ["form_ref"], asks, 100)
    assert (found.outcome, found.read, found.alike) == ("over_budget", False, [])
    assert len(asks.asked) == 2 and not found.written_again


def test_with_no_time_left_nothing_more_is_asked():
    left = iter([1.0, 0.0])
    asks = Asks({SHEETS: TWICE})
    found = read_alike(SURVEY, SHEETS, ["form_ref"], asks, 100, time_left=lambda: next(left))
    assert (found.outcome, len(asks.asked), found.read_on is None) == ("over_time", 1, False)


@pytest.mark.parametrize("which", [1, 2])
def test_a_query_that_fails_leaves_it_unknown_and_says_so(which: int):
    asks = Asks({SHEETS: TWICE}, fails=(which,))
    found = read_alike(SURVEY, SHEETS, ["form_ref"], asks, 100)
    assert (found.outcome, found.things) == ("failed", 0) and "SYNTAX" in found.reason
    assert len(asks.asked) == which


def test_of_a_partitioned_table_what_it_may_scan_is_bounded_before_it_is_asked():
    """One whose bound is not known, or past what may be scanned, is not begun."""
    days = column("day", "string", "time", partition_key=True)
    view = with_table(
        SHEETS,
        columns=[*SURVEY.table(SHEETS).columns, days],
        temporal_partition_keys=["day"],
        partition_columns=["day"],
    )
    asks = Asks({}, view)
    found = read_alike(view, SHEETS, ["form_ref"], asks, 100)
    assert (found.outcome, asks.asked) == ("over_bound", [])
