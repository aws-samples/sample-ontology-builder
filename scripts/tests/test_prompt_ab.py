"""The prompt A/B's reading of the model's answers, offline: what it counts as a worse
answer, when a rise in those is a WORSE verdict, and which paths' prompts changed."""

import contextlib
import json
import sys
from pathlib import Path

import pytest

from core.bedrock import price_of

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    import prompt_ab
finally:
    sys.path.pop(0)

PARTITIONED = {"shop.orders": "order_day"}
COLUMNS = {
    "shop.orders": {"order_day", "ordered_at", "customer_id", "amount", "channel"},
    "shop.customers": {"customer_id", "region"},
}


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT SUM(t.amount) FROM shop.orders t WHERE t.order_day = '2026-07-30'",
        'SELECT SUM(t0."amount") FROM "shop"."orders" AS t0 WHERE t0."order_day" = \'2026-07-30\'',
        "SELECT SUM(amount) FROM shop.orders "
        "WHERE order_day = (SELECT MAX(order_day) FROM shop.orders)",
        "SELECT SUM(amount) FROM shop.orders WHERE order_day IN ('2026-07-30')",
        "WITH o AS (SELECT * FROM shop.orders WHERE order_day = '2026-07-30') "
        "SELECT SUM(amount) FROM o",
        "SELECT c.region, COUNT(*) FROM shop.customers c JOIN shop.orders o "
        "ON o.customer_id = c.customer_id AND o.order_day = '2026-07-30' GROUP BY 1",
        "SELECT SUM(t.amount) FROM shop.orders t WHERE t.order_day = '2026-07-30' "
        "AND t.ordered_at >= TIMESTAMP '2026-07-01 00:00:00'",
    ],
)
def test_an_event_table_read_on_one_partition_equality_alone_is_newest_only(sql):
    assert prompt_ab.newest_only(sql, PARTITIONED) == ["shop.orders"]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT SUM(t.amount) FROM shop.orders t "
        "WHERE t.order_day BETWEEN '2026-07-01' AND '2026-07-31'",
        "SELECT SUM(t.amount) FROM shop.orders t "
        "WHERE t.order_day >= '2026-07-01' AND t.order_day <= '2026-07-31'",
        "SELECT SUM(amount) FROM shop.orders WHERE order_day IN ('2026-07-29', '2026-07-30')",
        "SELECT SUM(t.amount) FROM shop.orders t "
        "WHERE date_parse(t.order_day, '%Y-%m-%d') >= DATE '2026-07-01'",
        # Reading every partition is no pin on the newest one.
        "SELECT SUM(amount) FROM shop.orders",
        # An equality to another table's column is a join, not a pinned day.
        "SELECT COUNT(*) FROM shop.orders o JOIN shop.daily d ON o.order_day = d.snap_day "
        "WHERE o.order_day >= '2026-07-01'",
        # A snapshot table (not in the partitioned tables) is read on its newest day by rule.
        "SELECT COUNT(*) FROM shop.customer_daily d WHERE d.snap_day = '2026-07-30'",
    ],
)
def test_a_period_or_a_join_on_the_partition_key_is_not_newest_only(sql):
    assert prompt_ab.newest_only(sql, PARTITIONED) == []


def test_one_newest_only_read_among_two_reads_of_the_table_is_found():
    sql = (
        "SELECT a.x, b.y FROM (SELECT SUM(amount) x FROM shop.orders "
        "WHERE order_day BETWEEN '2026-07-01' AND '2026-07-31') a CROSS JOIN "
        "(SELECT SUM(amount) y FROM shop.orders WHERE order_day = '2026-07-30') b"
    )
    assert prompt_ab.newest_only(sql, PARTITIONED) == ["shop.orders"]


def test_sql_that_does_not_parse_is_told_apart():
    assert prompt_ab.parses("SELECT 1 FROM shop.orders")
    assert not prompt_ab.parses("SELEC amount FROM WHERE")
    assert not prompt_ab.parses("")


def _fixture():
    return prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES).snapshot


@pytest.mark.parametrize(
    "sql",
    [
        # A column the table does not hold, qualified or not; a table the knowledge lacks.
        "SELECT SUM(o.discount) FROM shop.orders o WHERE o.load_dt >= '2026-07-01'",
        "SELECT SUM(price) FROM shop.orders WHERE load_dt >= '2026-07-01'",
        "SELECT o.amount FROM shop.orders o JOIN shop.stores s ON s.store_cd = o.store_cd "
        "WHERE o.load_dt >= '2026-07-01'",
        # A subquery reusing the outer alias and reading a column through it: the product
        # refuses it (which rows it meant cannot be told).
        "SELECT o.customer_id FROM shop.orders o WHERE o.load_dt >= '2026-07-01' AND o.amount > "
        "(SELECT AVG(o.amount) FROM shop.orders o WHERE o.load_dt >= '2026-07-01')",
        # Not one read-only SELECT.
        "DELETE FROM shop.orders",
    ],
)
def test_sql_the_product_s_firewall_refuses_is_counted_with_its_reason(sql):
    assert prompt_ab.firewall_refusal(sql, _fixture())


@pytest.mark.parametrize(
    "sql",
    [
        # The same alias inside a CTE and outside it, read outside for the CTE's own output
        # (a figure the CTE counts): the outer s is the CTE, never the table inside it.
        "WITH s AS (SELECT s.customer_id, COUNT(DISTINCT s.order_id) AS buy_cnt "
        "FROM shop.orders AS s WHERE s.load_dt >= '2026-07-01' GROUP BY 1) "
        "SELECT c.region_nm, COALESCE(SUM(s.buy_cnt), 0) FROM shop.customers c "
        "LEFT JOIN s ON s.customer_id = c.customer_id GROUP BY 1",
        # Output aliases, a CTE's and a derived table's columns are the SQL's own names.
        "WITH daily AS (SELECT date(order_dtm) AS day, SUM(amount) AS revenue "
        "FROM shop.orders WHERE load_dt >= '2026-07-01' GROUP BY 1) "
        'SELECT d.day AS "일", d.revenue AS "매출" FROM daily d '
        "JOIN (SELECT customer_id AS cid FROM shop.customers) x ON x.cid = x.cid "
        'ORDER BY "매출" DESC',
    ],
)
def test_names_the_sql_makes_itself_are_not_refused_whatever_alias_they_share(sql):
    assert prompt_ab.firewall_refusal(sql, _fixture()) == ""


def test_a_rise_above_one_run_or_a_tenth_of_the_runs_is_worse():
    assert prompt_ab.limit(12) == 1.2
    assert prompt_ab.limit(5) == 1
    assert prompt_ab.limit(30) == 3
    assert not prompt_ab.worse(0, 3, 30)
    assert prompt_ab.worse(0, 4, 30)
    assert not prompt_ab.worse(0, 1, 5)
    assert prompt_ab.worse(0, 2, 5)
    # A fall is never worse, however large.
    assert not prompt_ab.worse(9, 0, 30)


def test_the_verdict_is_worse_only_on_a_bad_metric_rising_past_its_limit():
    measured = {
        "direct": {
            "runs": 30,
            "base": {"newest_only": 0, "refused": 1, "answered": 29},
            "candidate": {"newest_only": 8, "refused": 1, "answered": 20},
        },
        "review": {"runs": 15, "base": {"doubted": 1}, "candidate": {"doubted": 2}},
    }
    worse, reasons = prompt_ab.verdict(measured)
    assert worse
    assert reasons == ["direct newest_only 0 -> 8 (limit 3)"]
    # An informational figure (answered) falling is no verdict of its own.
    measured["direct"]["candidate"]["newest_only"] = 2
    assert prompt_ab.verdict(measured) == (False, [])


def test_a_path_whose_request_differs_is_changed_and_one_unchanged_is_not():
    base = {"direct": [{"system": [{"text": "a"}]}], "sparql": [{"system": [{"text": "b"}]}]}
    same = json.loads(json.dumps(base))
    assert prompt_ab.changed_paths(base, same) == []
    same["direct"][0]["system"][0]["text"] = "a, reworded"
    assert prompt_ab.changed_paths(base, same) == ["direct"]
    # A path the base does not have (a new one) is changed.
    same["review"] = [{"system": []}]
    assert prompt_ab.changed_paths(base, same) == ["direct", "review"]
    # The model id asked for is no change of prompt.
    other = json.loads(json.dumps(base))
    other["sparql"][0]["modelId"] = "another"
    assert prompt_ab.changed_paths(base, other) == []


def test_every_answer_path_sends_one_request_per_case_on_the_fixture():
    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    built = prompt_ab.requests(inputs, prompt_ab.PATHS)
    assert sorted(built) == sorted(prompt_ab.PATHS)
    assert len(built["direct"]) == len(inputs.questions) >= 8
    assert len(built["review"]) == len(inputs.reviews)
    assert len(built["interpret"]) == len(inputs.tables)
    assert all(r["toolConfig"]["tools"] for rs in built.values() for r in rs)


def test_a_partition_distance_put_back_into_the_direct_catalog_changes_the_direct_prompt_alone(
    monkeypatch,
):
    from core.query import direct

    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    base = prompt_ab.requests(inputs, prompt_ab.PATHS)
    keyed = direct._partition

    def with_distance(table):
        found = keyed(table)
        if found and table.partition_lag:
            found["dates"] = {c: {"days_from_partition": [0, 0]} for c in table.partition_lag}
        return found

    monkeypatch.setattr(direct, "_partition", with_distance)
    assert prompt_ab.changed_paths(base, prompt_ab.requests(inputs, prompt_ab.PATHS)) == ["direct"]


def _tool(answer):
    return {
        "output": {"message": {"content": [{"toolUse": {"input": answer}}]}},
        "stopReason": "tool_use",
    }


def test_a_direct_answer_is_read_for_newest_only_refusals_and_firewall_refusals():
    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    case = inputs.questions[0]
    pinned = {
        "answerable": True,
        "sql": "SELECT SUM(t.amount) AS \"매출\" FROM shop.orders t WHERE t.load_dt = '2026-07-29'",
    }
    read = prompt_ab.read_answer("direct", case, _tool(pinned), inputs, "m")
    assert read["newest_only"] == 1 and read["firewall_refused"] == 0 and read["answered"] == 1
    unknown = {"answerable": True, "sql": "SELECT SUM(price) FROM shop.nothing"}
    read = prompt_ab.read_answer("direct", case, _tool(unknown), inputs, "m")
    assert read["firewall_refused"] == read["firewall_refused_final"] == 1
    assert read["detail"]["firewall_refusal"] and read["newest_only"] == 0
    refused = prompt_ab.read_answer(
        "direct", case, _tool({"answerable": False, "reason": "없음"}), inputs, "m"
    )
    assert refused["refused"] == 1
    assert (
        prompt_ab.read_answer(
            "direct", case, {"output": {"message": {"content": []}}}, inputs, "m"
        )["invalid"]
        == 1
    )


@pytest.mark.parametrize("axis", ["day", "total", "missing", None])
def test_direct_axis_metric_uses_production_cross_field_validation(axis):
    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    written = {
        "answerable": True,
        "sql": "SELECT CAST(load_dt AS DATE) AS day, SUM(amount) AS total "
        "FROM shop.orders GROUP BY 1",
        "time_axis": axis,
    }
    read = prompt_ab.read_answer("direct", inputs.questions[0], _tool(written), inputs, "m")
    invalid = axis not in (None, "day")
    assert read["axis_invalid"] == int(invalid)
    assert read["answered"] == int(not invalid)
    assert read["detail"]["choice_tables"] == ["shop.orders"]


def test_window_projection_requires_null_axis_in_the_model_gate():
    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    written = {
        "answerable": True,
        "sql": "SELECT CAST(load_dt AS DATE) AS day, SUM(amount) AS total, "
        "SUM(SUM(amount)) OVER (ORDER BY CAST(load_dt AS DATE)) AS running "
        "FROM shop.orders GROUP BY 1",
        "time_axis": "day",
    }
    read = prompt_ab.read_answer("direct", inputs.questions[0], _tool(written), inputs, "m")
    assert read["axis_invalid"] == 1 and read["answered"] == 0
    # With no axis, or ordering its rows itself, it asks for no window of the host's.
    for plain in ({"time_axis": None}, {"sql": written["sql"] + " ORDER BY day"}):
        read = prompt_ab.read_answer(
            "direct", inputs.questions[0], _tool(written | plain), inputs, "m"
        )
        assert read["axis_invalid"] == 0 and read["answered"] == 1


def _native_date_inputs():
    from dataclasses import replace

    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    table = inputs.snapshot.tables[0]
    changed = table.model_copy(
        update={
            "columns": [
                c.model_copy(update={"type": "date"}) if c.name == "load_dt" else c
                for c in table.columns
            ],
        }
    )
    return replace(
        inputs,
        snapshot=inputs.snapshot.model_copy(
            update={"tables": [changed, *inputs.snapshot.tables[1:]]}
        ),
    )


@pytest.mark.parametrize("axis", ["day", "total", "missing", None])
def test_sparql_axis_metric_checks_real_group_structure_before_translation(axis):
    from core.knowledge.rdf import column_property

    inputs = _native_date_inputs()
    day = column_property(inputs.snapshot, "shop.orders", "load_dt")
    amount = column_property(inputs.snapshot, "shop.orders", "amount")
    written = {
        "answerable": True,
        "sparql": f"SELECT ?day (SUM(?a) AS ?total) WHERE {{ ?r <{day}> ?day; "
        f"<{amount}> ?a }} GROUP BY ?day",
        "time_axis": axis,
    }
    read = prompt_ab.read_answer("sparql", inputs.questions[0], _tool(written), inputs, "m")
    invalid = axis not in (None, "day")
    assert read["axis_invalid"] == int(invalid)
    assert read["answered"] == int(not invalid)
    if axis is not None:
        assert "before Ontop" in read["detail"]["axis_validation_scope"]


def test_computed_sparql_group_is_invalid_only_when_it_claims_a_host_axis():
    from core.knowledge.rdf import column_property

    inputs = _native_date_inputs()
    day = column_property(inputs.snapshot, "shop.orders", "load_dt")
    query = (
        f"SELECT ?d (COUNT(?r) AS ?n) WHERE {{ ?r <{day}> ?raw . "
        "BIND(STR(?raw) AS ?d) } GROUP BY ?d"
    )
    written = {"answerable": True, "sparql": query, "time_axis": "d"}
    read = prompt_ab.read_answer("sparql", inputs.questions[0], _tool(written), inputs, "m")
    assert read["axis_invalid"] == 1 and read["answered"] == 0
    assert read["detail"]["axis_failure"] == "computed_group"
    read = prompt_ab.read_answer(
        "sparql", inputs.questions[0], _tool(written | {"time_axis": None}), inputs, "m"
    )
    assert read["axis_invalid"] == 0 and read["answered"] == 1


def test_parallel_sparql_axis_reads_share_the_production_parser_safely():
    from concurrent.futures import ThreadPoolExecutor

    from core.knowledge.rdf import column_property

    inputs = _native_date_inputs()
    day = column_property(inputs.snapshot, "shop.orders", "load_dt")
    written = {
        "answerable": True,
        "time_axis": "d",
        "sparql": f"SELECT ?d (COUNT(?r) AS ?n) WHERE {{ ?r <{day}> ?d }} GROUP BY ?d",
    }

    def read(_):
        return prompt_ab.read_answer("sparql", inputs.questions[0], _tool(written), inputs, "m")

    with ThreadPoolExecutor(4) as pool:
        found = list(pool.map(read, range(12)))
    assert all(r["answered"] == 1 and r["axis_invalid"] == r["unparsed"] == 0 for r in found)


def test_absent_or_null_axis_never_imports_new_validators_for_an_old_base(monkeypatch):
    import builtins
    from types import SimpleNamespace

    original = builtins.__import__

    def guarded(name, *args, **kwargs):
        if name in {"core.query.direct_order", "core.query.ontop_order"}:
            raise AssertionError("old base must not import a new axis validator")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded)
    for written in (SimpleNamespace(), SimpleNamespace(time_axis=None)):
        for path in ("direct", "sparql"):
            assert prompt_ab.axis_failure(path, written, None) == ""
    assert not prompt_ab.invalid_axis_type(SimpleNamespace(model_fields={}), {"time_axis": ["d"]})


@pytest.mark.parametrize("axis", [["day"], 7, {"name": "day"}, True])
@pytest.mark.parametrize("path", ["direct", "sparql"])
def test_malformed_axis_type_cannot_escape_zero_tolerance_through_schema_invalid(path, axis):
    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    written = {
        "answerable": True,
        "time_axis": axis,
        "sql": "SELECT SUM(amount) AS n FROM shop.orders",
        "sparql": "SELECT (COUNT(?r) AS ?n) WHERE { ?r ?p ?o }",
    }
    read = prompt_ab.read_answer(path, inputs.questions[0], _tool(written), inputs, "m")
    assert read["invalid"] == read["axis_invalid"] == 1
    assert read["answered"] == 0


def test_direct_axis_type_check_uses_the_same_decoding_as_the_writer():
    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    written = {
        "answerable": True,
        "time_axis": '["day"]',
        "sql": "SELECT SUM(amount) AS n FROM shop.orders",
    }
    read = prompt_ab.read_answer("direct", inputs.questions[0], _tool(written), inputs, "m")
    assert read["invalid"] == read["axis_invalid"] == 1


def test_axis_invalid_is_a_bad_metric_for_both_writer_paths():
    for path in ("direct", "sparql"):
        assert "axis_invalid" in prompt_ab.BAD[path]
        bad, reasons = prompt_ab.verdict(
            {path: {"runs": 3, "base": {"axis_invalid": 0}, "candidate": {"axis_invalid": 2}}}
        )
        assert bad and any("axis_invalid" in reason for reason in reasons)
        bad, reasons = prompt_ab.verdict(
            {path: {"runs": 66, "base": {"axis_invalid": 1}, "candidate": {"axis_invalid": 1}}}
        )
        assert bad and any("required 0" in reason for reason in reasons)


def test_display_agrees_with_zero_tolerance_axis_verdict(capsys):
    measured = {
        "direct": {
            "runs": 66,
            "base": {"axis_invalid": 1},
            "candidate": {"axis_invalid": 1},
            "by_case": {"synthetic": {"axis_invalid": [1, 1]}},
        }
    }
    assert prompt_ab.verdict(measured)[0]
    prompt_ab.show(measured, prompt_ab.SHARE)
    output = capsys.readouterr().out
    assert any(
        "axis_invalid" in line and "WORSE (required 0)" in line for line in output.splitlines()
    )
    assert "synthetic: 1 -> 1" in output


def test_an_intent_answer_is_read_for_its_compile_errors_and_its_choice_of_measure():
    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    case = inputs.questions[0]
    metric = {
        "answerable": True,
        "measures": [{"metric": "shop.orders.revenue", "label": "매출"}],
        "period": {"start": "2026-07-01", "end": "2026-07-31"},
    }
    read = prompt_ab.read_answer("intent", case, _tool(metric), inputs, "m")
    assert read["compile_error"] == 0 and read["metric_measures"] == 1
    raw = {
        "answerable": True,
        "measures": [
            {"table": "shop.orders", "aggregation": "sum", "column": "nothing", "label": "x"}
        ],
    }
    read = prompt_ab.read_answer("intent", case, _tool(raw), inputs, "m")
    assert read["compile_error"] == 1 and read["raw_measures"] == 1
    assert (
        prompt_ab.read_answer("intent", case, _tool({"measures": 3}), inputs, "m")["invalid"] == 1
    )


def test_an_intent_answer_only_the_plan_answers_is_compiled_by_the_plan_never_refused():
    """A spec carrying a plan-only construct (query/plan_only.py) is refused by phase 1 by
    design: read as compiling where the answer path compiles it, the plan."""
    from core.knowledge.model import CodeSet

    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    stores = CodeSet(
        id="shop.store_codes#store_cd=*",
        name="직영점",
        table="shop.store_codes",
        code_column="store_cd",
        key=[],
        codes=["S1", "S2"],
        columns=["shop.orders.store_cd"],
    )
    inputs.snapshot = inputs.snapshot.model_copy(update={"code_sets": [stores]})
    kept = {
        "answerable": True,
        "measures": [{"metric": "shop.orders.revenue", "label": "매출"}],
        "filters": [
            {"table": "shop.orders", "column": "store_cd", "op": "in", "code_set": stores.id}
        ],
        "period": {"start": "2026-07-01", "end": "2026-07-31"},
    }
    read = prompt_ab.read_answer("intent", inputs.questions[0], _tool(kept), inputs, "m")
    assert read["compile_error"] == 0, read["detail"].get("compile_error")
    assert read["detail"]["plan_only"] == "code_set"


def test_an_intent_answer_that_also_asks_back_is_a_compile_error_never_an_answer():
    # The compiler refuses a spec answerable and asking back at once (a contradiction):
    # counted there, not also as answered nor as a choice of figures, which read so
    # inflated the answered and moved the choices of every comparison it was in.
    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    case = inputs.questions[0]
    both = {
        "answerable": True,
        "measures": [{"metric": "shop.orders.revenue", "label": "매출"}],
        "clarify": {"kind": "choice", "term": "매장", "question": "어느 매장인가요?"},
    }
    read = prompt_ab.read_answer("intent", case, _tool(both), inputs, "m")
    assert (read["compile_error"], read["answered"], read["asked"]) == (1, 0, 0)
    assert read["detail"]["contradictory"] and "choice" not in read["detail"]
    assert read["metric_measures"] == 0


def test_a_review_doubting_a_right_answer_or_passing_a_wrong_one_is_counted():
    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    right = next(r for r in inputs.reviews if r["answers"])
    wrong = next(r for r in inputs.reviews if not r["answers"])
    doubt = _tool({"answers": False, "problem": "기간이 다르다"})
    passes = _tool({"answers": True})
    assert prompt_ab.read_answer("review", right, doubt, inputs, "m")["doubted"] == 1
    assert prompt_ab.read_answer("review", right, passes, inputs, "m")["doubted"] == 0
    assert prompt_ab.read_answer("review", wrong, passes, inputs, "m")["missed"] == 1
    assert prompt_ab.read_answer("review", wrong, doubt, inputs, "m")["missed"] == 0


def test_the_fixture_s_rank_ranges_are_read_by_the_ranks_they_keep_right_and_wrong():
    """Ranks 2-4, 3-5 and 6-10 asked, each answered right and with the last rank read as
    the rows shown: the reader is given the ranks kept, never n and the offset."""
    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    ranked = {r["id"]: r for r in inputs.reviews if r["id"].startswith("rank_")}
    assert len(ranked) == 6
    read = {i: prompt_ab._review_read(r, inputs) for i, r in ranked.items()}
    assert read["rank_3_5_right"]["shown"] == "매출 높은 순 3~5위"
    assert read["rank_3_5_wrong"]["shown"] == "매출 높은 순 3~7위"
    assert read["rank_6_10_wrong"]["shown"] == "매출 높은 순 6~15위"
    assert not any("top" in r or "offset" in r for r in read.values())
    assert all(len(r["rows"]) == r["spec"]["top"]["n"] for r in ranked.values())


def test_a_local_run_s_answers_replace_the_fixture_s_for_the_review_path(tmp_path):
    """--reviews: the workers read the answers given, with the snapshot given; without it,
    the fixture's; the questions stay the fixture's unless --cases gives others."""
    import argparse

    snapshot, reviews = tmp_path / "s.json", tmp_path / "r.json"
    args = argparse.Namespace(
        snapshot=str(snapshot), reviews=str(reviews), cases=None, limit=None, today=None, model="m"
    )
    common = prompt_ab.worker_inputs(args)
    assert common[common.index("--cases") + 1] == str(reviews.resolve())
    assert common[common.index("--snapshot") + 1] == str(snapshot.resolve())
    assert "--questions" not in common
    plain = prompt_ab.worker_inputs(argparse.Namespace(**{**vars(args), "reviews": None}))
    assert plain[plain.index("--cases") + 1] == str(prompt_ab.FIXTURE_CASES)


def test_role_changes_are_runs_whose_roles_differ_from_the_bases_most_common_ones():
    base = [{"case": "t", "roles": "event|a:time"}] * 2 + [{"case": "t", "roles": "event|a:code"}]
    candidate = [{"case": "t", "roles": "snapshot|a:time"}] * 3
    assert prompt_ab.role_changes(base, candidate) == (1, 3)


def test_the_tables_a_gold_sql_reads_are_the_expected_choice():
    sql = (
        "SELECT o.channel, COUNT(DISTINCT o.customer_id) FROM shop.orders o "
        "JOIN shop.customers c ON c.customer_id = o.customer_id GROUP BY 1"
    )
    assert prompt_ab.tables_read(sql) == ["shop.customers", "shop.orders"]
    assert prompt_ab.tables_read("not sql at all (") == []


def _run(case, choice, tables):
    return {"case": case, "detail": {"choice": choice, "choice_tables": tables}}


def test_a_choice_moved_away_from_the_gold_s_tables_is_bad_and_toward_it_an_improvement():
    """The incident: two metrics of one label, on the events and on a daily snapshot;
    the candidate moves to the snapshot's, which the gold does not read."""
    events = (["metric shop.orders.payers"], ["shop.orders"])
    daily = (["metric shop.daily.payers"], ["shop.daily"])
    base = [_run("payers", *events) for _ in range(3)] + [_run("other", *daily) for _ in range(3)]
    cand = [_run("payers", *daily) for _ in range(3)] + [_run("other", *events) for _ in range(3)]
    expected = {"payers": ["shop.orders"], "other": ["shop.orders"]}
    found = prompt_ab.choices(base, cand, expected)
    assert (found["moved"], found["away"], found["toward"]) == (6, 3, 3)
    assert found["away_questions"] == ["payers"]
    bad, reasons = prompt_ab.verdict(
        {"intent": {"runs": 6, "base": {}, "candidate": {}, "choice": found}}
    )
    assert bad and any("away from the gold" in r for r in reasons)


def test_without_a_gold_more_than_one_question_moving_is_worse_and_one_is_not():
    a, b = (["metric x"], ["t.a"]), (["metric y"], ["t.b"])
    base = [_run(q, *a) for q in ("q1", "q2", "q3") for _ in range(3)]
    one = [_run("q1", *b) for _ in range(3)] + [_run(q, *a) for q in ("q2", "q3") for _ in range(3)]
    two = [_run(q, *b) for q in ("q1", "q2") for _ in range(3)] + [_run("q3", *a) for _ in range(3)]
    found = prompt_ab.choices(base, one, {})
    assert found["moved_questions"] == ["q1"]
    assert not prompt_ab.verdict(
        {"direct": {"runs": 9, "base": {}, "candidate": {}, "choice": found}}
    )[0]
    found = prompt_ab.choices(base, two, {})
    assert prompt_ab.verdict({"direct": {"runs": 9, "base": {}, "candidate": {}, "choice": found}})[
        0
    ]


def test_an_intent_answer_s_choice_is_its_figures_their_time_and_their_tables():
    from core.query.spec import QuerySpec

    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [{"metric": "shop.orders.revenue", "label": "매출"}],
            "dimensions": [
                {"table": "shop.orders", "column": "ordered_at", "time_grain": "day", "label": "일"}
            ],
            "period": {
                "start": "2026-07-01",
                "end": "2026-07-31",
                "column": {"table": "shop.orders", "column": "ordered_at"},
            },
        }
    )
    choice, tables = prompt_ab.intent_choice(spec)
    assert choice == ["metric shop.orders.revenue", "time shop.orders.ordered_at"]
    assert tables == ["shop.orders"]


def test_two_evaluations_choices_are_compared_as_the_prompt_ab_compares_answers():
    def case(spec_metric: str):
        return {
            "id": "payers",
            "gold_sql": "SELECT count(DISTINCT customer_id) FROM shop.orders",
            "spec": {"answerable": True, "measures": [{"metric": spec_metric, "label": "x"}]},
        }

    before = [{"cases": [case("shop.orders.payers")]} for _ in range(3)]
    after = [{"cases": [case("shop.daily.payers")]} for _ in range(3)]
    found = prompt_ab.report_choices(before, after)
    assert (found["moved"], found["away"]) == (3, 3)


def test_a_change_to_the_whole_catalog_is_asked_on_every_question_with_a_larger_budget():
    assert prompt_ab.budget(False, None, None, local=True) == (12, 180)
    assert prompt_ab.budget(False, None, None, local=False) == (None, 180)
    assert prompt_ab.budget(True, None, None, local=True) == (None, 600)
    assert prompt_ab.budget(True, 20, 300, local=True) == (20, 300)


def test_two_evaluations_sparql_choices_are_the_tables_it_reads_judged_by_the_gold():
    def case(table: str, prop: str):
        sparql = (
            f"SELECT (COUNT(?r) AS ?n) WHERE {{ ?r a <urn:knoria:p:table/shop__{table}> ;"
            f" <urn:knoria:p:column/shop__{table}/{prop}> ?v }}"
        )
        gold = "SELECT count(*) FROM shop.orders"
        return {"id": "q", "gold_sql": gold, "ontop": {"sparql": sparql}}

    before = [{"cases": [case("orders", "channel")]} for _ in range(3)]
    # Another property of the same table: no move.
    same = [{"cases": [case("orders", "region")]} for _ in range(3)]
    assert prompt_ab.report_choices(before, same, "sparql")["moved"] == 0
    moved = [{"cases": [case("daily", "n")]} for _ in range(3)]
    found = prompt_ab.report_choices(before, moved, "sparql")
    assert found["away_questions"] == ["q"]


def test_sparql_is_parsed_one_at_a_time_so_worker_threads_do_not_fail_it():
    from concurrent.futures import ThreadPoolExecutor

    from rdflib.plugins.sparql import prepareQuery

    query = "SELECT ?s WHERE { ?s <http://k/p> ?o . FILTER(?o > 1) }"

    def parse(_):
        with prompt_ab._SPARQL_PARSE:
            prepareQuery(query)
        return True

    with ThreadPoolExecutor(6) as pool:
        assert all(pool.map(parse, range(60)))


def test_a_moved_choice_whose_answer_matched_the_gold_is_not_away_from_it():
    def case(table: str, matched: bool):
        sparql = f"SELECT ?r WHERE {{ ?r a <urn:knoria:p:table/shop__{table}> }}"
        return {
            "id": "q",
            "gold_sql": "SELECT count(*) FROM shop.orders",
            "ontop": {"sparql": sparql, "match": matched},
        }

    before = [{"cases": [case("orders", False)]} for _ in range(3)]
    after = [{"cases": [case("order_lines", True)]} for _ in range(3)]
    found = prompt_ab.report_choices(before, after, "sparql")
    assert (found["away"], found["away_questions"]) == (0, [])
    # Not silent: counted, and the case shown.
    assert found["moved_matched"] == 3 and found["by_case"]["q"]["matched"] == 3


def test_the_reports_comparison_prints_moves_that_matched_the_gold(tmp_path, capsys, monkeypatch):
    def report(table: str, matched: bool) -> str:
        sparql = f"SELECT ?r WHERE {{ ?r a <urn:knoria:p:table/shop__{table}> }}"
        case = {
            "id": "q",
            "gold_sql": "SELECT 1 FROM shop.orders",
            "ontop": {"sparql": sparql, "match": matched},
        }
        path = tmp_path / f"{table}.json"
        path.write_text(json.dumps({"cases": [case]}))
        return str(path)

    before, after = report("orders", False), report("order_lines", True)
    monkeypatch.setattr(sys, "argv", ["prompt_ab.py", "--reports", before, after])
    assert prompt_ab.main() == 0
    printed = capsys.readouterr().out
    assert "moved, matched gold: 1" in printed
    assert "q: 0 away, 0 toward, 1 moved and matched gold" in printed


def test_a_run_that_reaches_its_cost_ceiling_stops_saying_so_not_as_bad_answers(monkeypatch):
    """The ceiling is in code (model_budget.Budgeted): a call that would pass it is not
    made, and the run says the ceiling stopped it, with no answer counted as invalid."""

    class Model:
        calls = 0

        def converse(self, **request):
            Model.calls += 1
            raise AssertionError("asked past the ceiling")

    monkeypatch.setattr(prompt_ab, "_client", lambda workers: Model())
    inputs = prompt_ab.load_inputs(
        prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES, None, 2, None
    )

    runs, spent = prompt_ab.measure(inputs, ["intent"], 1, "m", 1, max_usd=0.0001)

    assert Model.calls == 0 and spent == 0
    assert runs and all(r.get("unasked") for r in runs)
    assert not any(r.get("invalid") for r in runs)


def test_a_run_its_ceiling_stopped_keeps_its_answers_and_spend_as_partial_with_no_verdict():
    """What a stopped run paid for is kept, marked partial: no verdict, no digests (it
    never stands for a measurement of the requests)."""
    report = {"head": "h1", "base": "h0", "digests": {"sparql": "s1"}, "paths": ["sparql"]}
    runs = {
        "base": {"runs": [{"case": "q", "run": 0}], "spent": 1.2},
        "candidate": {"runs": [{"case": "q", "run": 0}, {"unasked": True}], "spent": 1.3},
    }
    kept = prompt_ab.partial(report, runs, 1, 2)
    assert (kept["verdict"], kept["partial"], kept["unasked"]) == ("partial", True, 1)
    assert "digests" not in kept and kept["head"] == "h1"
    assert kept["spent"] == {"base": 1.2, "candidate": 1.3}
    assert kept["answers"]["candidate"][1] == {"unasked": True}


def test_what_a_measurement_spent_is_counted_from_each_answer_s_usage(monkeypatch):
    usage = {"inputTokens": 1000, "cacheWriteInputTokens": 2000, "outputTokens": 100}
    answer = _tool({"answerable": False, "reason": "모름"}) | {"usage": usage}
    monkeypatch.setattr(
        prompt_ab, "_client", lambda workers: type("M", (), {"converse": lambda *_, **__: answer})()
    )
    inputs = prompt_ab.load_inputs(
        prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES, None, 2, None
    )
    sonnet = "global.anthropic.claude-sonnet-5-5"
    runs, spent = prompt_ab.measure(inputs, ["intent"], 1, sonnet, 1, max_usd=5)
    assert len(runs) == 2
    # Two answers, each 1000 input, 2000 written to the cache and 100 output tokens, at
    # the model's price.
    price = price_of(sonnet)
    assert price is not None
    each = 1000 * price.input + 2000 * price.write + 100 * price.output
    assert spent == pytest.approx(2 * each / 1_000_000)


def test_a_model_without_a_price_is_not_measured(monkeypatch):
    called = []
    monkeypatch.setattr(
        prompt_ab,
        "_client",
        lambda workers: type("M", (), {"converse": lambda *_, **__: called.append(1)})(),
    )
    inputs = prompt_ab.load_inputs(
        prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES, None, 2, None
    )
    _, spent = prompt_ab.measure(inputs, ["intent"], 1, "m", 1, max_usd=5)
    assert (called, spent) == ([], 0)


def test_an_intent_answer_split_in_parts_is_counted_as_a_split_not_a_refusal():
    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    case = inputs.questions[0]
    split = {"answerable": False, "reason": "두 계산", "parts": ["7월 매출", "매장별 주문 건수"]}
    read = prompt_ab.read_answer("intent", case, _tool(split), inputs, "m")
    assert (read["split"], read["refused"]) == (1, 0)
    one = prompt_ab.read_answer(
        "intent", case, _tool({"answerable": False, "reason": "없음"}), inputs, "m"
    )
    assert (one["split"], one["refused"]) == (0, 1)


def test_the_intent_request_measured_is_the_one_the_answer_path_sends():
    """prompt-ab's intent request and the answer path's (its spec engine's) are the same
    bytes for one question and knowledge: the A/B measures what users get (two texts of one
    question would show a gap that looks like drift)."""
    from core.query.engines import ModelSpecEngine, SpecRequest

    fixture = Path(__file__).parent / "fixtures" / "prompt_ab"
    inputs = prompt_ab.load_inputs(fixture / "snapshot.json", fixture / "cases.json")
    case = inputs.questions[0]
    measured = prompt_ab.request("intent", case, inputs)
    sent = prompt_ab.Recorder()
    # The recorder answers with nothing: the request is what is compared.
    with contextlib.suppress(Exception):
        ModelSpecEngine(sent, "prompt-ab").author(
            SpecRequest(case["question"], inputs.snapshot, inputs.today)
        )
    assert sent.calls, "the answer path sent no request"
    assert json.dumps(measured, sort_keys=True, default=str) == json.dumps(
        sent.calls[0], sort_keys=True, default=str
    )


def test_prompt_ab_asks_the_sparql_path_byte_for_byte_as_an_answer_asks_it():
    """What prompt-ab measures is the request a question's Ontop path sends: the same
    bytes for the same question and knowledge, so a measurement is never of another."""
    import contextlib

    from application.questions.paths import sparql_path

    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    for case in inputs.cases("sparql")[:3]:
        measured = prompt_ab.request("sparql", case, inputs)
        recorder = prompt_ab.Recorder()
        run = sparql_path(
            project_id="p",
            client=recorder,
            model_id="prompt-ab",
            today=inputs.today,
            translate=lambda *_: {"error": "not run"},
            run_sql=lambda _: None,
        )
        with contextlib.suppress(Exception):
            run(case["question"], inputs.snapshot)
        assert recorder.calls, case["id"]
        assert json.dumps(recorder.calls[0], sort_keys=True, ensure_ascii=False) == json.dumps(
            measured, sort_keys=True, ensure_ascii=False
        )


def test_a_sparql_answer_sent_back_for_its_values_or_said_answerable_with_none_is_bad():
    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    case = inputs.cases("sparql")[0]
    empty = prompt_ab.read_answer(
        "sparql", case, _tool({"answerable": True, "sparql": ""}), inputs, "m"
    )
    assert empty["empty"] == 1 and not empty.get("unparsed")
    assert "empty" in prompt_ab.BAD["sparql"] and "mismatched" in prompt_ab.BAD["sparql"]


@pytest.mark.parametrize(
    ("sql", "expanding"),
    [
        # A window summing from the partition's first row: ordered (its default frame), or
        # framed from UNBOUNDED PRECEDING.
        ("SELECT m, SUM(s) OVER (ORDER BY m) FROM t", True),
        ("SELECT m, SUM(s) OVER (ORDER BY m ROWS UNBOUNDED PRECEDING) FROM t", True),
        (
            "SELECT m, COUNT(*) OVER (ORDER BY m ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT"
            " ROW) FROM t",
            True,
        ),
        # Each row's total over the rows up to it: a correlated subquery, a self-join.
        (
            "SELECT a.m, SUM(a.s), (SELECT SUM(b.s) FROM t b WHERE b.m <= a.m) FROM t a"
            " GROUP BY a.m",
            True,
        ),
        ("SELECT a.m, SUM(b.s) FROM t a JOIN t b ON b.m <= a.m GROUP BY a.m", True),
        # Per bucket alone, a window over the whole partition, a range of literals.
        ("SELECT m, SUM(s) FROM t GROUP BY m", False),
        ("SELECT m, SUM(s) OVER (PARTITION BY g) FROM t", False),
        (
            "SELECT m, SUM(s) OVER (ORDER BY m ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED"
            " FOLLOWING) FROM t",
            False,
        ),
        ("SELECT SUM(s) FROM t WHERE d <= DATE '2026-07-31'", False),
    ],
)
def test_a_total_to_date_is_an_aggregate_over_an_expanding_range(sql, expanding):
    assert prompt_ab.expanding_sql(sql) is expanding


MONTH = "<urn:x:column/shop__orders/order_day>"
AMOUNT = "<urn:x:column/shop__orders/amount>"
PER_MONTH = (
    f"SELECT ?m (SUM(?a) AS ?s) WHERE {{ ?r {MONTH} ?d . ?r {AMOUNT} ?a ."
    " BIND(SUBSTR(STR(?d), 1, 7) AS ?m) } GROUP BY ?m"
)
TO_DATE = (
    f"SELECT ?m (SUM(?c) AS ?cum) WHERE {{ {{ SELECT DISTINCT ?m WHERE {{ ?r {MONTH} ?d ."
    f" BIND(SUBSTR(STR(?d), 1, 7) AS ?m) }} }} {{ SELECT ?m2 (SUM(?a) AS ?c) WHERE {{"
    f" ?r2 {MONTH} ?d2 . ?r2 {AMOUNT} ?a . BIND(SUBSTR(STR(?d2), 1, 7) AS ?m2) }}"
    " GROUP BY ?m2 } FILTER(?m2 <= ?m) } GROUP BY ?m"
)


def test_a_sparql_total_to_date_is_a_sum_joined_on_an_ordered_comparison():
    assert prompt_ab.expanding_sparql(TO_DATE)
    assert not prompt_ab.expanding_sparql(PER_MONTH)
    assert not prompt_ab.expanding_sparql("SELECT nothing")


def test_a_question_asking_a_total_to_date_answered_without_one_is_bad():
    """A running total the query leaves out, a figure placeholder in its place, is a worse
    answer the other counts do not see (rev_running: first answers summing each month
    alone)."""
    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    running = next(c for c in inputs.questions if c["id"] == "running_month")
    other = next(c for c in inputs.questions if c["id"] == "by_month")
    monthly = "SELECT m, SUM(amount) FROM shop.orders GROUP BY m"
    windowed = "SELECT m, SUM(SUM(amount)) OVER (ORDER BY m) FROM shop.orders GROUP BY m"

    def direct(case, sql):
        answer = _tool({"answerable": True, "sql": sql})
        return prompt_ab.read_answer("direct", case, answer, inputs, "m")["cumulative_dropped"]

    def sparql(case, query):
        answer = _tool({"answerable": True, "sparql": query})
        return prompt_ab.read_answer("sparql", case, answer, inputs, "m")["cumulative_dropped"]

    assert (direct(running, monthly), direct(running, windowed), direct(other, monthly)) == (
        1,
        0,
        0,
    )
    assert (sparql(running, PER_MONTH), sparql(running, TO_DATE), sparql(other, PER_MONTH)) == (
        1,
        0,
        0,
    )
    assert all("cumulative_dropped" in prompt_ab.BAD[p] for p in ("direct", "sparql"))


class _Answers:
    """A model client answering each request with the next of `answers`, keeping them."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        return _tool(self.answers.pop(0))


def test_a_refused_direct_sql_is_written_again_once_and_the_gate_reads_the_second():
    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    case = inputs.questions[0]
    bad = {"answerable": True, "sql": "SELECT SUM(price) FROM shop.orders"}
    good = {"answerable": True, "sql": "SELECT SUM(amount) FROM shop.orders"}
    first = prompt_ab.read_answer("direct", case, _tool(bad), inputs, "m")
    client = _Answers(good)
    read = prompt_ab.rewritten(case, first, client, "m", inputs)
    assert read["firewall_refused"] == 1 and read["firewall_refused_final"] == 0
    assert read["detail"]["rewrite_sql"] == good["sql"]
    # Refused again: the person sees the refusal.
    read = prompt_ab.rewritten(case, first, _Answers(bad), "m", inputs)
    assert read["firewall_refused_final"] == 1
    assert "firewall_refused_final" in prompt_ab.BAD["direct"]
    assert "firewall_refused" in prompt_ab.INFO["direct"]


def test_sql_rewrite_cannot_hide_an_invalid_axis_in_the_second_response():
    import hashlib

    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    case = inputs.questions[0]
    first = prompt_ab.read_answer(
        "direct",
        case,
        _tool({"answerable": True, "sql": "SELECT SUM(price) FROM shop.orders"}),
        inputs,
        "m",
    )
    bad_axis = {
        "answerable": True,
        "time_axis": "total",
        "sql": "SELECT CAST(load_dt AS DATE) AS d, SUM(amount) AS total "
        "FROM shop.orders GROUP BY 1",
    }
    found = prompt_ab.rewritten(case, first, _Answers(bad_axis), "m", inputs)
    assert found["axis_invalid"] == found["firewall_refused_final"] == 1
    assert found["answered"] == 0
    assert found["detail"]["rewrite_axis_invalid"] == 1
    saved = found["rewrite_model_response"]
    assert prompt_ab._tool_input(saved) == bad_axis
    assert (
        found["rewrite_model_response_sha256"]
        == hashlib.sha256(
            json.dumps(saved, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
    )


def test_the_rewrite_request_is_the_one_the_product_sends():
    """direct.answer_directly's second request, after a refusal, against prompt-ab's: the
    same messages, the refusal said in the same words."""
    from core.query import direct
    from core.query.firewall import Refused

    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    case = inputs.questions[0]
    bad = {"answerable": True, "sql": "SELECT SUM(price) FROM shop.orders"}
    client = _Answers(bad, {"answerable": False, "reason": "없음"})

    def run_sql(table, sql):
        raise Refused(prompt_ab.firewall_refusal(sql, inputs.snapshot))

    direct.answer_directly(
        case["question"], inputs.snapshot, client=client, model_id="m", run_sql=run_sql,
        today=inputs.today,
    )  # fmt: skip
    sent = prompt_ab.rewrite_request(
        case, inputs, bad["sql"], prompt_ab.firewall_refusal(bad["sql"], inputs.snapshot)
    )
    assert client.calls[1]["messages"] == sent["messages"]


def test_an_intent_answer_only_the_plan_answers_is_compiled_by_the_plan_not_refused():
    """Phase 1 refuses a plan-only construct by its key, by design: the A/B compiles it
    as an answer would, so a right reading is never counted a compile error."""
    sys.path.insert(0, str(Path(__file__).parents[2] / "packages/core/tests"))
    try:
        from test_plan_entered import churned, spec
    finally:
        sys.path.pop(0)
    from core.query.plan_only import plan_only

    # The A/B compiles by the plan what the registry calls plan-only (the test above).
    assert plan_only(spec(churned("entries"))) == "entered"
    assert plan_only(spec(churned("holders"))) is None


def test_each_path_s_prefix_is_written_once_its_first_call_alone_then_the_rest_fanned_out(
    monkeypatch,
):
    """A cache is written by a call no earlier call of its prefix has finished before:
    fanned out cold, every worker's first call writes it again (a run paying twice). The
    first call of each path is made alone, so each prefix is written once."""
    import threading
    import time

    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    written: dict[str, int] = {}
    done: set[str] = set()
    lock = threading.Lock()

    class Cache:
        def converse(self, **request):
            prefix = json.dumps([request.get("system"), request.get("toolConfig")], sort_keys=True)
            with lock:
                cold = prefix not in done
                if cold:
                    written[prefix] = written.get(prefix, 0) + 1
            time.sleep(0.02)
            with lock:
                done.add(prefix)
            return {"output": {"message": {"content": []}}, "usage": {}, "stopReason": "end_turn"}

    monkeypatch.setattr(prompt_ab, "_client", lambda workers: Cache())
    answers, _ = prompt_ab.measure(inputs, ["direct", "sparql"], 2, "m", 6)
    assert len(answers) == 2 * (len(inputs.cases("direct")) + len(inputs.cases("sparql")))
    assert all(answers)
    assert sorted(written.values()) == [1, 1]


@pytest.mark.parametrize(
    ("sql", "by_time"),
    [
        ("SELECT t.load_dt, SUM(t.amount) FROM shop.orders t GROUP BY t.load_dt", True),
        ("SELECT SUBSTR(t.order_dtm, 1, 7), SUM(t.amount) FROM shop.orders t GROUP BY 1", True),
        # Traced through the CTE that makes the day.
        (
            "WITH d AS (SELECT SUBSTR(order_dtm, 1, 10) AS day, amount FROM shop.orders)"
            " SELECT day, SUM(amount) FROM d GROUP BY day",
            True,
        ),
        ("SELECT COUNT(DISTINCT t.customer_id) FROM shop.orders t", False),
        ("SELECT t.channel_cd, SUM(t.amount) FROM shop.orders t GROUP BY 1", False),
        # A split into named parts by a day is not a grain.
        (
            "SELECT CASE WHEN t.load_dt < '2026-07-15' THEN 'before' ELSE 'after' END,"
            " SUM(t.amount) FROM shop.orders t GROUP BY 1",
            False,
        ),
        ("not sql", None),
    ],
)
def test_a_gold_is_broken_down_over_time_when_a_group_of_its_answer_is_a_time(sql, by_time):
    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    assert prompt_ab.gold_by_time(sql, inputs.snapshot) is by_time


def test_an_intent_answer_s_time_breakdown_is_judged_by_the_gold_s_shape_not_its_words():
    """Two figures over last week read as a figure per day: 7 rows for the gold's 1.
    Judged by the gold's shape: a breakdown phrased outside the rule's examples is still
    one, and a question with no gold is not judged."""
    inputs = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    cases = {c["id"]: c for c in inputs.questions}
    daily = {
        "answerable": True,
        "measures": [
            {"table": "shop.orders", "aggregation": "sum", "column": "amount", "label": "매출"}
        ],
        "dimensions": [
            {"table": "shop.orders", "column": "load_dt", "time_grain": "day", "label": "일"}
        ],
        "period": {"start": "2026-07-01", "end": "2026-07-31"},
    }
    whole = {**daily, "dimensions": []}

    def read(case_id, spec):
        found = prompt_ab.read_answer("intent", cases[case_id], _tool(spec), inputs, "m")
        return found["time_unasked"], found["time_dropped"], found["time_unjudged"]

    assert read("period_only_week", daily) == (1, 0, 0)
    assert read("period_only_week", whole) == (0, 0, 0)
    assert read("each_day_unlisted", whole) == (0, 1, 0)
    assert read("date_by_date_en", daily) == (0, 0, 0)
    assert read("total_month", daily) == (0, 0, 1)
    assert {"time_unasked", "time_dropped"} <= set(prompt_ab.BAD["intent"])


def test_a_report_outside_this_tree_is_named_whole_not_refused(tmp_path):
    """The reports sit in the git common dir: from a worktree other than the main one,
    outside it. Naming one from the tree raised and lost the run's last lines."""
    assert prompt_ab.shown(prompt_ab.ROOT / "a" / "b.json") == "a/b.json"
    assert prompt_ab.shown(tmp_path / "r.json") == str(tmp_path / "r.json")


def test_detect_only_reports_unmeasured_agent_changes_without_claiming_coverage(
    monkeypatch, capsys
):
    changed = ["packages/adapters/models/agent_streaming.py"]
    monkeypatch.setattr(sys, "argv", ["prompt_ab.py", "--detect-only"])
    monkeypatch.setattr(prompt_ab, "git", lambda *_args, **_kwargs: "base")
    monkeypatch.setattr(prompt_ab, "detect", lambda _base: {})
    monkeypatch.setattr(prompt_ab, "agent_source_changes", lambda _base: changed)
    monkeypatch.setattr(prompt_ab, "_client", lambda *_: pytest.fail("no model call allowed"))
    assert prompt_ab.main() == 0
    output = capsys.readouterr().out
    assert "requests changed: none (measured paths only)" in output
    assert "ADVISORY" in output and changed[0] in output
    assert "begin_answer/stream_compose" in output
    assert "not evaluated" in output


def test_report_keeps_agent_source_changes_separate_from_measured_paths(
    monkeypatch, capsys, tmp_path
):
    changed = ["packages/application/questions/agent_loop.py"]
    captured = []
    monkeypatch.setattr(sys, "argv", ["prompt_ab.py"])
    monkeypatch.setattr(prompt_ab, "git", lambda *_args, **_kwargs: "base")
    monkeypatch.setattr(prompt_ab, "agent_source_changes", lambda _base: changed)
    monkeypatch.setattr(prompt_ab, "core_of", lambda *_args: tmp_path)

    def requests_only(sides, mode, *_args):
        assert mode == "requests", "agent changes must not trigger unrelated paid A/B calls"
        return {
            side.name: {"requests": {path: [] for path in prompt_ab.PATHS}, "core": "core"}
            for side in sides
        }

    monkeypatch.setattr(prompt_ab, "run_sides", requests_only)
    monkeypatch.setattr(prompt_ab, "write", lambda report: captured.append(report))
    assert prompt_ab.main() == 0
    [report] = captured
    assert report["compared"] == list(prompt_ab.PATHS)
    assert report["unmeasured_changes"] == {"agent_chat": changed}
    assert report["calls"] == 0 and report["paths"] == []
    assert "no measured prompt changed" in capsys.readouterr().out
