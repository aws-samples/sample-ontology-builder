"""One metric contract for a family's members (analysis/family_metrics.py). Synthetic
tables only: three regions' copies of one template, and a table of its own."""

from datetime import UTC, datetime

from core.analysis.family_metrics import align_family_metrics
from core.analysis.interpret import (
    ColumnMeaning,
    Concept,
    Filter,
    InterpretationResult,
    Metric,
    TableInterpretation,
)
from core.sources.catalog import Catalog, Column, Table

TEMPLATE = [
    Column(name="order_id", type="string"),
    Column(name="created_at", type="timestamp"),
    Column(name="updated_at", type="timestamp"),
    Column(name="amount", type="double"),
    *(Column(name=f"attr_{i}", type="string") for i in range(16)),
]


def table(name, extra=()):
    return Table(database="d", name=name, columns=[*TEMPLATE, *extra])


def metric(name, time_column="created_at", aggregation="count_distinct", target="order_id", **more):
    return Metric(
        name=name,
        label=name,
        description="",
        aggregation=aggregation,
        target_column=target,
        time_column=time_column,
        **more,
    )


def interpreted(name, *metrics, role="event"):
    return InterpretationResult(
        database="d",
        table=name,
        status="interpreted",
        interpretation=TableInterpretation(
            description="",
            role=role,
            grain="주문 하나",
            grain_columns=["order_id"],
            concepts=[Concept(name="order", label="주문", identifier_columns=["order_id"])],
            columns=[
                ColumnMeaning(column="order_id", label="주문", description="", role="identifier")
            ],
            metrics=list(metrics),
        ),
    )


def catalog(*tables):
    return Catalog(captured_at=datetime.now(UTC), databases=["d"], tables=list(tables))


def metrics_of(results, table_id):
    meaning = results[table_id].interpretation
    return {m.name: m for m in meaning.metrics}


def test_a_familys_members_get_one_metric_set_and_one_time_column_each():
    tables = catalog(
        table("orders_a", [Column(name="bonus", type="double")]),
        table("orders_b"),
        table("orders_c"),
    )
    results = align_family_metrics(
        tables,
        {
            "d.orders_a": interpreted(
                "orders_a",
                metric("orders"),
                metric("revenue", aggregation="sum", target="amount"),
                metric("bonus_total", aggregation="sum", target="bonus"),
            ),
            # One member read the count on another time column.
            "d.orders_b": interpreted("orders_b", metric("orders", time_column="updated_at")),
            "d.orders_c": interpreted("orders_c", metric("orders")),
        },
        {},
    )
    for member in ("d.orders_a", "d.orders_b", "d.orders_c"):
        held = metrics_of(results, member)
        # The time column most members chose; the revenue every member's columns hold.
        assert held["orders"].time_column == "created_at", member
        assert held["revenue"].target_column == "amount", member
    # A metric of a column only one member has stays that member's.
    assert "bonus_total" in metrics_of(results, "d.orders_a")
    assert "bonus_total" not in metrics_of(results, "d.orders_b")
    # The member's own metrics first, as listed; those carried after.
    assert list(metrics_of(results, "d.orders_b")) == ["orders", "revenue"]


def test_a_tie_takes_the_first_members_time_column():
    tables = catalog(table("orders_a"), table("orders_b"))
    results = align_family_metrics(
        tables,
        {
            "d.orders_a": interpreted("orders_a", metric("orders", time_column="updated_at")),
            "d.orders_b": interpreted("orders_b", metric("orders")),
        },
        {},
    )
    assert metrics_of(results, "d.orders_b")["orders"].time_column == "updated_at"


def test_one_definition_under_another_name_is_not_carried_twice():
    tables = catalog(table("orders_a"), table("orders_b"))
    results = align_family_metrics(
        tables,
        {
            "d.orders_a": interpreted("orders_a", metric("orders")),
            "d.orders_b": interpreted("orders_b", metric("order_count")),
        },
        {},
    )
    assert list(metrics_of(results, "d.orders_a")) == ["orders"]
    assert list(metrics_of(results, "d.orders_b")) == ["order_count"]


def test_a_ratio_is_carried_only_with_its_denominator():
    tables = catalog(table("orders_a", [Column(name="bonus", type="double")]), table("orders_b"))
    results = align_family_metrics(
        tables,
        {
            "d.orders_a": interpreted(
                "orders_a",
                metric("bonus_total", aggregation="sum", target="bonus"),
                metric("revenue", aggregation="sum", target="amount"),
                metric(
                    "bonus_per_revenue", aggregation="sum", target="amount", divide_by="bonus_total"
                ),
            ),
            "d.orders_b": interpreted("orders_b", metric("orders")),
        },
        {},
    )
    assert set(metrics_of(results, "d.orders_b")) == {"orders", "revenue"}


def test_tables_of_no_family_or_another_role_are_as_they_were():
    alone = Table(database="d", name="other", columns=TEMPLATE[:6])
    tables = catalog(table("orders_a"), table("orders_b"), alone)
    given = {
        "d.orders_a": interpreted("orders_a", metric("orders")),
        # The same structure read as another role: not one family.
        "d.orders_b": interpreted(
            "orders_b", metric("revenue", aggregation="sum", target="amount"), role="snapshot"
        ),
        "d.other": interpreted("other", metric("orders", time_column="updated_at")),
        "d.failed": InterpretationResult(database="d", table="failed", status="failed"),
    }
    assert align_family_metrics(tables, given, {}) == given


def profile(name, **values):
    from core.analysis.profile import ColumnProfile, TableProfile, ValueCount

    return TableProfile(
        database="d",
        table=name,
        status="profiled",
        columns=[
            ColumnProfile(
                name=column,
                type="string",
                non_null=len(held),
                distinct=len(held),
                values_complete=True,
                values=[ValueCount(value=v, count=1) for v in held],
            )
            for column, held in values.items()
        ],
    )


def test_a_metric_of_conditions_is_carried_only_where_the_member_holds_its_values():
    tables = catalog(table("orders_a"), table("orders_b"), table("orders_c"))
    paid = metric("paid_orders", filters=[Filter(column="attr_0", op="=", value="paid")])
    ranged = metric("big_orders", filters=[Filter(column="amount", op=">", value="100")])
    results = align_family_metrics(
        tables,
        {
            "d.orders_a": interpreted("orders_a", metric("orders"), paid, ranged),
            "d.orders_b": interpreted("orders_b", metric("orders")),
            "d.orders_c": interpreted("orders_c", metric("orders")),
        },
        {
            "d.orders_a": profile("orders_a", attr_0=["paid"]),
            "d.orders_b": profile("orders_b", attr_0=["paid", "refunded"]),
            "d.orders_c": profile("orders_c", attr_0=["refunded"]),
        },
    )
    assert "paid_orders" in metrics_of(results, "d.orders_b")
    # Not a value of its own: another member's slice.
    assert "paid_orders" not in metrics_of(results, "d.orders_c")
    # A range no member's values confirm is not carried.
    assert "big_orders" not in metrics_of(results, "d.orders_b")
    # The source's described codes count as its own values.
    described = Table(
        database="d",
        name="orders_c",
        columns=[
            TEMPLATE[0],
            *TEMPLATE[1:4],
            Column(name="attr_0", type="string", description="paid: 결제 완료, refunded: 환불"),
            *TEMPLATE[5:],
        ],
    )
    again = align_family_metrics(
        catalog(table("orders_a"), described),
        {
            "d.orders_a": interpreted("orders_a", metric("orders"), paid),
            "d.orders_c": interpreted("orders_c", metric("orders")),
        },
        {"d.orders_c": profile("orders_c", attr_0=["refunded"])},
    )
    assert "paid_orders" in metrics_of(again, "d.orders_c")


def array_child(i):
    """A flattened document's array child: its structural keys, one `value` column and
    the partition keys, each holding its own code."""
    return Table(
        database="d",
        name=f"devices_part{i}",
        columns=[
            Column(name="_record_id", type="string"),
            Column(name="_parent_id", type="string"),
            Column(name="_index", type="bigint"),
            Column(name="value", type="string"),
        ],
        partition_keys=[
            Column(name="region", type="string"),
            Column(name="dt", type="string"),
            Column(name="hour", type="string"),
        ],
    )


def test_array_children_of_one_shape_are_no_family_and_get_no_metric_of_another():
    children = [array_child(i) for i in range(20)]
    given = {
        f"d.{t.name}": interpreted(
            t.name,
            metric(
                f"code_{i}_parents",
                target="_parent_id",
                time_column=None,
                filters=[Filter(column="value", op="=", value=f"code_{i}")],
            ),
            metric("parents", target="_parent_id", time_column=None)
            if i % 2
            else metric("rows", aggregation="count", target=None, time_column=None),
            role="dimension",
        )
        for i, t in enumerate(children)
    }
    profiles = {f"d.{t.name}": profile(t.name, value=[f"code_{i}"]) for i, t in enumerate(children)}
    assert align_family_metrics(catalog(*children), given, profiles) == given


def test_partition_keys_and_structural_columns_make_no_family_but_a_template_does():
    from core.knowledge.labels import table_families
    from core.knowledge.model import ColumnKnowledge, TableKnowledge

    def known(name, columns, partitions=("region", "dt", "hour")):
        return TableKnowledge(
            id=f"d.{name}",
            source_id="s",
            database="d",
            name=name,
            columns=[
                *(ColumnKnowledge(name=c, type="string") for c in columns),
                *(ColumnKnowledge(name=p, type="string", partition_key=True) for p in partitions),
            ],
        )

    shape = ["_record_id", "_parent_id", "_index", "value"]
    assert table_families([known("a_tags", shape), known("b_tags", shape)]) == []
    # However many partition keys beside it, one value is no template.
    keyed = ("region", "year", "month", "day", "hour")
    assert table_families([known("a_tags", shape, keyed), known("b_tags", shape, keyed)]) == []
    # A region's copy of a four-column template and its date is (2026-10-22 review F10).
    four = ["user_id", "status", "amt", "order_id"]
    small = [known(f"orders_{r}", four, ("base_dt",)) for r in ("jp", "kr", "us")]
    assert [[t.id for t in f] for f in table_families(small)] == [
        ["d.orders_jp", "d.orders_kr", "d.orders_us"]
    ]
    wide = [f"field_{i}" for i in range(12)]
    family = table_families([known("x_eu", wide), known("x_us", wide), known("y", shape)])
    assert [[t.id for t in f] for f in family] == [["d.x_eu", "d.x_us"]]


def test_a_carried_ratio_divides_by_the_template_s_denominator():
    """2026-10-22 review F6: a member's own metric of the denominator's name, defined
    otherwise (every row, not the finished ones), is not what a carried rate divides by."""
    done = Filter(column="attr_0", op="=", value="S")
    finished = Filter(column="attr_0", op="in", value=["S", "F"])

    def count(name, *filters, **more):
        return metric(name, aggregation="count", target=None, filters=list(filters), **more)

    results = align_family_metrics(
        catalog(table("orders_a"), table("orders_b"), table("orders_c")),
        {
            "d.orders_a": interpreted(
                "orders_a",
                count("succeeded", done),
                count("finished", finished),
                count("success_rate", done, divide_by="finished"),
            ),
            "d.orders_b": interpreted("orders_b", count("finished")),
            # One of the template's denominator under another name: divided by it.
            "d.orders_c": interpreted("orders_c", count("done_or_failed", finished)),
        },
        {f"d.orders_{m}": profile(f"orders_{m}", attr_0=["S", "F", "W"]) for m in "abc"},
    )
    alone = align_family_metrics(
        catalog(table("orders_a"), table("orders_b")),
        {
            "d.orders_a": interpreted(
                "orders_a",
                count("finished", finished),
                count("success_rate", done, divide_by="finished"),
            ),
            "d.orders_b": interpreted("orders_b", count("finished")),
        },
        {f"d.orders_{m}": profile(f"orders_{m}", attr_0=["S", "F", "W"]) for m in "ab"},
    )
    # With none of its definition there, the template's is carried under a name of its own.
    lone = metrics_of(alone, "d.orders_b")
    assert lone["success_rate"].divide_by == "finished_family"
    assert (lone["finished_family"].filters, lone["finished"].filters) == ([finished], [])
    b = metrics_of(results, "d.orders_b")
    assert b["finished"].filters == []
    assert b[b["success_rate"].divide_by].filters == [finished]
    c = metrics_of(results, "d.orders_c")
    assert c["success_rate"].divide_by == "done_or_failed"
    assert "finished" not in c


def test_one_condition_spelled_two_ways_is_not_carried_twice():
    """2026-10-22 review F26: `= 'S'` on one member and `in ['S']` on another are one
    definition."""
    results = align_family_metrics(
        catalog(table("orders_a"), table("orders_b")),
        {
            "d.orders_a": interpreted(
                "orders_a", metric("done", filters=[Filter(column="attr_0", op="=", value="S")])
            ),
            "d.orders_b": interpreted(
                "orders_b",
                metric("done_2", filters=[Filter(column="attr_0", op="in", value=["S"])]),
            ),
        },
        {f"d.orders_{m}": profile(f"orders_{m}", attr_0=["S", "F"]) for m in "ab"},
    )
    assert set(metrics_of(results, "d.orders_b")) == {"done_2"}


def test_a_carried_ratio_keeps_its_own_member_s_denominator_not_the_first_of_that_name():
    """2026-10-22 review (5): the ratio's template is the second member, whose `finished`
    is the finished rows; the first member's `finished` is every row. Carried to the first,
    the rate must still divide by the finished rows (50%, not 33.3%)."""
    done = Filter(column="attr_0", op="=", value="S")
    finished = Filter(column="attr_0", op="in", value=["S", "F"])

    def count(name, *filters, **more):
        return metric(name, aggregation="count", target=None, filters=list(filters), **more)

    results = align_family_metrics(
        catalog(table("orders_a"), table("orders_b")),
        {
            "d.orders_a": interpreted("orders_a", count("finished")),
            "d.orders_b": interpreted(
                "orders_b",
                count("finished", finished),
                count("success_rate", done, divide_by="finished"),
            ),
        },
        {f"d.orders_{m}": profile(f"orders_{m}", attr_0=["S", "F", "W"]) for m in "ab"},
    )
    for member in ("d.orders_a", "d.orders_b"):
        found = metrics_of(results, member)
        rate = found["success_rate"]
        assert found[rate.divide_by].filters == [finished], member
    assert metrics_of(results, "d.orders_a")["finished"].filters == []


def _claimed(name, *metrics):
    """A member whose order concept is claimed by its grain and a second identifier."""
    result = interpreted(name, *metrics)
    meaning = result.interpretation.model_copy(
        update={
            "concepts": [
                Concept(name="order", label="주문", identifier_columns=["order_id", "attr_1"])
            ]
        }
    )
    return result.model_copy(update={"interpretation": meaning})


def _sampled(name):
    """A member's profile: two rows sampled of three, its grain and second identifier each
    seen once a row there."""
    from core.analysis.profile import ColumnProfile, TableProfile, ValueCount

    def seen(column, values):
        return ColumnProfile(
            name=column,
            type="string",
            non_null=len(values),
            distinct=len(set(values)),
            values_complete=True,
            values=[ValueCount(value=v, count=1) for v in values],
        )

    return TableProfile(
        database="d",
        table=name,
        status="profiled",
        sample_rows=2,
        partition_rows=3,
        columns=[seen("order_id", ["o1", "o2"]), seen("attr_1", ["a1", "a2"])],
    )


def test_a_denominator_by_a_second_identifier_seen_unique_in_a_sample_is_kept():
    """2026-10-23 review D1: a column seen once a row in a sample is no key. The average
    over the second identifier's count, carried, divides by that count, never by the
    member's count of its grain: a row out of the sample without the identifier makes
    them 30 and 20. Made one only at publish, on the keys as counted (namesakes.py)."""
    results = align_family_metrics(
        catalog(table("orders_a"), table("orders_b")),
        {
            "d.orders_a": _claimed(
                "orders_a",
                metric("alt_count", target="attr_1"),
                metric("average", aggregation="sum", target="amount", divide_by="alt_count"),
            ),
            "d.orders_b": _claimed("orders_b", metric("rows_count")),
        },
        {"d.orders_a": _sampled("orders_a"), "d.orders_b": _sampled("orders_b")},
    )
    b = metrics_of(results, "d.orders_b")
    assert b[b["average"].divide_by].target_column == "attr_1"
    assert b["rows_count"].target_column == "order_id"
    assert "alt_count" in b


def test_one_definition_has_the_first_member_s_label_on_every_member():
    """2026-10-23 review O, No 3: one condition labelled "등록 완료" on one region's copy and
    "등록 시작" on another's. The first member's label, the other's kept as a synonym; not
    where that label is the member's name of another figure."""
    done = Filter(column="attr_0", op="=", value="S")

    def labelled(name, label, *filters):
        return metric(name, filters=list(filters)).model_copy(update={"label": label})

    results = align_family_metrics(
        catalog(
            table("orders_a"),
            table("orders_b"),
            table("orders_c", [Column(name="bonus", type="double")]),
        ),
        {
            "d.orders_a": interpreted("orders_a", labelled("done", "주문 완료 수", done)),
            "d.orders_b": interpreted("orders_b", labelled("taken", "주문 접수 수", done)),
            # Its "주문 완료 수" is a sum of its own column: the label is another figure's here.
            "d.orders_c": interpreted(
                "orders_c",
                metric("bonus_total", aggregation="sum", target="bonus").model_copy(
                    update={"label": "주문 완료 수"}
                ),
                labelled("taken", "주문 접수 수", done),
            ),
        },
        {f"d.orders_{m}": profile(f"orders_{m}", attr_0=["S", "F"]) for m in "abc"},
    )
    b, c = metrics_of(results, "d.orders_b"), metrics_of(results, "d.orders_c")
    assert "done" not in b  # its own under another name
    assert (b["taken"].label, b["taken"].synonyms) == ("주문 완료 수", ["주문 접수 수"])
    assert c["taken"].label == "주문 접수 수"


def test_a_denominator_carried_under_a_name_of_its_own_is_never_labelled_by_that_name():
    """2026-10-23 review O: "단말 수 (device_count_family)". A template's denominator the
    member defines otherwise under the same label is told apart by its conditions' values,
    or by the column it counts."""
    done = Filter(column="attr_0", op="=", value="S")
    finished = Filter(column="attr_0", op="in", value=["S", "F"])

    def count(name, label, *filters, **more):
        made = metric(name, aggregation="count", target=None, filters=list(filters), **more)
        return made.model_copy(update={"label": label})

    results = align_family_metrics(
        catalog(table("orders_a"), table("orders_b")),
        {
            "d.orders_a": interpreted(
                "orders_a",
                count("finished", "결과 확정 수", finished),
                count("success_rate", "성공률", done, divide_by="finished"),
                metric("buyers", target="attr_2").model_copy(update={"label": "구매자 수"}),
                metric(
                    "buyer_share", target="attr_2", filters=[done], divide_by="buyers"
                ).model_copy(update={"label": "구매자 비율"}),
            ),
            "d.orders_b": interpreted(
                "orders_b",
                count("finished", "결과 확정 수"),
                count("buyers", "구매자 수"),
            ),
        },
        {f"d.orders_{m}": profile(f"orders_{m}", attr_0=["S", "F", "W"]) for m in "ab"},
    )
    b = metrics_of(results, "d.orders_b")
    minted = b[b["success_rate"].divide_by]
    assert minted.filters == [finished]
    assert minted.label == "결과 확정 수 (S, F)"
    # No condition tells the buyers counted by `attr_2` from the member's rows of that
    # label: the column it counts does.
    assert b[b["buyer_share"].divide_by].label == "구매자 수 (attr_2)"
    assert not any("_family" in m.label for m in b.values())
