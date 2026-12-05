"""JSON field reads drawn separately, so existing survey seeds keep their meaning.

The world: orders whose `attrs` text is a JSON object of each order's details (a tier of
many values, a fee, a quantity written as text, a flag, a nested level, a key not a plain
name, a list), and the shops they belong to, whose `meta` text holds a region. The rows
hold every way a field can be absent: the key missing, JSON null, an object or a list at
the path, a text that is no JSON, a NULL column; a quantity that is no number ('n/a', '',
'1,000'). The knowledge holds each field as its profile would (json_values.measured:
numeric_text, values all listed or not), and the QuerySpec path reads each field as a
column of its own (json_columns.with_field_columns).

Three cases, each drawn on its own (json_draws):

- read: a figure broken down by a field (text, boolean, nested, a parent's), or counting
  a field's distinct values;
- cast: a figure of a number or a number written as text (sum, avg, min, max, count);
- condition: conditions on fields of each kind, every operator a kind takes.
"""

import json
from datetime import UTC, datetime
from typing import Any

from core.analysis.json_text import JsonField
from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import Condition, Dimension, Measure, QuerySpec
from oracle.generator import Chooser, Example, RandomChooser, World, _col, _join, _table

ORDERS = "o.orders"
SHOPS = "o.shops"
JSON_CASES = ("read", "cast", "condition")

TIERS = [f"t{i:02d}" for i in range(1, 15)]  # past the dozen a sample of objects keeps
LEVELS = ["basic", "plus", "pro"]
REGIONS = ["north", "south", "east"]
SHOP_IDS = ["s1", "s2", "s3"]
# A quantity as the rows write it: numbers as text, a JSON number, and text that is none.
QUANTITIES: list[Any] = ["12.5", "3", "-2", "0.50", "007", 4, 12.5, "n/a", "", "1,000"]
FEES = [0, 1.5, 3, 10, 12.5, -4]
# A field's absence, as a row may write it.
ABSENT = ("missing", "null", "object", "list")


def _field(path, kind, values, complete) -> JsonField:
    """A field as its profile knows it: `numeric_text` a text marked as numbers."""
    numeric = kind == "numeric_text"
    return JsonField(
        path=path,
        kind="text" if numeric else kind,
        seen=10,
        values=values,
        values_complete=complete,
        numeric_text=numeric,
    )


ORDER_FIELDS = [
    _field(["tier"], "text", TIERS, True),
    _field(["fee"], "number", [str(f) for f in FEES[:3]], False),
    _field(["qty"], "numeric_text", ["12.5", "3", "n/a"], False),
    _field(["gift"], "boolean", ["true", "false"], True),
    _field(["plan", "level"], "text", LEVELS, True),
    _field(["unit price"], "number", ["2"], False),
    _field(["tags"], "array", [], None),
]
SHOP_FIELDS = [_field(["region"], "text", REGIONS, None)]


def _absent(c: Chooser) -> Any:
    """How a row holds no value of a field: its key missing, or another value there."""
    return {"null": None, "object": {"x": 1}, "list": [1, 2]}.get(c.pick(ABSENT), ...)


def _object(c: Chooser) -> dict[str, Any]:
    drawn: dict[str, Any] = {
        "tier": c.pick(TIERS),
        "fee": c.pick(FEES),
        "qty": c.pick(QUANTITIES),
        "gift": c.pick([True, False]),
        "plan": {"level": c.pick(LEVELS)} if c.chance(0.8) else c.pick([None, "basic"]),
        "unit price": c.pick([1, 2, 2.5]),
        "tags": c.pick([[], ["a"], ["a", "b"]]),
    }
    out: dict[str, Any] = {}
    for key, value in drawn.items():
        held = value if c.chance(0.8) else _absent(c)
        if held is not ...:
            out[key] = held
    return out


def _attrs(c: Chooser) -> str | None:
    shape = c.pick(["object"] * 8 + ["text", "null", "array"])
    if shape == "text":
        return "not json"
    if shape == "null":
        return None
    if shape == "array":
        return json.dumps([_object(c)])
    return json.dumps(_object(c))


def json_world(c: Chooser) -> World:
    orders = _table(
        ORDERS,
        [
            _col("order_id", "string", "identifier"),
            _col("shop_id", "string", "identifier"),
            _col("attrs", "string", "attribute", json_fields=ORDER_FIELDS),
            _col("price", "double", "measure"),
        ],
        key_columns=["order_id"],
    )
    shops = _table(
        SHOPS,
        [
            _col("shop_id", "string", "identifier"),
            _col("meta", "string", "attribute", json_fields=SHOP_FIELDS),
        ],
        role="dimension",
        key_columns=["shop_id"],
        key_verified=True,
    )
    shop_rows = []
    for shop in SHOP_IDS:
        region = c.pick([*REGIONS, None])
        meta = json.dumps({"region": region} if region else {})
        shop_rows.append((shop, meta if c.chance(0.9) else "{broken"))
    order_rows = [
        (f"o{i}", c.pick([*SHOP_IDS, None, "s9"]), _attrs(c), c.pick([1.0, 2.5, 10.0, None]))
        for i in range(c.int(4, 14))
    ]
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 9, 27, tzinfo=UTC),
        analysis_runs=[],
        tables=[orders, shops],
        joins=[_join(ORDERS, SHOPS, [("shop_id", "shop_id")], False)],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    return World(snapshot, {ORDERS: order_rows, SHOPS: shop_rows}, {"json"})


# (table, field column, kind) of the fields a spec may read: each a column of its table.
TEXTS = [(ORDERS, "attrs.tier", "text"), (ORDERS, "attrs.plan.level", "text")]
BOOLEANS = [(ORDERS, "attrs.gift", "boolean")]
NUMBERS = [
    (ORDERS, "attrs.fee", "number"),
    (ORDERS, "attrs.qty", "numeric_text"),
    (ORDERS, "attrs.unit price", "number"),
]
PARENT = [(SHOPS, "meta.region", "text")]
_OPS = {
    "text": ["=", "!=", "in", "not in", "like", "not like", "is null", "is not null"],
    "boolean": ["=", "!=", "is null", "is not null"],
    "number": ["=", "!=", "in", ">", ">=", "<", "<=", "between", "is null", "is not null"],
}


def _value(c: Chooser, column: str, kind: str) -> str:
    if kind == "boolean":
        return c.pick(["true", "false"])
    if kind in ("number", "numeric_text"):
        return c.pick(["0", "3", "4", "12.5", "-2", "2"])
    pool = {"attrs.tier": TIERS, "attrs.plan.level": LEVELS, "meta.region": REGIONS}[column]
    return c.pick([*pool, "none of them"])


def _condition(c: Chooser, feats: set[str]) -> Condition:
    table, column, kind = c.pick([*TEXTS, *BOOLEANS, *NUMBERS, *PARENT])
    ops = _OPS["number" if kind == "numeric_text" else kind]
    op = c.pick(ops)
    feats.add(f"json.condition.{kind}")
    feats.add(f"json.condition.{op}")
    if op in ("is null", "is not null"):
        return Condition(table=table, column=column, op=op, value="")
    if op in ("in", "not in"):
        return Condition(
            table=table, column=column, op=op, value=[_value(c, column, kind) for _ in range(2)]
        )
    if op == "between":
        low, high = sorted((_value(c, column, kind) for _ in range(2)), key=float)
        return Condition(table=table, column=column, op=op, value=[low, high])
    if op in ("like", "not like"):
        return Condition(table=table, column=column, op=op, value=_value(c, column, kind)[:2] + "%")
    return Condition(table=table, column=column, op=op, value=_value(c, column, kind))


def _base_measure(c: Chooser) -> Measure:
    return c.pick(
        [
            Measure(table=ORDERS, aggregation="count", label="orders"),
            Measure(table=ORDERS, aggregation="sum", column="price", label="price"),
        ]
    )


def json_example(c: Chooser, case: str) -> Example:
    w = json_world(c)
    feats = set(w.features) | {f"json.case.{case}"}
    measures: list[Measure] = []
    dimensions: list[Dimension] = []
    filters: list[Condition] = []
    if case == "read":
        table, column, kind = c.pick([*TEXTS, *BOOLEANS, *PARENT])
        feats.add(f"json.read.{kind}" + (".parent" if table == SHOPS else ""))
        if c.chance(0.25) and table == ORDERS:
            measures = [
                Measure(table=ORDERS, aggregation="count_distinct", column=column, label="kinds")
            ]
            feats.add("json.read.count_distinct")
        else:
            measures = [_base_measure(c)]
            dimensions = [Dimension(table=table, column=column, label="by_field")]
    elif case == "cast":
        # The number written as text as often as the two numbers together.
        _, column, kind = c.pick([NUMBERS[1], *NUMBERS])
        aggregation = c.pick(["sum", "avg", "min", "max", "count"])
        feats.add(f"json.cast.{kind}.{aggregation}")
        measures = [Measure(table=ORDERS, aggregation=aggregation, column=column, label="figure")]
        if c.chance(0.5):
            table, by, _ = c.pick([(ORDERS, "shop_id", "own"), *TEXTS, *PARENT])
            dimensions = [Dimension(table=table, column=by, label="by")]
    else:
        measures = [_base_measure(c)]
        filters = [_condition(c, feats) for _ in range(c.int(1, 2))]
        if c.chance(0.3):
            table, by, _ = c.pick([*TEXTS, *BOOLEANS])
            dimensions = [Dimension(table=table, column=by, label="by")]
    spec = QuerySpec(answerable=True, measures=measures, dimensions=dimensions, filters=filters)
    return Example(w, spec, feats)


def json_draws(n: int, seed: int = 0):
    """`n` draws of each case (JSON_CASES), seeded apart from the other grammars'."""
    for case in JSON_CASES:
        for i in range(n):
            at = seed * 1_000_003 + i
            yield at, case, json_example(RandomChooser(at), case)
