import json

from core.query.cache_blocks import separate
from core.query.execution_policy import ExecutionPolicy, using_policy
from core.query.trim import Fitted


def test_detail_experiment_only_adds_checkpoint_and_preserves_every_input_byte():
    fitted = Fitted("all tables", detail="all selected columns and rules")
    with using_policy(ExecutionPolicy(cache="baseline")):
        baseline = fitted.blocks()
    with using_policy(ExecutionPolicy(cache="detail")):
        improved = fitted.blocks()
    assert improved[:-1] == baseline
    assert improved[-1] == {"cachePoint": {"type": "default"}}
    # By default the question's own detail is sent after the table list's checkpoint,
    # uncached: a retry is the only reader of a write it costs every question.
    assert (
        fitted.blocks()
        == baseline
        == [
            {"text": "all tables"},
            {"cachePoint": {"type": "default"}},
            {"text": "all selected columns and rules"},
        ]
    )
    assert Fitted("whole catalog").blocks() == [
        {"text": "whole catalog"},
        {"cachePoint": {"type": "default"}},
    ]


def test_dynamic_split_is_reversible_including_null_values_and_partition_keys():
    catalog = {
        "tables": [
            {"table": "events", "newest_data": None, "columns": ["id"]},
            {"table": "state", "partition": {"key": "day", "newest": "2026-10-18"}},
        ]
    }
    stable, dynamic = separate("CATALOG " + json.dumps(catalog))
    rebuilt = json.loads(stable.removeprefix("CATALOG "))
    changes = json.loads(dynamic[dynamic.index("[") :])
    for item in changes:
        table = rebuilt["tables"][item["index"]]
        assert table["table"] == item["table"]
        for key, value in item["fields"].items():
            if key == "partition":
                table[key].update(value)
            else:
                table[key] = value
    assert rebuilt == catalog


def test_changed_freshness_keeps_static_prefix_but_sends_latest_value_after_cache():
    def blocks(day):
        with using_policy(ExecutionPolicy(cache="stable")):
            return Fitted(
                "CATALOG " + json.dumps({"tables": [{"table": "t", "newest_data": day}]})
            ).blocks()

    old, new = blocks("2026-10-17"), blocks("2026-10-18")
    assert old[:-1] == new[:-1]
    assert "2026-10-18" in new[-1]["text"]
