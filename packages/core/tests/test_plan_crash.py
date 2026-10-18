"""The plan compiler alone on the answer path (5b, 2026-10-07): its refusal is the answer's
reason, and its own mistake (plan.crash, plan.render_mismatch) is coded, logged at ERROR by
the spec's digest, its record kept with the answer, and passed on to a later path: never
another compiler's reading, never uncaught."""

import hashlib
import json
import logging
import sys
from datetime import date
from pathlib import Path

from core.analysis.athena import QueryResult
from core.query import answer as answer_path
from core.query.answer import answer, goes_on
from core.query.engines import ReplayEngine
from core.query.path import Path as LaterPath
from core.query.path import PathAnswer
from core.query.plan import Unsupported, compile_plan
from core.query.plan.crash import digest, unplanned_field
from core.query.spec import ColumnRef, Dimension, Gap, Measure, Period, QuerySpec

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


def _asked(spec: QuerySpec, snapshot=SHOP):
    """The spec answered on DuckDB, and the SQL each run was given."""
    db = loaded(snapshot, ROWS)
    ran: list[str] = []

    def run_sql(base_table: str, sql: str, *checked: str, **_) -> QueryResult:
        snapshot.table(base_table)
        ran.append(sql)
        rows = [[None if v is None else str(_plain(v)) for v in r] for r in _ran(db, sql)]
        return QueryResult(columns=[], rows=rows, scanned_bytes=1234)

    found, fell = answer_path._by_spec(
        "질문",
        snapshot,
        engine=ReplayEngine(spec),
        client=None,
        model_id="m",
        run_sql=run_sql,
        today=T,
        history=None,
        answered=None,
        check=False,
        on_step=lambda _: None,
    )
    return found, fell, ran


def test_the_plan_s_sql_is_the_one_run():
    found, fell, ran = _asked(BY_STATUS)
    assert found.status == "answered" and fell is None
    assert ran == [compile_plan(SHOP, BY_STATUS, today_is=T, question="질문").sql]


def test_a_refusal_of_the_plan_is_the_answer_s_reason_coded_and_passed_on():
    def gap(agg: str) -> Measure:
        return Measure(
            table="dw.orders", aggregation=agg, label=agg, gap=Gap(by="ordered_on", per="user_id")
        )

    # Two figures of gaps: not planned (the plan's own refusal, coded with its place).
    two = BY_STATUS.model_copy(update={"measures": [gap("avg"), gap("max")], "dimensions": []})
    found, fell, ran = _asked(two)
    assert ran == [] and found.refusal is not None and found.refusal.code == "plan.unplanned"
    assert fell is not None and goes_on(fell)
    assert (fell.kind, fell.code, fell.shape) == ("compile", "plan.unplanned", "measures[0].gap")


def test_a_plan_crash_is_coded_kept_logged_and_passed_on(caplog, monkeypatch):
    """2026-10-05, b6: a PlanBug could not be reproduced, its spec stored nowhere. The
    answer keeps the record (the spec compiled, the exception, the plan's frames), logged
    at ERROR by its hash alone; the path ends there (no retry reads a crash again) and a
    later path tries."""
    from core.query.plan import check

    monkeypatch.setattr(check, "unconsumed", lambda plan, spec: ["parts"])
    with caplog.at_level(logging.ERROR, logger="core.query.answer"):
        found, fell, ran = _asked(BY_STATUS)
    assert ran == [] and found.status != "answered"
    assert found.refusal is not None and found.refusal.code == "plan.crash"
    assert (
        fell is not None and goes_on(fell) and (fell.kind, fell.code) == ("compile", "plan.crash")
    )
    crash = found.plan_crash
    assert crash is not None and digest(crash.spec.model_dump_json()) == crash.spec_hash
    assert crash.error.startswith("PlanBug")
    assert any(f.startswith("check.py:") for f in crash.frames)
    [logged] = [r for r in caplog.records if r.getMessage().startswith("plan.crash ")]
    assert logged.levelno == logging.ERROR
    line = json.loads(logged.getMessage().removeprefix("plan.crash "))
    assert line["spec_hash"] == crash.spec_hash
    # The log names no table, column or value of the spec; the record does.
    assert "dw.orders" not in logged.getMessage() and "dw.orders" in crash.model_dump_json()


def test_a_result_the_answer_cannot_lay_out_is_coded_and_passed_on(caplog, monkeypatch):
    monkeypatch.setattr(answer_path, "_plan_fits", lambda spec, planned: False)
    with caplog.at_level(logging.ERROR, logger="core.query.answer"):
        found, fell, ran = _asked(BY_STATUS)
    assert ran == [] and found.refusal is not None
    assert fell is not None and (fell.code, goes_on(fell)) == ("plan.render_mismatch", True)
    assert [r.levelno for r in caplog.records if "plan.render_mismatch" in r.getMessage()] == [
        logging.ERROR
    ]


def test_a_crash_through_answer_goes_to_the_later_paths(monkeypatch):
    """answer(): the QuerySpec's crash is no answer, and a later path is asked."""
    from core.query.plan import check

    monkeypatch.setattr(check, "unconsumed", lambda plan, spec: ["parts"])
    tried: list[str] = []

    def ontop(question, snapshot, periods) -> PathAnswer:
        tried.append("ontop")
        return PathAnswer(status="not_answerable", message="no")

    rows = QueryResult(columns=[], rows=[], scanned_bytes=0)
    said = answer(
        "질문",
        SHOP,
        client=None,
        model_id="m",
        run_sql=lambda *_a, **_k: rows,
        today=T,
        engine=ReplayEngine(BY_STATUS),
        later=[LaterPath(engine="ontop", run=ontop)],
    )
    assert tried == ["ontop"]
    assert said.plan_crash is not None
    assert [(f.engine, f.code) for f in said.fallthrough][:1] == [("queryspec", "plan.crash")]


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
    try:
        compile_plan(snapshot, spec, today_is=T)
    except Unsupported as refused:
        assert refused.params["field"] == "time.text_form"
        assert unplanned_field(refused.params["field"]) == "time.text_form"
    else:
        raise AssertionError("planned")
    # A name of the data in a field is its digest.
    assert unplanned_field("a name (with a value)") == "digest:" + digest("a name (with a value)")
    assert unplanned_field("measures[1].rows_in[0]") == "measures[1].rows_in[0]"


def test_a_value_s_digest_is_of_its_json_as_written_unescaped():
    """Text is digested as it is; anything else as its JSON, a value JSON cannot say as its
    text, a letter outside ASCII as itself."""

    def sha(text: str) -> str:
        return hashlib.sha256(text.encode()).hexdigest()[:16]

    assert digest("금액") == sha("금액")
    assert digest({"상태": [1, date(2026, 7, 1)]}) == sha('{"상태": [1, "2026-07-01"]}')


def test_a_spec_is_answered_on_knowledge_with_connection_descriptions():
    """2026-10-18: with connection descriptions attached, the grounding check after a
    compile asked the compiled spec for a `reads` it never had: every QuerySpec answer of
    such a project crashed into the later paths. The tables it reads are its SQL's."""
    described = SHOP.model_copy(deep=True)
    described._source_context = {"terms": []}
    found, fell, ran = _asked(BY_STATUS, described)
    assert found.status == "answered" and fell is None and found.plan_crash is None
    assert "dw.orders" in answer_path._logical_reads(described, ran[0])
    assert answer_path._logical_reads(described, "DELETE FROM dw.orders") == set()
