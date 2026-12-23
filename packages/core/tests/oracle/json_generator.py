"""JSON field reads drawn separately, so existing survey seeds keep their meaning.

The world: orders whose `attrs` text is a JSON object of each order's details (a tier of
many values, a fee, a quantity written as text, a flag, a nested level, a key not a plain
name, a list), and the shops they belong to, whose `meta` text holds a region. The rows
hold every way a field can be absent: the key missing, JSON null, an object or a list at
the path, a text that is no JSON, a NULL column; a quantity that is no number ('n/a', '',
'1,000'). The knowledge holds each field as its profile would (json_values.measured:
numeric_text, values all listed or not), and the QuerySpec path reads each field as a
column of its own (json_columns.with_field_columns).

Each order's `doc` text holds the paths beyond keys (json_text.Step): a key holding a dot
beside the nested key its name would be (`["a.b"]` and `a.b`); a tuple of readings
(`bands`, its positions [0] and [3] in range in most rows, [6] past every row's end),
some of them numbers written as text, null or no number, and in some rows an object of
keys "0" and "3" or a text where the list is; a list of lists (`grid[1][0]`) and a list
of objects (`items[1].n`); a key of digits (`7`) where some rows' JSON is a list; and a
JSON object written as text (`flow->side`, `flow->force`), in some rows text that is no
JSON, an object or a number instead.

Seven cases, each drawn on its own (json_draws):

- read: a figure broken down by a field (text, boolean, nested, a parent's), or counting
  a field's distinct values;
- cast: a figure of a number or a number written as text (sum, avg, min, max, count);
- condition: conditions on fields of each kind, every operator a kind takes;
- collision: a figure of each of the two fields whose keys would read as one name;
- position: a figure of a tuple's position, in range or past the end, or a condition on
  one, broken down by the key of digits or not;
- nested: a position of a list of lists or of a list of objects, read, cast or compared;
- as_json: a field of a JSON object written as text, read, cast or compared.
"""

import json
from datetime import UTC, datetime
from typing import Any

from core.analysis.json_text import AS_JSON, JsonField
from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import Condition, Dimension, Measure, QuerySpec
from oracle.generator import Chooser, Example, RandomChooser, World, _col, _join, _table

ORDERS = "o.orders"
SHOPS = "o.shops"
JSON_CASES = ("read", "cast", "condition", "collision", "position", "nested", "as_json")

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
SIDES = ["buy", "sell"]
SKUS = ["k1", "k2", "k3"]
DOC_FIELDS = [
    _field(["a.b"], "number", ["1", "2"], False),
    _field(["a", "b"], "number", ["10", "20"], False),
    _field(["bands"], "array", [], None),
    _field(["bands", 0], "number", ["1.5", "2"], False),
    _field(["bands", 3], "numeric_text", ["4", "12.5"], False),
    _field(["bands", 6], "number", [], False),
    _field(["grid", 1, 0], "number", ["3"], False),
    _field(["grid", 0, 1], "text", ["x", "y", "4"], True),
    _field(["items", 0, "sku"], "text", SKUS, True),
    _field(["items", 1, "n"], "number", ["1", "2"], False),
    _field(["7"], "text", ["seven", "VII"], True),
    _field(["flow"], "text", [], False),
    _field(["flow", AS_JSON, "side"], "text", SIDES, True),
    _field(["flow", AS_JSON, "force"], "numeric_text", ["1.5", "2"], False),
]
# A value of a tuple's position or a list's, as a row writes it: a number, a number
# written as text, JSON null, text that is no number.
READINGS: list[Any] = [1.5, 2, 4, 12.5, -3, "4", "12.5", None, "n/a"]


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


def _bands(c: Chooser) -> Any:
    """A tuple of readings, of four in most rows; an object of position-like keys, a text
    or nothing in others."""
    shape = c.pick(["tuple"] * 6 + ["short", "object", "text", "missing"])
    if shape == "object":
        return {"0": c.pick(READINGS), "3": c.pick(READINGS)}
    if shape == "text":
        return "1,2,3,4"
    if shape == "missing":
        return ...
    return [c.pick(READINGS) for _ in range(4 if shape == "tuple" else c.int(0, 3))]


def _flow(c: Chooser) -> Any:
    """A JSON object written as text, in most rows; text that is no JSON, the object
    itself or a number in others."""
    shape = c.pick(["text"] * 6 + ["broken", "object", "number", "missing"])
    inner: dict[str, Any] = {}
    if c.chance(0.85):
        inner["side"] = c.pick([*SIDES, None, 3])
    if c.chance(0.85):
        inner["force"] = c.pick([1.5, 2, "2", "1.5", "n/a", None])
    if shape == "broken":
        return '{"side": "buy"'
    if shape == "object":
        return inner
    if shape == "number":
        return 12
    if shape == "missing":
        return ...
    return json.dumps(inner)


def _doc(c: Chooser) -> str | None:
    """An order's `doc` (module doc): the paths beyond keys."""
    if c.chance(0.08):
        return None
    if c.chance(0.08):
        return json.dumps([c.pick(READINGS) for _ in range(8)])  # a list: no key reads
    drawn: dict[str, Any] = {
        "a.b": c.pick([1, 2, 3, None, "x"]),
        "a": {"b": c.pick([10, 20, None])} if c.chance(0.85) else c.pick([[10], "a"]),
        "bands": _bands(c),
        "grid": [[c.pick(READINGS) for _ in range(2)] for _ in range(c.int(0, 2))],
        "items": [
            {"sku": c.pick([*SKUS, None]), "n": c.pick([1, 2, "2", None])}
            for _ in range(c.int(0, 2))
        ],
        "7": c.pick(["seven", "VII", None]),
        "flow": _flow(c),
    }
    if c.chance(0.15):
        drawn["grid"] = {"1": [5]}  # an object where the list of lists is
    return json.dumps({k: v for k, v in drawn.items() if v is not ... and c.chance(0.9)})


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
            _col("doc", "string", "attribute", json_fields=DOC_FIELDS),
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
        (
            f"o{i}",
            c.pick([*SHOP_IDS, None, "s9"]),
            _attrs(c),
            c.pick([1.0, 2.5, 10.0, None]),
            _doc(c),
        )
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
# The paths beyond keys (DOC_FIELDS), by name: (column, kind, what it exercises).
COLLIDING = [('doc["a.b"]', "number", "key_with_dot"), ("doc.a.b", "number", "nested_key")]
POSITIONS = [
    ("doc.bands[0]", "number", "in_range"),
    ("doc.bands[3]", "numeric_text", "in_range"),
    ("doc.bands[6]", "number", "past_end"),
]
NESTED = [
    ("doc.grid[1][0]", "number", "list_of_lists"),
    ("doc.grid[0][1]", "text", "list_of_lists"),
    ("doc.items[0].sku", "text", "list_of_objects"),
    ("doc.items[1].n", "number", "list_of_objects"),
]
AS_JSON_FIELDS = [("doc.flow->side", "text", "text"), ("doc.flow->force", "numeric_text", "number")]
DIGIT_KEY = (ORDERS, "doc.7", "text")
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
    pool = {
        "attrs.tier": TIERS,
        "attrs.plan.level": LEVELS,
        "meta.region": REGIONS,
        "doc.grid[0][1]": ["x", "y", "4"],
        "doc.items[0].sku": SKUS,
        "doc.flow->side": SIDES,
        "doc.7": ["seven", "VII"],
    }[column]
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


def _two_values(filters: list[Condition]) -> bool:
    """Whether `filters` ask one field to equal two values: refused by both sides
    (spec.contradiction), with no answer of theirs to compare."""
    equal = {(f.table, f.column, f.value) for f in filters if f.op == "="}
    return len(equal) > len({place[:2] for place in equal})


def _base_measure(c: Chooser) -> Measure:
    return c.pick(
        [
            Measure(table=ORDERS, aggregation="count", label="orders"),
            Measure(table=ORDERS, aggregation="sum", column="price", label="price"),
        ]
    )


def _figure_of(c: Chooser, column: str, kind: str, feats: set[str]) -> Measure:
    """A figure of the field `column`: an aggregate a number takes, or a text's count."""
    if kind == "text":
        aggregation = c.pick(["count", "count_distinct"])
    else:
        aggregation = c.pick(["sum", "avg", "min", "max", "count"])
    feats.add(f"json.figure.{aggregation}")
    return Measure(table=ORDERS, aggregation=aggregation, column=column, label="figure")


def _beyond_keys(c: Chooser, case: str, feats: set[str]) -> QuerySpec:
    """A spec of the paths beyond keys (module doc's last four cases)."""
    if case == "collision":
        # Both: each name reads its own path, whichever the other holds.
        measures = [
            Measure(table=ORDERS, aggregation=c.pick(["sum", "max", "count"]), column=n, label=n)
            for n, _, _ in COLLIDING
        ]
        feats.add("json.collision.both")
        filters = []
        if c.chance(0.4):
            column, kind, _ = c.pick(COLLIDING)
            filters = [Condition(table=ORDERS, column=column, op=">", value=c.pick(["1", "10"]))]
            feats.add("json.collision.condition")
        return QuerySpec(answerable=True, measures=measures, filters=filters)
    pool = {"position": POSITIONS, "nested": NESTED, "as_json": AS_JSON_FIELDS}[case]
    column, kind, side = c.pick(pool)
    feats.add(f"json.{case}.{side}")
    dimensions: list[Dimension] = []
    filters: list[Condition] = []
    if kind == "text" and c.chance(0.5):
        measures = [_base_measure(c)]
        dimensions = [Dimension(table=ORDERS, column=column, label="by_field")]
        feats.add(f"json.{case}.read")
    elif c.chance(0.35):
        measures = [_base_measure(c)]
        filters = [_condition_on(c, column, kind, feats)]
        feats.add(f"json.{case}.condition")
    else:
        measures = [_figure_of(c, column, kind, feats)]
        feats.add(f"json.{case}.figure.{kind}")
    if case == "position" and c.chance(0.4):
        _, by, _ = DIGIT_KEY
        dimensions = [Dimension(table=ORDERS, column=by, label="by")]
        feats.add("json.key_of_digits")
    return QuerySpec(answerable=True, measures=measures, dimensions=dimensions, filters=filters)


def _condition_on(c: Chooser, column: str, kind: str, feats: set[str]) -> Condition:
    """A condition on the field `column` of `kind`, by an operator the kind takes."""
    op = c.pick(_OPS["number" if kind == "numeric_text" else kind])
    feats.add(f"json.condition.{op}")
    if op in ("is null", "is not null"):
        return Condition(table=ORDERS, column=column, op=op, value="")
    if op in ("in", "not in"):
        return Condition(
            table=ORDERS, column=column, op=op, value=[_value(c, column, kind) for _ in range(2)]
        )
    if op == "between":
        low, high = sorted((_value(c, column, kind) for _ in range(2)), key=float)
        return Condition(table=ORDERS, column=column, op=op, value=[low, high])
    if op in ("like", "not like"):
        return Condition(
            table=ORDERS, column=column, op=op, value=_value(c, column, kind)[:1] + "%"
        )
    return Condition(table=ORDERS, column=column, op=op, value=_value(c, column, kind))


def json_example(c: Chooser, case: str) -> Example:
    w = json_world(c)
    feats = set(w.features) | {f"json.case.{case}"}
    measures: list[Measure] = []
    dimensions: list[Dimension] = []
    filters: list[Condition] = []
    if case not in ("read", "cast", "condition"):
        return Example(w, _beyond_keys(c, case, feats), feats)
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
        while _two_values(filters):
            filters[-1] = _condition(c, feats)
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
