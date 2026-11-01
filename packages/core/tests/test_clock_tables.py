"""Clock selection follows real compilation; it never narrows the execution catalog."""

from datetime import UTC, date, datetime

import pytest
from test_query_semantics import column, join, snapshot, table

from core.knowledge.model import MetricKnowledge, TermKnowledge, TermRef
from core.query.clock_tables import clock_tables
from core.query.firewall import DataScope, visible
from core.query.spec import (
    ColumnRef,
    Condition,
    Derived,
    Dimension,
    InnerQuery,
    Measure,
    Period,
    QuerySpec,
    RelativePeriod,
    RowsIn,
    Window,
)

TODAY = date(2026, 11, 1)
DEVICES = "inventory.devices"
ACCOUNTS = "inventory.accounts"


def devices():
    return table(
        DEVICES,
        [
            column("id", "string", "identifier"),
            column("account_id", "string", "identifier"),
            column("state", "string", "code"),
            column("at", "timestamp", "time"),
        ],
        key_columns=["id"],
        key_verified=True,
    )


def accounts():
    return table(
        ACCOUNTS,
        [
            column("account_id", "string", "identifier"),
            column("name", "string", "dimension"),
            column("is_test", "string", "code", excludes_rows_when="Y"),
        ],
        role="dimension",
        key_columns=["account_id"],
        key_verified=True,
    )


def count():
    return QuerySpec(
        answerable=True, measures=[Measure(table=DEVICES, aggregation="count", label="Devices")]
    )


def lookup():
    return QuerySpec(
        answerable=True,
        dimensions=[
            Dimension(table=DEVICES, column="id", label="Device"),
            Dimension(table=DEVICES, column="state", label="State"),
        ],
        filters=[Condition(table=DEVICES, column="id", op="like", value="device-%")],
    )


def policy_snapshot():
    return snapshot(
        [devices(), accounts()], [join(DEVICES, ACCOUNTS, ("account_id", "account_id"))]
    )


@pytest.mark.parametrize("spec", [lookup(), count()])
def test_plain_lookup_and_count_ignore_many_unrelated_tables(spec):
    unrelated = [
        table(f"other.catalog_{i}", [column(f"field_{i}", "string", "dimension")])
        for i in range(67)
    ]
    known = snapshot([devices(), *unrelated])
    before, original = known.model_dump(), spec.model_dump()
    assert clock_tables(known, spec, "Show inventory devices", TODAY) == {DEVICES}
    assert known.model_dump() == before and spec.model_dump() == original
    assert len(known.tables) == 68


def test_a_published_count_uses_its_authoritative_metric_table():
    metric = MetricKnowledge(
        id="device_count",
        name="Device count",
        label="Device count",
        table=DEVICES,
        aggregation="count",
        target_column=None,
        time_column=None,
    )
    known = snapshot([devices()], metrics=[metric])
    spec = QuerySpec(answerable=True, measures=[Measure(metric=metric.id, label=metric.label)])
    assert clock_tables(known, spec, "Device count", TODAY) == {DEVICES}


def test_implicit_row_policy_parent_is_refreshed_beside_the_counted_table():
    assert clock_tables(policy_snapshot(), count(), "Device count", TODAY) == {DEVICES, ACCOUNTS}


def test_joined_output_and_an_intermediate_join_are_real_dependencies():
    regions = table(
        "inventory.regions",
        [column("region_id", "string", "identifier"), column("label", "string", "dimension")],
        role="dimension",
        key_columns=["region_id"],
        key_verified=True,
    )
    parent = accounts().model_copy(
        update={"columns": [*accounts().columns, column("region_id", "string", "identifier")]}
    )
    known = snapshot(
        [devices(), parent, regions],
        [
            join(DEVICES, ACCOUNTS, ("account_id", "account_id")),
            join(ACCOUNTS, regions.id, ("region_id", "region_id")),
        ],
    )
    spec = count().model_copy(
        update={"dimensions": [Dimension(table=regions.id, column="label", label="Region")]}
    )
    assert clock_tables(known, spec, "Device count by region", TODAY) == {
        DEVICES,
        ACCOUNTS,
        regions.id,
    }


def test_hidden_policy_clocks_do_not_add_hidden_tables_to_the_visible_catalog():
    known = visible(policy_snapshot(), DataScope(tables=frozenset({DEVICES})))
    before = known.model_dump()
    assert clock_tables(known, count(), "Device count", TODAY) == {DEVICES, ACCOUNTS}
    assert [t.id for t in known.tables] == [DEVICES]
    assert known.model_dump() == before


def test_default_conditions_are_compiled_without_changing_the_plan_given():
    known = snapshot(
        [devices()],
        terms=[
            TermKnowledge(
                term="Our account",
                source="test",
                added_by="tester",
                added_at=datetime(2026, 11, 1, tzinfo=UTC),
                meaning="The chosen account",
                default_filter=True,
                refers=[
                    TermRef(
                        table=DEVICES,
                        column="account_id",
                        values=["example-account"],
                    )
                ],
            )
        ],
    )
    spec = count()
    assert clock_tables(known, spec, "Device count", TODAY) == {DEVICES}
    assert spec.filters == [] and spec.defaulted == []


def test_canonical_aliases_select_physical_table_ids():
    known = snapshot([devices()]).model_copy(update={"table_aliases": {"old.devices": DEVICES}})
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="old.devices", aggregation="count", label="Devices")],
    )
    assert clock_tables(known, spec, "Device count", TODAY) == {DEVICES}


@pytest.mark.parametrize(
    "kind",
    ["unknown-table", "unknown-column", "unknown-metric", "missing-parent", "cross-source-policy"],
)
def test_missing_or_unprovable_dependencies_keep_the_full_refresh(kind):
    known, spec = policy_snapshot(), count()
    if kind == "unknown-table":
        spec.measures[0].table = "missing.table"
    elif kind == "unknown-column":
        spec.dimensions = [Dimension(table=DEVICES, column="missing", label="Missing")]
    elif kind == "unknown-metric":
        spec.measures = [Measure(metric="missing_metric", label="Missing")]
    elif kind == "missing-parent":
        known = known.model_copy(update={"tables": [devices()]})
        spec.dimensions = [Dimension(table=ACCOUNTS, column="name", label="Account")]
    else:
        known = known.model_copy(
            update={
                "tables": [devices(), accounts().model_copy(update={"source_id": "another-source"})]
            }
        )
    assert clock_tables(known, spec, "Device count", TODAY) is None


@pytest.mark.parametrize(
    "kind",
    [
        "relative",
        "period",
        "time-sense",
        "over",
        "rows-in",
        "window",
        "derived",
        "time-grain",
        "date-filter",
        "choice",
        "split",
        "code-set",
    ],
)
def test_temporal_nested_and_choice_shapes_keep_the_full_refresh(kind):
    spec = count()
    if kind == "relative":
        spec.period_relative = RelativePeriod(relative="yesterday")
    elif kind == "period":
        spec.period = Period(start=TODAY, end=TODAY, quote=str(TODAY))
    elif kind == "time-sense":
        spec.time_sense = "day_state"
    elif kind == "over":
        spec.over = InnerQuery(measures=count().measures, dimensions=[])
    elif kind == "rows-in":
        spec.rows_in = [RowsIn(table=ACCOUNTS)]
    elif kind == "window":
        spec.windows = [
            Window(
                column=ColumnRef(table=DEVICES, column="at"),
                anchor=ColumnRef(table=DEVICES, column="at"),
                end_days=7,
            )
        ]
    elif kind == "derived":
        spec.measures[0].derive = Derived(op="running_total", of=0)
    elif kind == "time-grain":
        spec.dimensions = [Dimension(table=DEVICES, column="at", label="Day", time_grain="day")]
    elif kind == "date-filter":
        spec.filters = [Condition(table=DEVICES, column="at", op=">=", value="2026-10-01")]
    elif kind == "code-set":
        spec.filters = [Condition(table=DEVICES, column="state", op="in", code_set="some-set")]
    else:
        spec.answerable = False
        if kind == "split":
            spec.parts = ["First query", "Second query"]
    assert clock_tables(policy_snapshot(), spec, "Device count", TODAY) is None


def test_all_confirmed_family_members_are_included_even_for_a_named_member():
    from test_family_partitions import JP, KR, amount, knowing

    known = knowing()
    spec = QuerySpec(answerable=True, measures=[amount()])
    selected = clock_tables(known, spec, "orders_kr amount", TODAY)
    assert selected is not None and {KR, JP} <= selected


def test_an_automatic_combined_family_is_refreshed_as_one_population():
    from test_family_partitions import JP, KR, amount, knowing

    selected = clock_tables(
        knowing(), QuerySpec(answerable=True, measures=[amount()]), "Order amount", TODAY
    )
    assert selected is not None and {KR, JP} <= selected


def test_an_unresolved_family_does_not_guess_which_member_to_refresh():
    from test_family_partitions import amount, knowing

    assert (
        clock_tables(
            knowing(partitioned=()),
            QuerySpec(answerable=True, measures=[amount()]),
            "Order amount",
            TODAY,
        )
        is None
    )


def test_two_metrics_and_two_dimensions_include_a_child_prefix_filter_and_default():
    from core.knowledge.model import TermKnowledge, TermRef

    root = devices().model_copy(
        update={
            "columns": [
                *devices().columns,
                column("registration_id", "string", "identifier"),
                column("registered", "bigint", "measure"),
                column("approved", "bigint", "measure"),
            ]
        }
    )
    child = table(
        "inventory.registrations",
        [
            column("registration_id", "string", "identifier"),
            column("device_id", "string", "identifier"),
            column("serial_hash", "string", "dimension"),
        ],
        key_columns=["registration_id"],
        key_verified=True,
    )
    metrics = [
        MetricKnowledge(
            id=field,
            name=field,
            label=field,
            table=DEVICES,
            aggregation="sum",
            target_column=field,
            time_column=None,
        )
        for field in ["registered", "approved"]
    ]
    known = snapshot(
        [root, child, accounts()],
        [
            join(DEVICES, child.id, ("registration_id", "registration_id")),
            join(DEVICES, ACCOUNTS, ("account_id", "account_id")),
        ],
        metrics,
        terms=[
            TermKnowledge(
                term="Our account",
                source="test",
                added_by="tester",
                added_at=datetime(2026, 11, 1, tzinfo=UTC),
                meaning="The selected account",
                default_filter=True,
                refers=[TermRef(table=DEVICES, column="account_id", values=["example-account"])],
            )
        ],
    )
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric=m.id, label=m.label) for m in metrics],
        dimensions=[
            Dimension(table=DEVICES, column="id", label="Device"),
            Dimension(table=DEVICES, column="state", label="State"),
        ],
        filters=[Condition(table=child.id, column="serial_hash", op="like", value="sample-%")],
    )
    assert clock_tables(known, spec, "Registered and approved devices", TODAY) == {
        DEVICES,
        child.id,
        ACCOUNTS,
    }


def test_an_unproven_reverse_filter_join_uses_the_full_refresh():
    child = table(
        "inventory.registrations",
        [
            column("registration_id", "string", "identifier"),
            column("device_id", "string", "identifier"),
        ],
        key_columns=["registration_id"],
        key_verified=True,
    )
    known = snapshot([devices(), child], [join(child.id, DEVICES, ("device_id", "id"))])
    spec = count().model_copy(
        update={
            "filters": [
                Condition(table=child.id, column="registration_id", op="like", value="sample-%")
            ]
        }
    )
    assert clock_tables(known, spec, "Device count", TODAY) is None


def test_a_saved_family_choice_cannot_read_an_unselected_clock():
    from test_family_partitions import JP, KR, amount, knowing

    default = TermKnowledge(
        term="Default region",
        meaning="The default region",
        refers=[TermRef(table=KR)],
        default_scope=True,
        source="test",
        added_by="tester",
        added_at=datetime(2026, 11, 1, tzinfo=UTC),
    )
    known = knowing(partitioned=(), terms=[default])
    spec = QuerySpec(answerable=True, measures=[amount()])
    assert clock_tables(known, spec, "Order amount", TODAY, chosen=(JP,)) is None
    assert spec.measures[0].table == KR


def test_an_outside_default_lookup_of_an_unconfirmed_copy_keeps_the_full_refresh():
    from packages.application.tests.test_outside_parts import named_known

    known = named_known()
    table_id = "dw.named_us"
    spec = QuerySpec(
        answerable=True,
        dimensions=[
            Dimension(table=table_id, column="doc_id", label="Document"),
            Dimension(table=table_id, column="end_date", label="End date"),
        ],
        measures=[
            Measure(table=table_id, aggregation="sum", column="remaining", label="Remaining")
        ],
        filters=[Condition(table=table_id, column="name", op="=", value="license-name-0002")],
    )
    assert (
        clock_tables(
            known, spec, "라이선스 US(named_us)의 license-name-0002 잔여 수량과 만료일", TODAY
        )
        is None
    )
