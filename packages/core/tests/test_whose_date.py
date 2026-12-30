"""The rows of a counted table that have a date of their own, beside a period named on a date of the
row each belongs to (query/whose_date.py): which of the two they are counted by is the reading's to
say. Its writer is told once how each is counted and how to say the other, and what it writes then
is what is computed. Made-up tables only."""

import sys
from pathlib import Path as FilePath

import pytest

from core.knowledge.model import MetricKnowledge
from core.query.path import Path, PathAnswer
from core.query.spec import QuerySpec
from core.query.whose_date import own_dated, repair

sys.path.insert(0, str(FilePath(__file__).parent))
from test_left_empty_told import Writes, by_spec, codes
from test_query_semantics import column, join, on_duck, snapshot, table

ORDERS = table(
    "shop.orders",
    [
        column("id", "string", "identifier", label="Order"),
        column("placed", "date", "time", label="Placed on"),
        column("paid", "date", "time", label="Paid on"),
        column("shop", "string", "attribute", label="Shop"),
    ],
    key_columns=["id"], key_verified=True, label="Orders",
)  # fmt: skip
REFUNDS = table(
    "shop.refunds",
    [
        column("id", "string", "identifier", label="Refund"),
        column("order_id", "string", "identifier", label="Refunded order"),
        column("made", "date", "time", label="Refunded on"),
        column("saved", "timestamp", "time", label="Saved at", time_sense="record_keeping"),
    ],
    key_columns=["id"], key_verified=True, label="Refunds",
)  # fmt: skip
TO_ORDER = join("shop.refunds", "shop.orders", ("order_id", "id"))
WAY = [TO_ORDER.id]
KNOWN = snapshot([ORDERS, REFUNDS], [TO_ORDER])
ROWS = {
    # Paid in June: 1, 2, 3 and 4. Refunded in June: a, of an order of May. Of June's: b and c.
    ORDERS.id: [
        ("1", "2026-05-30", "2026-06-01", "North"),
        ("2", "2026-06-02", "2026-06-03", "North"),
        ("3", "2026-06-10", "2026-06-10", "North"),
        ("4", "2026-06-20", "2026-06-21", "North"),
        ("5", "2026-05-02", "2026-05-02", "North"),
    ],
    REFUNDS.id: [
        ("a", "5", "2026-06-05", "2026-06-05"),
        ("b", "3", "2026-07-02", "2026-07-02"),
        ("c", "4", "2026-07-20", "2026-07-20"),
    ],
}
ASKED = "What share of the orders of June 2026 was refunded?"
PAID = {"table": ORDERS.id, "column": "paid"}
MADE = {"table": REFUNDS.id, "column": "made"}
COUNTED = {"table": ORDERS.id, "aggregation": "count", "label": "Orders"}
REFUNDED = {"table": REFUNDS.id, "aggregation": "count", "label": "Refunds"}
SHARE = {"label": "Refunded share", "derive": {"op": "ratio", "of": 0, "other": 1}}


def june(on: dict | None = PAID, *via: str) -> dict:
    period = {"start": "2026-06-01", "end": "2026-06-30", "quote": "June 2026"}
    return period if on is None else period | {"column": on | {"via": [*via]}}


def rate(*via: str, **fields) -> dict:
    """The refunds over the orders of June, by the day an order was paid."""
    given = {"answerable": True, "measures": [REFUNDED, COUNTED, SHARE], "period": june(PAID, *via)}
    return given | fields


def asked(engine, **options):
    return by_spec(engine, known=KNOWN, run=on_duck(KNOWN, ROWS), asked=ASKED, **options)


def says(found) -> list[str]:
    return [n.text for n in found.notes if n.code in ("measure.period_on", "period.on")]


def test_the_writer_is_told_how_each_is_counted_and_what_it_says_then_is_computed():
    engine = Writes(rate(), rate(*WAY))
    found = asked(engine)
    assert (found.status, found.engine) == ("answered", "queryspec")
    assert found.rows == [["2", "4", "0.5"]]
    [told] = engine.told
    # The date named, that of the other rows, and the way to say the first of them too.
    assert "shop.orders.paid(Paid on)에 적혀" in told
    assert "shop.refunds(Refunds)의 행은 제 날짜 shop.refunds.made(Refunded on)로 셉니다" in told
    assert f'period.column에 via로 ["{WAY[0]}"](Refunds · Refunded order → Orders)' in told
    assert says(found) == ["기간은 Orders.Paid on 기준으로 셌습니다."]
    assert codes(found) == ["answer.retried_sent_back"]


def test_it_is_told_once_and_left_as_it_was_each_figure_says_its_own_date():
    engine = Writes(rate(), rate())
    found = asked(engine)
    assert len(engine.asked) == 2 and found.rows == [["1", "4", "0.25"]]
    assert says(found) == [
        "Refunds: 기간을 Refunded on 기준으로 셌습니다.",
        "Orders: 기간을 Paid on 기준으로 셌습니다.",
    ]


def test_the_way_said_at_once_is_asked_about_no_more():
    engine = Writes(rate(*WAY))
    assert asked(engine).rows == [["2", "4", "0.5"]] and len(engine.asked) == 1


def test_it_takes_no_other_check_s_turn():
    unread = rate(measures=[COUNTED | {"aggregation": "sum", "column": "tolls"}])  # no such column
    engine = Writes(unread, rate(), rate(*WAY))
    found = asked(engine)
    assert (found.status, found.rows, len(engine.asked)) == ("answered", [["2", "4", "0.5"]], 3)


def test_a_writer_that_cannot_say_it_then_leaves_it_to_a_later_path():
    got = PathAnswer(status="answered", sql="SELECT 1", columns=["share"], rows=[["0.5"]])
    cannot = {"answerable": False, "unsupported": "x", "reason": "x"}
    found = asked(Writes(rate(), cannot), later=[Path("direct", lambda *_: got)])
    assert (found.status, found.engine, found.rows) == ("answered", "direct", [["0.5"]])


def dated(known=KNOWN, **fields):
    return own_dated(known, QuerySpec.model_validate(rate(**fields)))


def test_the_rows_whose_date_is_unsaid_are_found_whatever_is_made_of_them():
    found = dated()
    assert found is not None
    assert (found.table, found.own, found.way) == (REFUNDS.id, "made", (TO_ORDER.id,))
    # Two figures beside each other are two dates as well, in whichever order.
    assert dated(measures=[COUNTED, REFUNDED]) == dated(measures=[REFUNDED, COUNTED]) == found


SAVED_ONLY = REFUNDS.model_copy(
    update={"columns": [c for c in REFUNDS.columns if c.name != "made"]}
)
SEVERAL = REFUNDS.model_copy(
    update={"columns": [*REFUNDS.columns, column("asked", "date", "time", label="Asked for on")]}
)
STATE = REFUNDS.model_copy(
    update={"role": "snapshot", "temporal_partition_keys": ["made"], "latest_partition": {}}
)
SWAP = TO_ORDER.model_copy(update={"id": "swap", "pairs": [("id", "id")]})
MONTH = {"label": "Month", "time_grain": "month"}
SAVED = {"table": REFUNDS.id, "column": "saved"}


@pytest.mark.parametrize(
    ("fields", "known"),
    [
        ({"period": june(None)}, KNOWN),
        ({"period": june(PAID, *WAY)}, KNOWN),
        ({"period": None}, KNOWN),
        ({"measures": [COUNTED]}, KNOWN),
        ({"measures": [REFUNDED]}, KNOWN),  # one date alone is what they can be of
        ({"period": june(MADE)}, KNOWN),  # an order has no one refund
        ({}, snapshot([ORDERS, REFUNDS])),  # nor is it known whose it is
        ({}, snapshot([ORDERS, REFUNDS], [TO_ORDER, SWAP])),
        ({}, snapshot([ORDERS, SAVED_ONLY], [TO_ORDER])),  # by their order's, as it is
        ({}, snapshot([ORDERS, SEVERAL], [TO_ORDER])),
        ({}, snapshot([ORDERS, STATE], [TO_ORDER])),  # a day's state is of no other day
        # What the reading says of the rows' own date itself.
        ({"filters": [MADE | {"op": ">=", "value": "2026-06-01"}]}, KNOWN),
        ({"dimensions": [MADE | MONTH]}, KNOWN),
        # A trend of another date of either: the other's rows would have no bucket of it.
        ({"dimensions": [{"table": ORDERS.id, "column": "placed"} | MONTH]}, KNOWN),
        ({"dimensions": [SAVED | MONTH]}, KNOWN),
    ],
)  # fmt: skip
def test_a_reading_that_says_whose_date_or_can_say_but_one_is_not_asked(fields, known):
    assert dated(known, **fields) is None


def test_a_figure_s_own_condition_on_its_date_says_it_too():
    kept = REFUNDED | {"filters": [MADE | {"op": ">=", "value": "2026-06-01"}]}
    assert dated(measures=[kept, COUNTED]) is None
    # One on something else of theirs says nothing of the date.
    other = REFUNDED | {
        "filters": [{"table": REFUNDS.id, "column": "id", "op": "!=", "value": "z"}]
    }
    assert dated(measures=[other, COUNTED]) is not None


def test_a_trend_of_the_date_named_is_asked_about():
    assert dated(dimensions=[PAID | MONTH]) is not None
    assert dated(dimensions=[{"table": ORDERS.id, "column": "shop", "label": "Shop"}]) is not None


def metric(ident: str, of: str, time: str | None) -> MetricKnowledge:
    return MetricKnowledge(
        id=ident, name=ident, label=ident, table=of, aggregation="count",
        target_column=None, time_column=time,
    )  # fmt: skip


def test_a_trend_of_a_table_neither_counts_is_of_both():
    shops = table("shop.shops", [column("shop", "string", "identifier"),
                                 column("opened", "date", "time", label="Opened on")],
                  key_columns=["shop"], key_verified=True, label="Shops")  # fmt: skip
    known = snapshot(
        [ORDERS, REFUNDS, shops], [TO_ORDER, join(ORDERS.id, shops.id, ("shop", "shop"))]
    )
    opened = {"table": shops.id, "column": "opened"} | MONTH
    assert dated(known, dimensions=[opened]) is not None


def test_a_metric_that_has_its_own_date_is_not_asked_about():
    metrics = [metric("made", REFUNDS.id, "made"), metric("any", REFUNDS.id, None)]
    known = snapshot([ORDERS, REFUNDS], [TO_ORDER], metrics)
    for ident, asks in (("made", False), ("any", True)):
        found = dated(known, measures=[{"metric": ident, "label": "Refunds"}, COUNTED])
        assert (found is not None) is asks
    # Beside another of the same rows that has none: they are read in one part.
    both = [{"metric": "made", "label": "Refunds"}, REFUNDED, COUNTED]
    assert dated(known, measures=both) is None
    # The date of a metric of the orders is none of theirs.
    known = snapshot([ORDERS, REFUNDS], [TO_ORDER], [metric("orders", ORDERS.id, "paid")])
    assert dated(known, measures=[REFUNDED, {"metric": "orders", "label": "Orders"}]) is not None


def test_a_ratio_counts_the_rows_it_is_divided_by():
    known = snapshot([ORDERS, REFUNDS], [TO_ORDER], [metric("orders", ORDERS.id, None)])
    share = REFUNDED | {"divide_by": "orders", "label": "Refunded share"}
    assert dated(known, measures=[share]) is not None


def test_an_inner_question_s_rows_are_asked_about_too():
    """Refunds an order of each shop, then the most of a shop."""
    shop = {"table": ORDERS.id, "column": "shop", "label": "Shop"}
    inner = {"measures": [REFUNDED, COUNTED], "dimensions": [shop]}
    most = {"table": "over", "column": "m0", "aggregation": "max", "label": "Most"}
    spec = {"answerable": True, "measures": [most]}
    outside = QuerySpec.model_validate(spec | {"over": inner, "period": june()})
    inside = QuerySpec.model_validate(spec | {"over": inner | {"period": june()}})
    for asked_, at in ((outside, "period.column"), (inside, "over.period.column")):
        found = own_dated(KNOWN, asked_)
        assert found is not None and found.at == at
        assert f"{at}에 via로" in repair(KNOWN, found)
    # What the inner one says of the refunds' own date, it says.
    for said in (
        {"filters": [MADE | {"op": ">=", "value": "2026-06-01"}]},
        {"dimensions": [MADE | MONTH]},
    ):
        own = QuerySpec.model_validate(spec | {"over": inner | said, "period": june()})
        assert own_dated(KNOWN, own) is None


def test_a_period_counted_from_today_is_named_where_it_is_written():
    relative = {"relative": "last_month", "quote": "last month", "column": PAID}
    found = dated(period=None, period_relative=relative)
    assert found is not None and found.at == "period_relative.column"


def test_of_two_such_tables_neither_is_told():
    """One way is all the date of a period is named by."""
    returns = REFUNDS.model_copy(update={"id": "shop.returns", "name": "returns"})
    known = snapshot(
        [ORDERS, REFUNDS, returns], [TO_ORDER, join(returns.id, ORDERS.id, ("order_id", "id"))]
    )
    third = REFUNDED | {"table": returns.id, "label": "Returns"}
    assert dated(known, measures=[COUNTED, REFUNDED, third]) is None
    assert dated(known, measures=[COUNTED, third]) is not None


def test_an_order_that_only_the_newest_day_s_table_holds_dates_nothing():
    """A table of events cut by day is met on its newest day alone (period.column_one_day)."""
    cut = ORDERS.model_copy(
        update={
            "columns": [*ORDERS.columns, column("base_dt", "string", "time", partition_key=True)],
            "temporal_partition_keys": ["base_dt"],
            "latest_partition": {"base_dt": "2026-07-29"},
        }
    )
    assert dated(snapshot([cut, REFUNDS], [TO_ORDER])) is None
