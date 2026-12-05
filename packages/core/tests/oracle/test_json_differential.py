"""JSON fields read as columns answer as the interpreter counts (D34): a breakdown by a
field, a figure of a number or a number written as text, conditions on fields of each
kind, each drawn at least JSON_DRAWS times (json_generator.json_draws).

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
from oracle.json_generator import JSON_CASES, ORDERS, json_draws, json_world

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
    ):
        assert features[name] > 0, name


def test_a_number_written_as_text_counts_what_is_a_number_and_reads_the_rest_none():
    w = json_world(RandomChooser(0))
    rows = {
        ORDERS: [
            ("o1", "s1", '{"qty": "12.5"}', 1.0),
            ("o2", "s1", '{"qty": 4}', 1.0),
            ("o3", "s1", '{"qty": "007"}', 1.0),
            ("o4", "s1", '{"qty": "n/a"}', 1.0),
            ("o5", "s1", '{"qty": ""}', 1.0),
            ("o6", "s1", '{"qty": "1,000"}', 1.0),
            ("o7", "s1", '{"qty": {"x": 1}}', 1.0),
            ("o8", "s1", "not json", 1.0),
            ("o9", "s1", None, 1.0),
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
