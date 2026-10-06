"""The plan compiler beside phase 1 on the answer path (query/plan/shadow.py): the shadow
line written without changing the answer, and the shapes switched to the plan's SQL."""

import hashlib
import json
import logging
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from knoria_core.analysis.athena import QueryResult
from knoria_core.query import plan as plan_compiler
from knoria_core.query.answer import answer
from knoria_core.query.engines import ReplayEngine
from knoria_core.query.plan import Unsupported, compile_plan
from knoria_core.query.plan.nodes import Meet, walk
from knoria_core.query.plan.shadow import (
    SHAPES,
    PlanUse,
    Shadow,
    digest,
    named_shapes,
    shapes_of,
    unplanned_field,
)
from knoria_core.query.spec import (
    Between,
    ColumnRef,
    Condition,
    DatePoint,
    Derived,
    Dimension,
    Funnel,
    Gap,
    InnerQuery,
    Measure,
    MeasureCompare,
    Period,
    QuerySpec,
    RowsIn,
    Step,
    TopPerGroup,
    Window,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_resolve import SHOP, T
from test_plan_shapes import ROWS
from test_query_semantics import _plain, _ran, loaded

JULY = Period(
    start=date(2026, 7, 1),
    end=date(2026, 7, 31),
    column=ColumnRef(table="dw.orders", column="ordered_on"),
)
BY_STATUS = QuerySpec(
    answerable=True,
    measures=[Measure(table="dw.orders", aggregation="sum", column="amt", label="금액")],
    dimensions=[Dimension(table="dw.orders", column="status", label="상태")],
    period=JULY,
)
BINNED = BY_STATUS.model_copy(
    update={"dimensions": [Dimension(table="dw.orders", column="amt", label="금액대", bins=[2.0])]}
)


def _asked(spec: QuerySpec, plan: PlanUse, snapshot=SHOP):
    """The spec answered on DuckDB, and the SQL each run was given."""
    db = loaded(snapshot, ROWS)
    ran: list[str] = []

    def run_sql(base_table: str, sql: str, *checked: str, **_) -> QueryResult:
        # As the runner does (questions.sql_runner): its source is the base table's.
        snapshot.table(base_table)
        ran.append(sql)
        rows = [[None if v is None else str(_plain(v)) for v in r] for r in _ran(db, sql)]
        return QueryResult(columns=[], rows=rows, scanned_bytes=1234)

    found = answer(
        "질문",
        snapshot,
        client=None,
        model_id="m",
        run_sql=run_sql,
        today=T,
        engine=ReplayEngine(spec),
        plan=plan,
    )
    return found, ran


def _lines(caplog) -> list[dict]:
    return [
        json.loads(r.getMessage().removeprefix("plan.shadow "))
        for r in caplog.records
        if r.getMessage().startswith("plan.shadow ")
    ]


def _same(a, b) -> bool:
    keep = {"status", "sql", "columns", "rows", "notes", "scanned_bytes"}
    return a.model_dump(include=keep) == b.model_dump(include=keep)


def test_the_shadow_line_is_written_and_the_phase_1_answer_is_unchanged(caplog):
    alone, _ = _asked(BY_STATUS, PlanUse())
    with caplog.at_level(logging.INFO, logger="knoria_core.query.plan.shadow"):
        shadowed, ran = _asked(BY_STATUS, PlanUse(shadow=True))
    assert shadowed.status == "answered" and _same(alone, shadowed)
    [line] = _lines(caplog)
    planned = compile_plan(SHOP, BY_STATUS, today_is=T, question="질문")
    # The spec as it compiled (settled).
    assert line["spec_hash"] == digest(shadowed.spec.model_dump_json())
    assert line["phase1_sql"] == digest(ran[0]) and line["plan_sql"] == digest(planned.sql)
    assert line["sql_equal"] is (ran[0] == planned.sql)
    assert line["ran"] == "phase1" and line["shapes"] == ["single"]
    assert line["scanned_bytes"] == 1234 and len(line["result"]) == 16
    assert line["plan_code"] is None and line["phase1_ms"] >= 0 and line["plan_ms"] >= 0
    # Digests and codes only: no table, column, value or label of the data.
    text = json.dumps(line, ensure_ascii=False)
    for named in ("orders", "status", "amt", "CANCEL", "OK", "금액", "상태"):
        assert named not in text


def test_nothing_of_the_plan_runs_or_is_logged_when_it_is_off(caplog, monkeypatch):
    monkeypatch.setattr(plan_compiler, "compile_plan", lambda *a, **k: pytest.fail("compiled"))
    with caplog.at_level(logging.INFO, logger="knoria_core.query.plan.shadow"):
        found, _ = _asked(BY_STATUS, PlanUse())
    assert found.status == "answered" and not _lines(caplog)


@pytest.mark.parametrize(
    ("raised", "code", "field", "error"),
    [
        (RuntimeError("boom"), "plan.crash", None, "RuntimeError"),
        (
            Unsupported("plan.unplanned", field="measures[0].gap"),
            "plan.unplanned",
            "measures[0].gap",
            None,
        ),
        (
            Unsupported("plan.unplanned", field="a name (with a value)"),
            "plan.unplanned",
            "digest:" + digest("a name (with a value)"),
            None,
        ),
    ],
)
def test_a_plan_refusal_or_crash_is_logged_and_changes_no_answer(
    caplog, monkeypatch, raised, code, field, error
):
    alone, _ = _asked(BY_STATUS, PlanUse())

    def refused(*_, **__):
        raise raised

    monkeypatch.setattr(plan_compiler, "compile_plan", refused)
    with caplog.at_level(logging.INFO, logger="knoria_core.query.plan.shadow"):
        # Switched too: a spec the plan does not plan runs phase 1.
        found, _ = _asked(BY_STATUS, PlanUse(shadow=True, shapes=frozenset({"single"})))
    assert _same(alone, found)
    [line] = _lines(caplog)
    assert (line["plan_code"], line["plan_field"], line["plan_error"]) == (code, field, error)
    assert line["plan_sql"] is None and line["sql_equal"] is False and line["ran"] == "phase1"


def test_a_plan_crash_keeps_its_spec_with_the_answer_never_in_the_line(caplog, monkeypatch):
    """2026-10-05, b6: a PlanBug since the flip could not be reproduced, its spec stored
    nowhere. The answer keeps the record (the spec compiled, the exception, the plan's
    frames), read back by its spec_hash; the logged line holds the hash alone."""
    from knoria_core.query.plan import check

    monkeypatch.setattr(check, "unconsumed", lambda plan, spec: ["parts"])
    with caplog.at_level(logging.INFO, logger="knoria_core.query.plan.shadow"):
        found, _ = _asked(BY_STATUS, PlanUse(shadow=True, shapes=frozenset({"single"})))
    assert found.status == "answered"
    [line] = _lines(caplog)
    crash = found.plan_crash
    assert crash is not None and crash.spec_hash == line["spec_hash"]
    # The spec as it was compiled (settled): its digest is the line's hash.
    assert digest(crash.spec.model_dump_json()) == crash.spec_hash
    assert crash.error.startswith("PlanBug")
    assert any(f.startswith("check.py:") for f in crash.frames)
    # The line names no table, column or value of the spec.
    assert "dw.orders" not in json.dumps(line) and "dw.orders" in crash.model_dump_json()


def test_with_the_switch_set_a_listed_shape_runs_the_plan_s_sql_and_another_phase_1(caplog):
    planned = compile_plan(SHOP, BY_STATUS, today_is=T, question="질문").sql
    alone, first = _asked(BY_STATUS, PlanUse())
    with caplog.at_level(logging.INFO, logger="knoria_core.query.plan.shadow"):
        switched, ran = _asked(BY_STATUS, PlanUse(shapes=frozenset({"single", "over"})))
    assert ran == [planned] and switched.status == "answered"
    assert (switched.columns, switched.rows) == (alone.columns, alone.rows)
    assert [line["ran"] for line in _lines(caplog)] == ["plan"]
    # A spec of a shape not listed runs phase 1; taking a shape out reverts it at once.
    binned_plan = compile_plan(SHOP, BINNED, today_is=T, question="질문").sql
    _, ran = _asked(BINNED, PlanUse(shapes=frozenset({"single"})))
    assert ran and ran[0] != binned_plan
    _, ran = _asked(BINNED, PlanUse(shapes=frozenset({"bins"})))
    assert ran == [binned_plan]
    _, ran = _asked(BY_STATUS, PlanUse(shapes=frozenset()))
    assert ran == first


def test_a_field_the_plan_does_not_plan_names_no_column_of_the_data():
    """The refusal of a time written as text names a code, not the column (it is logged)."""
    logs = next(t for t in SHOP.tables if t.id == "dw.logs")
    timed = logs.model_copy(
        update={
            "columns": [
                c.model_copy(update={"values": ["2026-07-01 10:00:00"]})
                if c.name == "event_dt"
                else c
                for c in logs.columns
            ]
        }
    )
    snapshot = SHOP.model_copy(
        update={"tables": [timed if t.id == "dw.logs" else t for t in SHOP.tables]}
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="dw.logs",
                aggregation="avg",
                label="간격",
                gap=Gap(by="event_dt", per="user_id", unit="hour"),
            )
        ],
    )
    with pytest.raises(Unsupported) as refused:
        compile_plan(snapshot, spec, today_is=T)
    assert refused.value.params["field"] == "time.text_form"
    assert unplanned_field(refused.value.params["field"]) == "time.text_form"


COUNT = Measure(table="dw.orders", aggregation="count", label="건수")
BY_DAY = Dimension(table="dw.orders", column="ordered_on", label="일", time_grain="day")
BY_USER = Dimension(table="dw.orders", column="user_id", label="사용자")
ORDERED = ColumnRef(table="dw.orders", column="ordered_on")


def _of(**fields) -> QuerySpec:
    return QuerySpec(answerable=True, **{"measures": [COUNT], "period": JULY, **fields})


SHAPED = {
    "single": _of(),
    "derived": _of(
        measures=[COUNT, Measure(label="누적", derive=Derived(op="running_total", of=0))],
        dimensions=[BY_DAY],
    ),
    "shift": _of(
        measures=[COUNT, COUNT.model_copy(update={"period_shift": "previous", "label": "전월"})],
        dimensions=[BY_USER],
    ),
    "across": _of(
        measures=[COUNT, Measure(table="dw.logs", aggregation="count", label="로그")],
        dimensions=[Dimension(table="dw.users", column="guild_id", label="길드")],
        period=None,
    ),
    "first_last": _of(
        measures=[
            Measure(
                table="dw.orders",
                aggregation="first",
                column="shipped_on",
                by="ordered_on",
                label="처음",
            )
        ],
        dimensions=[BY_USER],
        period=None,
    ),
    "bins": _of(
        dimensions=[Dimension(table="dw.orders", column="amt", label="금액", bins=[1, 10])]
    ),
    "between": _of(
        measures=[
            Measure(
                table="dw.users",
                aggregation="avg",
                label="첫 주문까지",
                between=Between(
                    start=DatePoint(table="dw.users", column="signup_on"),
                    end=DatePoint(table="dw.orders", column="ordered_on", pick="earliest"),
                ),
            )
        ],
        period=None,
    ),
    "window": _of(
        windows=[Window(column=ORDERED, anchor=ORDERED, anchor_pick="earliest", end_days=7)]
    ),
    "gap": _of(
        measures=[
            Measure(
                table="dw.orders",
                aggregation="avg",
                label="간격",
                gap=Gap(by="ordered_on", per="user_id"),
            )
        ]
    ),
    "rank": _of(
        dimensions=[BY_USER, BY_DAY], top_per_group=TopPerGroup(dimension=0, n=1, measure=0)
    ),
    "compare": _of(dimensions=[BY_USER], compare=[MeasureCompare(measure=0, op=">", value=1)]),
    "rows_in": _of(measures=[COUNT.model_copy(update={"rows_in": [RowsIn(table="dw.logs")]})]),
    "over": _of(
        over=InnerQuery(measures=[COUNT], dimensions=[BY_USER], period=JULY),
        measures=[Measure(table="over", aggregation="avg", column="m0", label="평균")],
    ),
    "funnel": _of(
        measures=[],
        funnel=Funnel(
            table="dw.orders",
            subject="user_id",
            time="ordered_on",
            steps=[
                Step(label="a"),
                Step(
                    label="b",
                    filters=[Condition(table="dw.orders", column="status", op="=", value="OK")],
                ),
            ],
        ),
    ),
}


@pytest.mark.parametrize("shape", sorted(SHAPED))
def test_a_spec_s_shapes_are_read_from_its_plan(shape):
    """Each of the switch's shapes, named exactly as the switch lists it, from a spec of it
    (a top n per group is ranked after it is derived)."""
    found = shapes_of(compile_plan(SHOP, SHAPED[shape], today_is=T))
    assert found == ({"derived", "rank"} if shape == "rank" else {shape})


def test_a_last_value_is_of_first_last_and_figures_met_unmoved_are_across():
    """A last value is a first_last shape as a first is; a Meet that names no part's move
    (shifts left empty) meets figures of several tables, unmoved."""
    last = SHAPED["first_last"].measures[0].model_copy(update={"aggregation": "last"})
    spec = SHAPED["first_last"].model_copy(update={"measures": [last]})
    assert shapes_of(compile_plan(SHOP, spec, today_is=T)) == {"first_last"}
    compiled = compile_plan(SHOP, SHAPED["across"], today_is=T)
    [meet] = [n for n in walk(compiled.plan) if isinstance(n, Meet)]
    unnamed = _within(compiled.plan, meet, replace(meet, shifts=()))
    assert shapes_of(replace(compiled, plan=unnamed)) == {"across"}


def test_the_shapes_are_read_of_a_planned_spec_only():
    compiled = compile_plan(SHOP, SHAPED["single"], today_is=T)
    with pytest.raises(AssertionError):
        shapes_of(replace(compiled, bound=None))


def _within(plan, old, new):
    """`plan` with the node `old` replaced by `new` along its inputs."""
    if plan is old:
        return new
    inner = getattr(plan, "input", None)
    return replace(plan, input=_within(inner, old, new)) if inner is not None else plan


def test_every_shape_the_switch_names_is_read_from_some_plan():
    assert set(SHAPED) == SHAPES


def test_the_switch_names_only_its_shapes():
    assert named_shapes(" single, bins ,,") == {"single", "bins"}
    assert named_shapes("") == frozenset()
    with pytest.raises(ValueError) as unknown:
        named_shapes("single,binz")
    assert str(unknown.value) == (
        f"unknown plan shapes ['binz']; known: {', '.join(sorted(SHAPES))}"
    )


def test_a_value_s_digest_is_of_its_json_as_written_unescaped():
    """Text is digested as it is; anything else as its JSON, a value JSON cannot say as its
    text, a letter outside ASCII as itself (the digest a log line is compared by)."""

    def sha(text: str) -> str:
        return hashlib.sha256(text.encode()).hexdigest()[:16]

    assert digest("금액") == sha("금액")
    assert digest({"상태": [1, date(2026, 7, 1)]}) == sha('{"상태": [1, "2026-07-01"]}')


@pytest.mark.parametrize(
    ("phase1", "plan", "equal"),
    [("a", "a", True), ("a", "b", False), (None, None, False), (None, "a", False)],
)
def test_the_two_sqls_are_equal_only_when_phase_1_compiled_one(phase1, plan, equal):
    assert Shadow("h", phase1_sql=phase1, plan_sql=plan).line()["sql_equal"] is equal


def test_the_shadow_line_carries_the_run_s_code_and_is_logged_with_its_keys_sorted(caplog):
    assert Shadow("h").line()["run_code"] is None
    assert Shadow("h", run_code="run.timeout").line()["run_code"] == "run.timeout"
    with caplog.at_level(logging.INFO, logger="knoria_core.query.plan.shadow"):
        Shadow("h", run_code="run.timeout").write()
    [record] = [r.getMessage() for r in caplog.records]
    written = record.removeprefix("plan.shadow ")
    assert list(json.loads(written)) == sorted(Shadow("h").line())


@pytest.mark.parametrize("shape", sorted(SHAPED))
def test_a_switched_shape_is_answered_end_to_end_by_the_plan(shape):
    """With its shapes switched, a spec of each shape runs the plan's SQL through the
    whole answer path: the run in its base table's source, its rows read and laid out
    (the flip of 2026-10-06: an over question's base table was "over", no table, and
    every one failed with StopIteration once switched; the shadow had compiled them)."""
    spec = SHAPED[shape]
    planned = compile_plan(SHOP, spec, today_is=T, question="질문")
    assert any(t.id == planned.base_table for t in SHOP.tables), planned.base_table
    switched = PlanUse(shadow=True, shapes=frozenset(shapes_of(planned)) & SHAPES)
    found, ran = _asked(spec, switched)
    assert ran and ran[0] == planned.sql, shape
    assert found.status == "answered" and found.columns, (shape, found.status, found.message)
    assert not [f for f in found.fallthrough if f.kind == "crash"], found.fallthrough


def test_a_plan_result_the_answer_cannot_lay_out_is_coded_and_phase_1_answers(caplog, monkeypatch):
    """A switched plan whose outputs are not the columns the answer lays out (a name
    column it says it joins, not returned) is not run: plan.render_mismatch, phase 1's."""
    real = plan_compiler.compile_plan

    def naming(*args, **kwargs):
        return replace(real(*args, **kwargs), name_columns={"d0": "status_name"})

    monkeypatch.setattr(plan_compiler, "compile_plan", naming)
    alone, first = _asked(BY_STATUS, PlanUse())
    with caplog.at_level(logging.INFO, logger="knoria_core.query.plan.shadow"):
        found, ran = _asked(BY_STATUS, PlanUse(shapes=frozenset({"single"})))
    assert ran == first and _same(found, alone)
    [line] = _lines(caplog)
    assert line["plan_code"] == "plan.render_mismatch" and line["ran"] != "plan"


def test_the_spec_path_failing_on_its_own_mistake_is_coded_and_keeps_its_spec(caplog):
    """An exception the path does not expect fails the path, never the question: coded
    (crash), the spec kept, its type and frames logged, never its message."""

    def broken(base_table: str, sql: str, *checked: str, **_) -> QueryResult:
        raise StopIteration  # what the over questions met (2026-10-06)

    with caplog.at_level(logging.WARNING, logger="knoria_core.query.answer"):
        found = answer(
            "질문",
            SHOP,
            client=None,
            model_id="m",
            run_sql=broken,
            today=T,
            engine=ReplayEngine(BY_STATUS),
        )
    assert found.status == "failed" and found.spec is not None
    assert [f.kind for f in found.fallthrough] == ["crash"]
    [logged] = [r.getMessage() for r in caplog.records if "spec_path_failed" in r.getMessage()]
    said = json.loads(logged.removeprefix("answer.spec_path_failed "))
    assert said["error"] == "StopIteration" and said["frames"], said


def test_a_base_table_the_knowledge_does_not_hold_is_a_plan_bug():
    """The table the answer path runs the SQL in is one of the knowledge, an inner
    query's for a question over it (as phase 1's); one it does not hold is the plan's
    bug, caught where it compiles (and so phase 1's answer), never at the run."""
    from knoria_core.query.plan import PlanBug, _base_table
    from knoria_core.query.plan.resolve import resolve

    bound = resolve(SHOP, SHAPED["over"], today=T)
    assert _base_table(SHOP, bound) == "dw.orders"
    held = SHOP.model_copy(update={"tables": [t for t in SHOP.tables if t.id != "dw.orders"]})
    with pytest.raises(PlanBug) as bug:
        _base_table(held, bound)
    assert bug.value.code == "bug.base_table"


def test_with_every_shape_switched_the_plan_s_refusal_is_the_answer_s(caplog, monkeypatch):
    """2026-10-06 (d5): a plan refusal fell back to phase 1, whose reading of the same spec
    showed a count as a ratio (a division the plan did not plan, phase 1 dropped). With
    every shape switched the plan's refusal is final: coded, said, its code the answer's
    refusal, phase 1 not run on it. Fewer switched (the kill switch) is phase 1's again;
    a crash, the plan's mistake, is phase 1's too while it is kept."""

    def refused(*_, **__):
        raise Unsupported("plan.unplanned", field="measures[0].divide_by")

    monkeypatch.setattr(plan_compiler, "compile_plan", refused)
    every = PlanUse(shadow=True, shapes=named_shapes("all"))
    assert every.shapes == SHAPES
    assert every.final and not PlanUse(shapes=frozenset({"single"})).final
    with caplog.at_level(logging.INFO, logger="knoria_core.query.plan.shadow"):
        found, ran = _asked(BY_STATUS, every)
    assert found.status != "answered" and not ran, (found.status, ran)
    assert found.refusal is not None and found.refusal.code == "plan.unplanned"
    lines = _lines(caplog)
    assert lines and all(
        line["ran"] == "plan" and line["plan_code"] == "plan.unplanned" for line in lines
    )
    # The kill switch: fewer shapes switched, phase 1 answers it as before.
    alone, _ = _asked(BY_STATUS, PlanUse())
    switched, _ = _asked(BY_STATUS, PlanUse(shadow=True, shapes=SHAPES - {"single"}))
    assert _same(switched, alone)

    def crashed(*_, **__):
        raise RuntimeError("the plan's mistake")

    monkeypatch.setattr(plan_compiler, "compile_plan", crashed)
    kept, _ = _asked(BY_STATUS, every)
    assert _same(kept, alone) and kept.plan_crash is not None
