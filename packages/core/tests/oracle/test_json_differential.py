"""JSON fields read as columns answer as the interpreter counts (D34): a breakdown by a
field, a figure of a number or a number written as text, conditions on fields of each
kind, and the paths beyond keys (two keys whose names would be one, a tuple's positions in
range and past the end, a list of lists, a list of objects, a key of digits, a JSON object
written as text), each case drawn at least JSON_DRAWS times (json_generator.json_draws).

    KNORIA_ORACLE=1 mise exec -- uv run pytest \
        packages/core/tests/oracle/test_json_differential.py -m oracle -s
"""

import os
from collections import Counter

import pytest

from core.query.spec import Condition, Dimension, Measure, QuerySpec
from oracle.engine import differ
from oracle.generator import RandomChooser
from oracle.interpreter import interpret
from oracle.json_generator import DOC_FIELDS, JSON_CASES, ORDERS, json_draws, json_world

ON = os.environ.get("KNORIA_ORACLE") == "1"
N = int(os.environ.get("KNORIA_ORACLE_EXAMPLES", "1000"))
SEED = int(os.environ.get("KNORIA_ORACLE_SEED", "0"))
# Each case, at least this often (a tenth of a survey's examples, up to 200).
JSON_DRAWS = max(50, min(200, N // 10))

pytestmark = [
    pytest.mark.oracle,
    pytest.mark.skipif(not ON, reason="the oracle runs with KNORIA_ORACLE=1"),
]


def test_every_json_field_read_answers_as_the_interpreter_counts():
    kinds: Counter = Counter()
    features: Counter = Counter()
    wrong = []
    for seed, case, ex in json_draws(JSON_DRAWS, SEED):
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[(case, out.kind)] += 1
        features.update(ex.features)
        if out.kind != "match":
            wrong.append((case, seed, out.kind, out.detail[:200], out.refusal[:200]))
    print("json draws:", dict(kinds))
    print("json features:", dict(sorted(features.items())))
    assert not wrong, wrong[:5]
    for case in JSON_CASES:
        assert kinds[(case, "match")] >= JSON_DRAWS, case
    # Every kind and operator was drawn.
    for name in (
        "json.read.text",
        "json.read.boolean",
        "json.read.text.parent",
        "json.read.count_distinct",
        *(f"json.cast.{k}.{a}" for k in ("number", "numeric_text") for a in ("sum", "avg")),
        *(f"json.condition.{k}" for k in ("text", "boolean", "number", "numeric_text")),
        *(f"json.condition.{op}" for op in ("=", "!=", "in", "not in", "like", "between", ">")),
        "json.condition.is null",
        "json.collision.both",
        "json.collision.condition",
        *(f"json.position.{side}" for side in ("in_range", "past_end")),
        *(f"json.nested.{side}" for side in ("list_of_lists", "list_of_objects")),
        *(f"json.as_json.{side}" for side in ("text", "number")),
        *(f"json.{case}.condition" for case in ("position", "nested", "as_json")),
        *(f"json.position.figure.{kind}" for kind in ("number", "numeric_text")),
        *(f"json.nested.figure.{kind}" for kind in ("number", "text")),
        *(f"json.as_json.figure.{kind}" for kind in ("text", "numeric_text")),
        "json.nested.read",
        "json.as_json.read",
        "json.key_of_digits",
    ):
        assert features[name] > 0, name


def test_each_path_beyond_keys_reads_its_values_and_none_past_a_lists_end():
    """Both sides of each: the values a field holds counted alike (the compiled SQL and
    the interpreter), some in range, none past the end of every row's tuple."""
    counted: Counter = Counter()
    wrong = []
    for seed in range(JSON_DRAWS):
        w = json_world(RandomChooser(SEED * 1_000_003 + seed))
        for f in DOC_FIELDS:
            if f.kind == "array":
                continue
            name = "doc" + ("" if f.name.startswith("[") else ".") + f.name
            spec = QuerySpec(
                answerable=True,
                measures=[Measure(table=ORDERS, aggregation="count", column=name, label="n")],
            )
            out = differ(w.snapshot, spec, w.rows)
            if out.kind != "match":
                wrong.append((seed, name, out.kind, out.detail[:200], out.refusal[:200]))
                continue
            counted[name] += out.actual[0][0]
    assert not wrong, wrong[:5]
    assert counted["doc.bands[6]"] == 0
    held = {name for name, n in counted.items() if n}
    assert held == {
        "doc" + ("" if f.name.startswith("[") else ".") + f.name
        for f in DOC_FIELDS
        if f.kind != "array"
    } - {"doc.bands[6]"}


def test_a_number_written_as_text_counts_what_is_a_number_and_reads_the_rest_none():
    w = json_world(RandomChooser(0))
    rows = {
        ORDERS: [
            ("o1", "s1", '{"qty": "12.5"}', 1.0, None),
            ("o2", "s1", '{"qty": 4}', 1.0, None),
            ("o3", "s1", '{"qty": "007"}', 1.0, None),
            ("o4", "s1", '{"qty": "n/a"}', 1.0, None),
            ("o5", "s1", '{"qty": ""}', 1.0, None),
            ("o6", "s1", '{"qty": "1,000"}', 1.0, None),
            ("o7", "s1", '{"qty": {"x": 1}}', 1.0, None),
            ("o8", "s1", "not json", 1.0, None),
            ("o9", "s1", None, 1.0, None),
        ],
        "o.shops": [("s1", '{"region": "north"}')],
    }
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table=ORDERS, aggregation="sum", column="attrs.qty", label="qty"),
            Measure(table=ORDERS, aggregation="count", column="attrs.qty", label="n"),
        ],
        filters=[Condition(table=ORDERS, column="attrs.qty", op=">", value="4")],
    )
    assert [r.values for r in interpret(w.snapshot, spec, rows).rows] == [(19.5, 2)]
    out = differ(w.snapshot, spec, rows)
    assert (out.kind, out.actual) == ("match", [(19.5, 2)])
    by_region = spec.model_copy(
        update={
            "filters": [],
            "dimensions": [Dimension(table="o.shops", column="meta.region", label="region")],
        }
    )
    out = differ(w.snapshot, by_region, rows)
    assert (out.kind, out.actual) == ("match", [("north", 23.5, 3)])


DOC = {
    # Two keys whose names would be one: each read by its own path.
    "o1": {"a.b": 1, "a": {"b": 20}, "bands": [1.5, 2, None, "12.5"], "7": "seven"},
    # A tuple of numbers written as text, one no number, one null; a shorter list.
    "o2": {"a.b": "x", "a": {"b": None}, "bands": ["4", "n/a", 3, None]},
    "o3": {"bands": [2.5, 1]},
    # An object of keys "0" and "3" where the list is; a text there.
    "o4": {"bands": {"0": 7, "3": 9}, "7": None},
    "o5": {"bands": "1,2,3,4"},
    # A list of lists and a list of objects; an object where the list of lists is.
    "o6": {"grid": [[1, "x"], [3, 4]], "items": [{"sku": "k1"}, {"n": "2"}]},
    "o7": {"grid": {"1": [5]}, "items": [{"sku": None}]},
    # A JSON object written as text; text that is no JSON; the object itself; a number.
    "o8": {"flow": '{"side": "buy", "force": "1.5"}'},
    "o9": {"flow": '{"side": "sell"'},
    "o10": {"flow": {"side": "buy", "force": 2}},
    "o11": {"flow": 12},
}
# Each field's value in each order's row (D34), as written by hand.
READ = {
    'doc["a.b"]': {"o1": 1.0},
    "doc.a.b": {"o1": 20.0},
    "doc.bands[0]": {"o1": 1.5, "o2": 4.0, "o3": 2.5},
    "doc.bands[3]": {"o1": 12.5},
    "doc.bands[6]": {},
    "doc.grid[1][0]": {"o6": 3.0},
    "doc.grid[0][1]": {"o6": "x"},
    "doc.items[0].sku": {"o6": "k1"},
    "doc.items[1].n": {"o6": 2.0},  # a number field's text of a number reads as one
    "doc.7": {"o1": "seven"},
    "doc.flow->side": {"o8": "buy"},
    "doc.flow->force": {"o8": 1.5},
}


def test_each_path_beyond_keys_reads_none_wherever_a_row_holds_no_such_value():
    """A missing key, a position past the end, JSON null, a key read of a list or a
    position of an object, a text that is no JSON, a failed cast: each NULL, alike."""
    import json

    w = json_world(RandomChooser(0))
    rows = {
        ORDERS: [(order, "s1", "{}", 1.0, json.dumps(doc)) for order, doc in DOC.items()]
        + [("o12", "s1", "{}", 1.0, json.dumps([1, 2, 3, 4])), ("o13", "s1", "{}", 1.0, None)],
        "o.shops": [("s1", '{"region": "north"}')],
    }
    for name, values in READ.items():
        number = not isinstance(next(iter(values.values()), 0.0), str)
        spec = QuerySpec(
            answerable=True,
            measures=[Measure(table=ORDERS, aggregation="count", label="n")],
            dimensions=[
                Dimension(table=ORDERS, column="order_id", label="order"),
                *([] if number else [Dimension(table=ORDERS, column=name, label="value")]),
            ],
            filters=[Condition(table=ORDERS, column=name, op="is not null", value="")],
        )
        out = differ(w.snapshot, spec, rows)
        assert out.kind == "match", (name, out.detail, out.refusal)
        held = {r[0] for r in out.actual}
        assert held == set(values), name
        if not number:
            assert {r[0]: r[1] for r in out.actual} == values, name
            continue
        figure = spec.model_copy(
            update={
                "measures": [Measure(table=ORDERS, aggregation="sum", column=name, label="v")],
                "filters": [],
                "dimensions": [Dimension(table=ORDERS, column="order_id", label="order")],
            }
        )
        out = differ(w.snapshot, figure, rows)
        assert out.kind == "match", (name, out.detail, out.refusal)
        assert {r[0]: r[1] for r in out.actual if r[1] is not None} == values, name
