"""Time an evaluation's answers spent waiting (2026-10-23 review S): probes still running
once a value cannot decide, a default filter's value probed though every option holds
it, and the spans that say where a turn's time went. Synthetic tables only."""

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_value_probe import _three_services

from core.query.execution_trace import Trace, span, tracing, waited_ms
from core.query.spec import Clarification, Condition, Measure, Option, QuerySpec


def test_probes_still_running_once_two_options_hold_the_value_are_not_waited_for():
    from core.query.value_probe import options_holding

    known = _three_services()
    release = threading.Event()

    def probe(table, column, value):
        if table == "jai.devices":
            release.wait(5)  # a slow probe the answer no longer needs
            return False
        return True

    options = {"JC": ["jc.devices"], "JME": ["jme.devices"], "JAI": ["jai.devices"]}
    started = time.monotonic()
    try:
        assert options_holding(known, options, "jc.devices", "customer_id", "c-1", probe) is None
        assert time.monotonic() - started < 2
    finally:
        release.set()


def test_the_askers_default_filter_value_is_never_probed_to_pick_a_service():
    from core.knowledge.model import TermKnowledge, TermRef
    from core.query.answer import _held_by

    known = _three_services()
    ours = TermKnowledge(
        term="우리 회사", meaning="c-1", default_filter=True,
        refers=[TermRef(table=t.id, column="customer_id", values=["c-1"]) for t in known.tables],
        source="t", added_by="a", added_at=known.created_at,
    )  # fmt: skip
    known = known.model_copy(update={"terms": [ours]})
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="jc.devices", aggregation="count", label="단말 수")],
        filters=[Condition(table="jc.devices", column="customer_id", op="=", value="c-1")],
    )
    asking = Clarification(
        kind="choice", term="단말", question="어느 서비스?",
        options=[Option(label=t.id, refers=[TermRef(table=t.id)]) for t in known.tables],
    )  # fmt: skip
    probed: list[str] = []
    found = _held_by(known, spec, '"c-1" 단말 수', asking, lambda t, c, v: probed.append(t) or True)
    assert found is None and probed == []


def test_a_span_says_its_cpu_time_and_the_time_it_waited_for_a_lock():
    trace = Trace(identity={"run": "r"})
    with tracing(trace), span("answer"):
        waited_ms(12.5)
        waited_ms(0.5)
        sum(i * i for i in range(20000))
    [record] = trace.spans
    assert record["lock_wait_ms"] == 13.0
    assert record["cpu_ms"] >= 0
    waited_ms(5)  # outside a trace: nothing
