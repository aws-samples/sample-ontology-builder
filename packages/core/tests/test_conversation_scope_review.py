"""Selection regressions: pronouns, joined filters and typed nested references."""

from datetime import UTC, date, datetime

import pytest
from test_query import FakeModel
from test_query_semantics import compiled

from core.analysis.athena import QueryResult
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)
from core.query.alike_tables import _read, _retarget, family_choice, family_gate
from core.query.answer import answer
from core.query.execution_policy import ExecutionPolicy, using_policy
from core.query.spec import (
    Between,
    ColumnRef,
    Condition,
    DatePoint,
    Dimension,
    During,
    Funnel,
    Gap,
    Measure,
    QuerySpec,
    RowsIn,
    StatedScope,
    Step,
    Window,
)

EU, US = "dw.devices_eu", "dw.devices_us"
PEU, PUS = "dw.profiles_eu", "dw.profiles_us"


def knowledge():
    tables = [
        TableKnowledge(
            id=f"dw.{kind}_{region}",
            source_id="s",
            database="dw",
            name=f"{kind}_{region}",
            role="snapshot",
            label=kind.title(),
            columns=[ColumnKnowledge(name=f"{prefix}{i}", type="string") for i in range(20)],
        )
        for kind, prefix in (("devices", "d"), ("profiles", "p"))
        for region in ("eu", "us")
    ]
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=tables,
        metrics=[
            MetricKnowledge(
                id=f"device-count-{region}",
                name="count",
                label="Device count",
                table=table,
                aggregation="count",
                target_column=None,
                time_column=None,
            )
            for region, table in (("eu", EU), ("us", US))
        ],
        joins=[
            JoinKnowledge(
                id=f"devices-profiles-{region}",
                child_table=device,
                parent_table=profile,
                pairs=[("d0", "p0")],
                cardinality="N:1",
                inner_safe=True,
            )
            for region, device, profile in (("eu", EU, PEU), ("us", US, PUS))
        ],
        code_domains=[],
        concepts=[],
        terms=[],
    )


def count(region="eu"):
    return QuerySpec(
        answerable=True, measures=[Measure(metric=f"device-count-{region}", label="Device count")]
    )


@pytest.mark.parametrize(
    "question",
    [
        "Show us the device count",
        "Tell us the device count",
        "SHOW US THE DEVICE COUNT",
        "Tell us region device totals",
    ],
)
@pytest.mark.parametrize("with_term", [False, True])
@pytest.mark.parametrize("short_name", [False, True])
def test_pronoun_cannot_replace_a_confirmed_region_in_spec_or_sql_gate(
    question, with_term, short_name
):
    known = knowledge()
    if short_name:
        for table in known.tables[:2]:
            table.name = table.name.rsplit("_", 1)[1]
    if with_term:
        known.terms = [
            TermKnowledge(
                term="US",
                meaning="US region",
                refers=[TermRef(table=US)],
                source="user",
                added_by="alice",
                added_at=datetime.now(UTC),
            )
        ]
    moved, asked = family_choice(known, count(), question, [EU])
    assert asked is None and moved.measures[0].metric == "device-count-eu"
    assert family_gate(known, question, {EU}, chosen=[EU])[0] is None
    assert family_gate(known, question, {US}, chosen=[EU])[0] is not None
    assert family_gate(known, question, {EU, US}, chosen=[EU])[0] is not None


@pytest.mark.parametrize(
    "question",
    [
        "US device count",
        "device count in us region",
        "us 지역의 단말 수",
        "devices_us count",
        "Show us the device count in US region",
    ],
)
def test_explicit_region_still_overrides_previous_selection(question):
    # The intent reads a region named in lower case ("in us region") as a part named
    # (stated_scopes); capitals or a sentence in Hangul say it by themselves.
    named = StatedScope(reading="named", of="us", kind="part", quote="us")
    spec = count().model_copy(update={"scopes": [named]})
    moved, asked = family_choice(knowledge(), spec, question, [EU])
    assert asked is None and moved.measures[0].metric == "device-count-us"


def test_a_pronoun_without_a_prior_choice_does_not_establish_a_region():
    assert family_choice(knowledge(), count("us"), "Show us the device count")[1] is not None


def test_joined_filter_keeps_the_existing_answer_and_exact_sql():
    known = knowledge()
    spec = count().model_copy(
        update={"filters": [Condition(table=PEU, column="p1", op="=", value="ACTIVE")]}
    )
    answers = []
    for cache in ("baseline", "detail", "stable"):
        with using_policy(ExecutionPolicy(cache=cache)):
            answers.append(
                answer(
                    "ACTIVE 프로파일의 단말 수",
                    known,
                    client=FakeModel(spec.model_dump(mode="json")),
                    model_id="fake",
                    today=date(2026, 10, 18),
                    chosen=[EU],
                    run_sql=lambda *_: QueryResult(["m0"], [["7"]], 0),
                )
            )
    assert all(a.status == "answered" and a.rows == [["7"]] for a in answers)
    assert len({a.sql for a in answers}) == 1
    assert '"profiles_eu"' in answers[1].sql and "'ACTIVE'" in answers[1].sql
    assert family_gate(known, "ACTIVE 프로파일의 단말 수", {EU, PEU}, chosen=[EU])[0] is None


@pytest.mark.parametrize("problem", ["no_join", "ambiguous_join", "opposite_region"])
def test_a_filter_without_an_unambiguous_join_still_requires_a_choice(problem):
    known = knowledge()
    if problem == "no_join":
        known.joins = []
    elif problem == "ambiguous_join":
        known.joins.append(known.joins[0].model_copy(update={"id": "also-us", "parent_table": PUS}))
    table = PUS if problem == "opposite_region" else PEU
    spec = count().model_copy(
        update={"filters": [Condition(table=table, column="p1", op="=", value="ACTIVE")]}
    )
    assert family_choice(known, spec, "ACTIVE 프로파일의 단말 수", [EU])[1] is not None


def test_rows_in_subject_follows_the_metric_and_the_existing_join_still_compiles():
    known = knowledge()
    known.tables = known.tables[:2]
    for table in known.tables:
        table.role = "dimension"
        table.key_columns = ["d0"]
        table.columns[0].role = "identifier"
    known.tables.append(
        TableKnowledge(
            id="dw.payments",
            source_id="s",
            database="dw",
            name="payments",
            role="event",
            columns=[ColumnKnowledge(name="d0", type="string", role="identifier")],
        )
    )
    known.joins = [
        JoinKnowledge(
            id="payments-device",
            child_table="dw.payments",
            parent_table=EU,
            pairs=[("d0", "d0")],
            cardinality="N:1",
            inner_safe=True,
        )
    ]
    original = count("us").model_copy(update={"rows_in": [RowsIn(table="dw.payments", subject=US)]})
    moved, asked = family_choice(known, original, "결제한 단말 수", [EU])
    assert asked is None
    assert moved.measures[0].metric == "device-count-eu"
    assert moved.rows_in[0].subject == EU
    assert "EXISTS" in compiled(known, moved).sql
    assert US not in _read(known, moved, scope_refs=True)
    assert original.rows_in[0].subject == US


def test_typed_nested_references_move_but_literals_and_column_fields_do_not():
    known = knowledge()
    ref = ColumnRef(table=US, column="d1")
    point = DatePoint(table=US, column="d1", per=US)
    row = RowsIn(table=US, subject=US, filters=[Condition(table=US, column="d1", op="=", value=US)])
    spec = count("us")
    spec.rows_in = [row]
    spec.measures[0].rows_in = [row]
    spec.measures[0].window = Window(column=ref, anchor=ref, per=US, end_days=1)
    spec.measures[0].between = Between(start=point, end=point)
    spec.during = During(column=ref, table=US, start="d1", end="d2", per=US)
    spec.measures[0].gap = Gap(by="d1", per=US)
    spec.dimensions = [Dimension(table=US, label=US, rows_in=row)]
    spec.funnel = Funnel(
        table=US,
        subject=US,
        time="d1",
        steps=[
            Step(label=US, table=US, subject=US),
            Step(label="next", subject=US),
        ],
    )
    spec.reason = US
    moved = _retarget(known, spec, US, EU)
    assert moved is not None
    measure = moved.measures[0]
    assert measure.rows_in[0].subject == EU
    assert measure.window.per == EU and measure.window.anchor.table == EU
    assert measure.between.start.per == EU and measure.between.end.table == EU
    assert moved.during.per == EU and moved.during.table == EU
    assert moved.dimensions[0].rows_in.subject == EU
    assert moved.rows_in[0].filters[0].value == US
    assert moved.reason == US and moved.dimensions[0].label == US
    assert measure.gap.per == US
    assert moved.funnel.table == EU and moved.funnel.subject == US
    assert moved.funnel.steps[0].table == EU and moved.funnel.steps[0].subject == US
    assert US not in _read(known, moved, scope_refs=True)
