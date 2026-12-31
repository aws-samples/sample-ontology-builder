import json
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import test_explore
import test_query
from test_query import SNAPSHOT, FakeModel, by_country, result_rows

from core.analysis.athena import QueryFailed, QueryResult
from core.query.answer import answer
from core.query.cache_blocks import said_once, separate
from core.query.direct import answer_directly
from core.query.execution_policy import ExecutionPolicy, using_policy
from core.query.sparql import to_sparql
from core.query.trim import Fitted

POINT = {"cachePoint": {"type": "default"}}
DAY = date(2026, 9, 24)


def points(request):
    """Each cache point of a request: where it is, and what is before it."""
    found, before = [], []
    for block in request.get("system", []):
        (found.append(("system", list(before))) if block == POINT else before.append(block))
    for message in request["messages"]:
        for block in message["content"]:
            if block == POINT:
                found.append(("messages", list(before)))
            else:
                before.append((message["role"], block))
    return found


def read_again(first, again):
    """The second request reads from the cache all that the first one sent."""
    assert again.get("toolConfig") == first.get("toolConfig")
    (_, table_list), (where, everything) = points(first)
    assert points(again) == [("system", table_list), ("messages", everything)]
    assert where == "messages" and first["messages"][-1]["content"][-1] == POINT
    # Nothing of the first request is after its last point, and the second goes on from there.
    assert again["messages"][: len(first["messages"])] == first["messages"]
    assert len(again["messages"]) > len(first["messages"])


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


def test_the_words_sent_are_the_same_with_the_point_after_them():
    said = [
        {"role": "user", "content": [{"text": "before"}]},
        {"role": "assistant", "content": [{"text": "answered"}]},
        {"role": "user", "content": [{"text": "asked"}]},
    ]
    kept = json.loads(json.dumps(said))
    marked = said_once(said)
    assert said == kept  # the caller's own messages are not changed
    assert marked[:-1] == said[:-1]
    assert marked[-1] == {"role": "user", "content": [{"text": "asked"}, POINT]}


@pytest.mark.parametrize("cache", ["baseline", "detail", "stable"])
def test_a_spec_sent_back_reads_the_whole_first_request_from_the_cache(cache):
    good = by_country().model_dump(mode="json")
    bad = {**good, "measures": [{"metric": "dw.sales.ghost", "label": "매출"}]}

    class Model(FakeModel):
        def converse(self, **request):
            self.spec = good if self.calls else bad
            return super().converse(**request)

    model = Model(bad)
    with using_policy(ExecutionPolicy(cache=cache)):
        got = answer(
            "국가별 매출",
            SNAPSHOT,
            client=model,
            model_id="m",
            run_sql=lambda *_: result_rows(),
            today=DAY,
        )
    assert got.status == "answered" and len(model.calls) == 2
    first, again = model.calls
    if cache == "baseline":
        read_again(first, again)
    # The model takes four points and no more, whichever experiment runs.
    assert all(points(r)[-1][0] == "messages" and len(points(r)) <= 4 for r in (first, again))


def test_sql_sent_back_reads_the_whole_first_request_from_the_cache():
    model, ran = FakeModel({"answerable": True, "sql": "SELECT sum(amt) FROM dw.sales"}), []

    def run(*_):
        ran.append(1)
        if len(ran) == 1:
            raise QueryFailed("column not found")
        return QueryResult(["a"], [["10"]], 0)

    got = answer_directly("매출", SNAPSHOT, client=model, model_id="m", run_sql=run, today=DAY)
    assert got.status == "answered" and len(model.calls) == 2
    read_again(*model.calls)


def test_a_writer_that_looks_first_reads_the_question_from_the_cache_at_every_turn():
    wrong = test_explore.record('SELECT SUM(missing) AS "total" FROM shop.orders', "w")
    writer = test_explore.Writer(
        [test_explore.look(test_explore.REPEATED)], [wrong], [test_explore.record()]
    )
    assert test_explore.ask(writer).status == "answered"
    first, *later = writer.sent
    assert len(later) == 2
    for request in later:
        read_again(first, request)


def test_a_sparql_request_sent_back_too_seldom_to_read_it_writes_no_second_point():
    model = FakeModel({"answerable": False, "reason": "x", "sparql": ""})
    to_sparql("국가별 매출", test_query.SNAPSHOT, model, "m", DAY)
    assert [where for where, _ in points(model.calls[0])] == ["system"]
