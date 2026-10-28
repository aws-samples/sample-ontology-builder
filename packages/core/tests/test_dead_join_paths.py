"""A chain the data does not link is not retried (resolve_tables.join_path's DATA_UNMET,
answer.py's DATA fall-through): the only chain between two tables through a join measured
to meet none of the rows counted (its scope's coverage 0 under the applied default filter,
or coverage 0 for every row) is refused as the data's, and no later path rewrites SQL over
it. A failure of how a path expressed the question still goes on. Synthetic tables only."""

from datetime import date

import pytest
from test_default_filter import DEVICES, OURS, TICKETS, T, _tables, ours
from test_query import FakeModel
from test_query_semantics import join, snapshot

from core.analysis.athena import QueryResult
from core.knowledge.scope_coverage import scope_key
from core.query.answer import DATA, answer, goes_on
from core.query.path import Fallthrough, PathAnswer
from core.query.path import Path as LaterPath
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.resolve_tables import DATA_UNMET, join_path, with_scope_orphans
from core.query.read import answer_read
from core.query.spec import Condition, Measure, QuerySpec

TICKETS_SCOPE = scope_key(ours().refers[1])


def known(coverage=None, scope=None):
    linked = join(TICKETS, DEVICES, ("device_id", "device_id")).model_copy(
        update={"coverage": coverage, "scope_coverage": scope or {}}
    )
    return snapshot(_tables(), [linked], terms=[ours()])


ORPHANED = {TICKETS_SCOPE: 0.0}
# Tickets of svc-x devices: counted on tickets, conditioned on the device they are of.
SVC_X_TICKETS = QuerySpec(
    answerable=True,
    measures=[Measure(table=TICKETS, aggregation="count", label="n")],
    filters=[Condition(table=DEVICES, column="service", op="=", value="svc-x")],
)
# The same counted under the default: its condition held on tickets, where the scope's
# coverage was measured (a defaulted term holds its condition, default_filter.placed_refs).
SCOPED_SVC_X_TICKETS = SVC_X_TICKETS.model_copy(
    update={
        "defaulted": [OURS],
        "filters": [
            *SVC_X_TICKETS.filters,
            Condition(table=TICKETS, column="customer_id", op="=", value="c-001"),
        ],
    }
)
JOINED = (
    'SELECT count(*) AS n FROM "dw"."tickets" t JOIN "dw"."devices" d '
    'ON t."device_id" = d."device_id" WHERE t."customer_id" = \'c-001\' '
    "AND d.\"service\" = 'svc-x'"
)


def unmet_refused():
    """(spec, knowledge) each refused as the data's (test_plan_check's every code)."""
    return [
        (SCOPED_SVC_X_TICKETS, known(scope=ORPHANED)),
        (SVC_X_TICKETS, known(coverage=0.0)),
    ]


def test_the_only_chain_the_applied_scope_never_meets_is_refused_as_the_data_s():
    scoped = with_scope_orphans(known(scope=ORPHANED), [OURS])
    with pytest.raises(PlanRefusal) as refused:
        join_path(scoped, TICKETS, DEVICES)
    assert refused.value.code == "data.join_unmet_scope"
    assert refused.value.params["joins"] == f"{TICKETS}->{DEVICES}"
    # Without the default applied, the chain is followed as measured.
    assert [j.id for j in join_path(known(scope=ORPHANED), TICKETS, DEVICES)] == [
        f"{TICKETS}->{DEVICES}"
    ]


def test_the_refusal_names_both_tables_by_their_labels_and_every_join_left_unmet():
    labelled = known(coverage=0.0)
    labelled = labelled.model_copy(
        update={
            "tables": [
                t.model_copy(update={"label": "티켓"}) if t.id == TICKETS else t
                for t in labelled.tables
            ]
        }
    )
    with pytest.raises(PlanRefusal) as refused:
        join_path(labelled, TICKETS, DEVICES)
    assert refused.value.params == {
        "start": TICKETS,
        "goal": DEVICES,
        "start_label": "티켓",
        "goal_label": DEVICES,  # no label: its id
        "joins": f"{TICKETS}->{DEVICES}",
    }
    # Two joins of the chain unmet: both named.
    services = join(DEVICES, "dw.services", ("service", "service")).model_copy(
        update={"coverage": 0.0}
    )
    chained = labelled.model_copy(update={"joins": [*labelled.joins, services]})
    with pytest.raises(PlanRefusal) as refused:
        join_path(chained, TICKETS, "dw.services")
    assert refused.value.params["joins"] == f"{TICKETS}->{DEVICES}, {DEVICES}->dw.services"


def test_a_join_no_row_finds_its_parent_by_is_no_path_whatever_the_scope():
    with pytest.raises(PlanRefusal) as refused:
        join_path(known(coverage=0.0), TICKETS, DEVICES)
    assert refused.value.code == "data.join_unmet"
    # Measured at all but 0, or not measured: followed.
    for coverage in (0.01, None):
        assert len(join_path(known(coverage=coverage), TICKETS, DEVICES)) == 1


def test_a_spec_counted_under_its_default_along_an_orphan_join_is_refused_by_the_plan():
    spec = SCOPED_SVC_X_TICKETS
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known(scope=ORPHANED), spec, today_is=T)
    assert refused.value.code in DATA_UNMET


def test_a_data_fall_through_goes_to_no_later_path_and_an_expression_one_does():
    data = Fallthrough(engine="queryspec", kind=DATA, reason="", code="data.join_unmet")
    assert not goes_on(data)
    for kind in ("compile", "shape", "empty", "doubted", "intent", "run"):
        assert goes_on(Fallthrough(engine="queryspec", kind=kind, reason=""))


class Later:
    """A later path that records being asked and answers `given`."""

    def __init__(self, given: PathAnswer):
        self.given, self.asked = given, 0

    def __call__(self, question, seen, periods):
        self.asked += 1
        return self.given


def _asked(known_, later, written=SVC_X_TICKETS):
    model = FakeModel(written.model_dump(mode="json", exclude={"defaulted", "combined"}))
    ran: list[str] = []

    def run_sql(table_id, sql, *checked):
        ran.append(sql)
        return QueryResult(["n"], [["0"]], 0)

    given = answer(
        "svc-x 티켓 수", known_, client=model, model_id="m", run_sql=run_sql,
        today=date(2026, 9, 27), later=later,
    )  # fmt: skip
    return given, model, ran


def test_the_queryspec_path_ends_on_an_unmet_chain_without_retry_or_later_path():
    ontop = Later(PathAnswer(status="answered", sql=JOINED, columns=["n"], rows=[]))
    direct = Later(PathAnswer(status="answered", sql=JOINED, columns=["n"], rows=[]))
    given, model, ran = _asked(
        known(scope=ORPHANED), [LaterPath("ontop", ontop), LaterPath("direct", direct)]
    )
    assert given.status == "not_answerable", given.message
    assert given.refusal is not None and given.refusal.code == "data.join_unmet_scope"
    assert "이어지지 않습니다" in given.message
    assert [(f.engine, f.kind, f.code) for f in given.fallthrough] == [
        ("queryspec", DATA, "data.join_unmet_scope")
    ]
    # One reading of the question, no SQL run, no later path asked.
    assert len(model.calls) == 1 and ran == []
    assert (ontop.asked, direct.asked) == (0, 0)


def test_a_chain_another_reaches_is_still_answered_by_the_queryspec():
    given, _, ran = _asked(known(scope={TICKETS_SCOPE: 0.5}), [])
    assert given.status == "answered", given.message
    # Its figure of 0 under the default, counted once without it (outside_default):
    # 0 there too, the answer as it is.
    assert len(ran) == 2 and "c-001" in ran[0] and "c-001" not in ran[1]


def test_an_empty_later_answer_along_an_unmet_join_stops_the_paths_after_it():
    # The QuerySpec cannot say it (an expression failure): Ontop tries, reads the join its
    # scope never meets, comes back empty; the direct path's rewrite (begun beside it,
    # answer.py _Begun) is not read.
    knows = known(scope=ORPHANED)
    unsaid = QuerySpec(answerable=False, unsupported="재집계", reason="표현 못 함")
    read = answer_read(knows, JOINED, None)
    assert read is not None and [j.join for j in read.joins] == [f"{TICKETS}->{DEVICES}"]
    ontop = Later(PathAnswer(status="answered", sql=JOINED, columns=["n"], rows=[], read=read))
    direct = Later(PathAnswer(status="answered", sql=JOINED, columns=["n"], rows=[["3"]]))
    given, _, _ = _asked(knows, [LaterPath("ontop", ontop), LaterPath("direct", direct)], unsaid)
    assert given.status == "not_answerable"
    assert given.refusal is not None and given.refusal.code == "data.join_unmet_scope"
    assert [(f.engine, f.kind) for f in given.fallthrough] == [
        ("queryspec", "shape"),
        ("ontop", DATA),
    ]
    assert given.rows != [["3"]]
    assert ontop.asked == 1


def test_an_empty_later_answer_along_a_sound_join_still_goes_on():
    knows = known(scope={TICKETS_SCOPE: 0.5})
    unsaid = QuerySpec(answerable=False, unsupported="재집계", reason="표현 못 함")
    read = answer_read(knows, JOINED, None)
    ontop = Later(PathAnswer(status="answered", sql=JOINED, columns=["n"], rows=[], read=read))
    direct = Later(PathAnswer(status="answered", sql=JOINED, columns=["n"], rows=[["3"]]))
    given, _, _ = _asked(knows, [LaterPath("ontop", ontop), LaterPath("direct", direct)], unsaid)
    assert (given.status, given.engine) == ("answered", "direct")
    assert (ontop.asked, direct.asked) == (1, 1)


def test_a_figure_broken_down_by_another_table_along_an_unmet_chain_is_read_once_more():
    """2026-10-28: a namesake figure of one table broken down by another table's column,
    the data linking none of them in the asker's scope, was refused as the data's; the
    writer's pick of the figure's table, read once more, told so. Its own table's
    breakdown answers; a second miss is refused as before."""
    from core.query.spec import Dimension

    service = Dimension(table=DEVICES, column="service", label="서비스")
    by_service = SVC_X_TICKETS.model_copy(update={"filters": [], "dimensions": [service]})
    on_devices = QuerySpec(
        answerable=True,
        measures=[Measure(table=DEVICES, aggregation="count", label="n")],
        dimensions=[service],
    )

    class Readings(FakeModel):
        def __init__(self, *specs):
            super().__init__({})
            self.specs = [
                s.model_dump(mode="json", exclude={"defaulted", "combined"}) for s in specs
            ]

        def converse(self, **request):
            self.spec = self.specs[min(len(self.calls), len(self.specs) - 1)]
            return super().converse(**request)

    def asked(model):
        return answer(
            "서비스별 수", known(scope=ORPHANED), client=model, model_id="m",
            run_sql=lambda *_: QueryResult(["service", "n"], [["svc-x", "2"]], 0),
            today=date(2026, 9, 27), later=[],
        )  # fmt: skip

    model = Readings(by_service, on_devices)
    given = asked(model)
    assert len(model.calls) == 2 and given.status == "answered", given.message
    assert "answer.retried_unlinked" in [n.code for n in given.notes]
    told = str(model.calls[1]["messages"])
    assert "나누는 기준" in told
    again = Readings(by_service)
    refused = asked(again)
    assert len(again.calls) == 2 and refused.refusal.code == "data.join_unmet_scope"
