"""2026-10-25 U review, synthetic: a family keeps its name when one member's label gains a
qualifier word (fix 4); days written as a condition on a time column held as text are
the period, a time of day or a literal written apart from the stored values refused,
and nothing found by a literal unlike its column's values is read again and said (fix 5);
a default filter's reach proposes one column a table (fix 7)."""

import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_early_choice import knowing as licences
from test_early_choice import licence
from test_query import FakeModel
from test_query_semantics import column, snapshot, table

from core.analysis.athena import QueryResult
from core.query.alike_tables import family_asked
from core.query.answer import answer
from core.query.key_days import KeyConditionRefused, as_period
from core.query.plan import compile_plan
from core.query.spec import Condition, Dimension, Measure, QuerySpec

# --- 4. A family's name from its members' marks -----------------------------------------


def test_a_family_keeps_its_name_when_one_label_gains_a_qualifier():
    base = licences()
    relabelled = base.model_copy(
        update={
            "tables": [
                licence("eu"),
                licence("us").model_copy(update={"label": "KC 등록 라이선스(US)"}),
                *base.tables[2:],
            ]
        }
    )
    asked = family_asked(relabelled, "KC 라이선스 잔여 수량 알려줘")
    assert asked is not None and len(asked.options) == 2
    # Labels apart by words holding no member's mark: no family name, nothing asked.
    apart = base.model_copy(
        update={
            "tables": [
                licence("eu").model_copy(update={"label": "KC 라이선스 원장"}),
                licence("us").model_copy(update={"label": "KC 라이선스 사본 목록"}),
                *base.tables[2:],
            ]
        }
    )
    assert family_asked(apart, "KC 라이선스 잔여 수량 알려줘") is None


# --- 5. Days on a time column held as text ----------------------------------------------

STORED = ["2026-07-31T04:58:44.921Z", "2026-07-30T11:02:09.004Z", "2026-07-29T23:59:01.500Z"]
DEVICES = table(
    "dw.devices",
    [
        column("device_id", "string", "identifier"),
        column("createtime", "string", "time", values=STORED),
        column("model", "string", "code"),
    ],
    role="dimension",
)
KNOWN = snapshot([DEVICES])


def listed(*filters: Condition) -> QuerySpec:
    return QuerySpec(
        answerable=True,
        dimensions=[Dimension(table="dw.devices", column="device_id", label="단말")],
        filters=list(filters),
    )


def created(op: str, value) -> Condition:
    return Condition(table="dw.devices", column="createtime", op=op, value=value)


def test_a_day_written_on_a_text_time_column_is_the_period():
    spec = listed(created("between", ["2026-07-31 00:00:00", "2026-07-31 23:59:59"]))
    read = as_period(KNOWN, spec)
    assert read.filters == [] and read.period is not None
    assert (read.period.start, read.period.end) == (date(2026, 7, 31), date(2026, 7, 31))
    sql = compile_plan(KNOWN, spec, today_is=date(2026, 8, 1)).sql
    assert "2026-07-31 00:00:00" not in sql and "2026-07-31 23:59:59" not in sql
    # A day by its date alone is left to the plan, which reads each row's day
    # (test_plan_compile: a text time column's days).
    dated = listed(created("=", "2026-07-31"))
    assert as_period(KNOWN, dated) == dated


UTC = [
    "2026-07-31T00:00:10Z",
    "2026-07-31T00:00:40Z",
    "2026-07-31T12:00:00Z",
    "2026-07-31T23:59:00Z",
    "2026-07-31T23:59:30Z",
]


def _counted(bounds: list[str], op: str = "between", stored: list[str] = UTC) -> list[list[str]]:
    from test_query_semantics import _ran, loaded

    from core.query.plan import answer_rows

    devices = table(
        "dw.made",
        [
            column("device_id", "string", "identifier"),
            column("created_at", "string", "time", values=stored),
        ],
        role="dimension",
    )
    known = snapshot([devices])
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.made", aggregation="count", label="기기 수")],
        filters=[Condition(table="dw.made", column="created_at", op=op, value=bounds)],
    )
    compiled = compile_plan(known, spec, today_is=date(2026, 8, 1))
    with loaded(known, {"dw.made": [(str(i), v) for i, v in enumerate(stored)]}) as db:
        own, _ = answer_rows(compiled, [list(r) for r in _ran(db, compiled.sql)])
    return [[str(v) for v in r] for r in own]


def test_a_time_of_day_keeps_its_exact_bounds_never_its_whole_day():
    """Review bc73f5177: 00:00:30 .. 23:59:00 was read as the day (5 rows, not 3)."""
    assert _counted(["2026-07-31T00:00:30Z", "2026-07-31T23:59:00Z"]) == [["3"]]
    assert _counted(["2026-07-31 00:00:30", "2026-07-31 23:59:00"]) == [["3"]]
    # The whole day, exactly: every row of it.
    assert _counted(["2026-07-31T00:00:00Z", "2026-07-31T23:59:59Z"]) == [["5"]]
    hours = listed(created("between", ["2026-07-31 09:00:00", "2026-07-31 18:00:00"]))
    assert as_period(KNOWN, hours) == hours  # kept, compared as instants
    # Over values stored with an offset from UTC: refused, never compared as text.
    zoned = table(
        "dw.zoned",
        [column("created_at", "string", "time", values=["2026-07-31T09:00:00+09:00"] * 3)],
    )
    with pytest.raises(KeyConditionRefused):
        as_period(
            snapshot([zoned]),
            QuerySpec(
                answerable=True,
                filters=[
                    Condition(
                        table="dw.zoned", column="created_at", op=">=", value="2026-07-31T09:00:00Z"
                    )
                ],
            ),
        )


def test_a_day_given_with_an_offset_is_that_zone_s_day_and_a_list_keeps_every_instant():
    """Review 7a258b7f6: a +09:00 day was read as UTC's (2 rows, not 3); an = list of two
    instants kept its first (1, not 2)."""
    stored = [
        "2026-07-30T16:00:00Z",
        "2026-07-30T20:00:00Z",
        "2026-07-31T10:00:00Z",
        "2026-07-31T16:00:00Z",
    ]
    seoul = ["2026-07-31T00:00:00+09:00", "2026-07-31T23:59:59+09:00"]
    assert _counted(seoul, stored=stored) == [["3"]]
    assert _counted(["2026-07-30T15:00:00Z", "2026-07-31T14:59:59Z"], stored=stored) == [["3"]]
    # Part of that day (01:00 is 16:00 UTC the day before, the first row's instant).
    part = ["2026-07-31T01:00:00+09:00", "2026-07-31T23:59:00+09:00"]
    assert _counted(part, stored=stored) == [["3"]]
    assert _counted(["2026-07-31T01:00:01+09:00", part[1]], stored=stored) == [["2"]]
    for op in ("=", "in"):
        assert _counted([UTC[1], UTC[2]], op=op) == [["2"]], op


def test_nothing_found_by_a_literal_unlike_its_column_is_read_again_and_said():
    serials = table(
        "dw.units",
        [
            column("unit_id", "string", "identifier"),
            column("serial", "string", "code", values=["R5-001-A", "R5-002-B", "R5-003-C"]),
        ],
        role="dimension",
    )
    known = snapshot([serials])
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.units", aggregation="count", label="단말 수")],
        filters=[Condition(table="dw.units", column="serial", op="=", value="R5001A")],
    )
    model = FakeModel(spec.model_dump(mode="json"))
    got = answer(
        "R5001A 단말 수", known, client=model, model_id="m",
        run_sql=lambda *a: QueryResult(["m0"], [["0"]], 0), today=date(2026, 8, 1),
    )  # fmt: skip
    assert len(model.calls) >= 2  # read again with the stored form said
    assert "answer.literal_unlike_values" in [n.code for n in got.notes]


# --- 7. One column a table in a default filter's reach ----------------------------------


def test_a_default_filter_s_reach_proposes_one_column_a_table():
    """U review No 47: an upload table holds its own customer and its uploader's; held
    together, two conditions where one is meant. The one named as the term's own is
    proposed."""
    from test_default_filter import DEVICES as OWN_DEVICES
    from test_default_filter import knowing as customers
    from test_default_filter import ours

    from core.knowledge.model import Concept, ConceptBinding, TermRef
    from core.query.default_filter import uncovered

    uploads = table(
        "dw.uploads",
        [
            column("upload_id", "string", "identifier"),
            column("customer_id", "string", "identifier"),
            column("uploader_customer_id", "string", "identifier", values=["c-001"]),
        ],
    )
    term = ours(refers=[TermRef(table=OWN_DEVICES, column="customer_id", values=["c-001"])])
    base = customers(term)
    known = base.model_copy(
        update={
            "tables": [*base.tables, uploads],
            "concepts": [
                Concept(
                    name="customer", label="고객사",
                    bindings=[
                        ConceptBinding(table=OWN_DEVICES, columns=["customer_id"]),
                        ConceptBinding(table="dw.uploads", columns=["customer_id"]),
                        ConceptBinding(table="dw.uploads", columns=["uploader_customer_id"]),
                    ],
                )
            ],
        }
    )  # fmt: skip
    found = [(r.table, r.column) for r in uncovered(known, known.terms[0])]
    assert found == [("dw.uploads", "customer_id")]
