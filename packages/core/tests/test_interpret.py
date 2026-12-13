from core.analysis.interpret import (
    ColumnMeaning,
    Filter,
    Metric,
    TableInterpretation,
    check,
    evidence,
    interpret,
    tool_spec,
)
from core.analysis.profile import ColumnProfile, TableProfile, ValueCount
from core.sources.catalog import Column, Table

TABLE = Table(
    database="dw",
    name="sales",
    columns=[
        Column(name="guid", type="string"),
        Column(name="payment_amount", type="decimal(18,2)"),
        Column(name="payment_time", type="string"),
        Column(name="excl_user_yn", type="string"),
        Column(name="memo", type="string"),
    ],
)
PROFILE = TableProfile(
    database="dw",
    table="sales",
    status="profiled",
    columns=[
        ColumnProfile(
            name="payment_time",
            type="string",
            non_null=2,
            distinct=2,
            values_complete=False,
            values=[ValueCount(value="2026-09-01 10:00:00", count=1)],
        ),
        ColumnProfile(
            name="excl_user_yn",
            type="string",
            non_null=2,
            distinct=2,
            values_complete=True,
            values=[ValueCount(value="Y", count=1), ValueCount(value="N", count=1)],
        ),
        ColumnProfile(
            name="memo",
            type="string",
            non_null=1,
            distinct=1,
            values_complete=True,
            values=[ValueCount(value="hello", count=1)],
        ),
    ],
)


def test_nonempty_json_objects_are_visible_when_no_whole_value_fit_the_scalar_profile():
    from core.analysis.json_text import json_fields
    from core.analysis.profile import MAX_VALUE_LENGTH

    value = '{"session":{"duration":5},"note":"' + "x" * MAX_VALUE_LENGTH + '"}'
    memo = ColumnProfile(
        name="memo",
        type="string",
        non_null=0,
        distinct=0,
        values_complete=True,
        values=[],
        json_fields=json_fields(2, 2, [value, value]),
    )
    sample = PROFILE.model_copy(update={"columns": [memo]})
    [column] = [c for c in evidence(TABLE, sample, [], {})["columns"] if c["name"] == "memo"]
    facts = column["profile"]
    assert facts["short_values"]["non_null"] == 0
    assert facts["values_up_to_characters"] == MAX_VALUE_LENGTH
    assert "nonempty_text_rows" not in facts["json_sample"]  # Older saved profile.
    assert facts["json_sample"]["full_values_limit"] == 40
    assert {"path": "session.duration", "kind": "number", "objects_seen": 2} in (
        facts["observed_json_fields"]
    )
    assert "non_null" not in facts
    # Fields are properties of the same row, not new physical columns for the metric writer.
    assert [c["name"] for c in evidence(TABLE, sample, [], {})["columns"]] == [
        c.name for c in TABLE.columns
    ]


def test_json_path_evidence_is_bounded_per_table_and_preserves_complete_names():
    from core.analysis.json_text import JsonField
    from core.analysis.profile import MAX_VALUE_LENGTH

    fields = [
        JsonField(path=[key], kind="text", seen=1)
        for key in ["x" * (MAX_VALUE_LENGTH + 1), *(f"key{i}" for i in range(15))]
    ]
    columns = [Column(name=f"doc{i}", type="string") for i in range(6)]
    table = TABLE.model_copy(update={"columns": columns})
    profile = PROFILE.model_copy(
        update={
            "columns": [
                PROFILE.columns[0].model_copy(update={"name": c.name, "json_fields": fields})
                for c in columns
            ]
        }
    )
    found = [c["profile"] for c in evidence(table, profile, [], {})["columns"]]
    assert [len(p["observed_json_fields"]) for p in found] == [12] * 5 + [0]
    assert [p["omitted_json_fields"] for p in found] == [4] * 5 + [16]
    assert all(f["path"].startswith("key") for p in found for f in p["observed_json_fields"])


def interpretation(*metrics, columns=()):
    return TableInterpretation(
        description="결제",
        role="event",
        grain="결제 1건",
        grain_columns=["guid"],
        concepts=[],
        columns=list(columns),
        metrics=list(metrics),
    )


def metric(**overrides):
    return Metric(
        **{
            "name": "revenue",
            "label": "매출",
            "description": "",
            "aggregation": "sum",
            "target_column": "payment_amount",
            "time_column": "payment_time",
        }
        | overrides
    )


def test_a_grounded_metric_has_no_issues():
    result = interpretation(metric(filters=[Filter(column="excl_user_yn", op="=", value="N")]))
    assert check(result, TABLE, PROFILE) == []


def test_maintenance_dates_are_not_proposed_as_business_metric_clocks():
    dated = TABLE.model_copy(
        update={
            "columns": [
                *TABLE.columns,
                Column(name="last_update", type="timestamp"),
                Column(name="create_date", type="date"),
            ]
        }
    )
    result = interpretation(
        metric(name="revenue", time_column="last_update"),
        metric(
            name="created_count",
            aggregation="count",
            target_column=None,
            time_column="create_date",
        ),
        metric(
            name="last_modified",
            aggregation="max",
            target_column="last_update",
            time_column="last_update",
        ),
        columns=[
            ColumnMeaning(
                column="last_update",
                label="수정 시각",
                description="",
                role="time",
                time_sense="record_keeping",
            ),
            ColumnMeaning(
                column="create_date",
                label="생성일",
                description="",
                role="time",
                time_sense="occurred",
            ),
        ],
    )
    issues = check(result, dated, PROFILE)
    assert len(issues) == 1
    assert issues[0].where == "metric revenue"
    assert "Audit timestamp" in issues[0].problem


def test_a_maintenance_clock_is_the_one_the_model_said_is_bookkeeping():
    # Read from the model's time_sense, never the name: a column named like a load stamp
    # but read as when the payment happened is a business date.
    dated = TABLE.model_copy(
        update={"columns": [*TABLE.columns, Column(name="load_date", type="date")]}
    )
    said = ColumnMeaning(
        column="load_date", label="적재일", description="", role="time", time_sense="occurred"
    )
    result = interpretation(metric(time_column="load_date"), columns=[said])
    assert check(result, dated, PROFILE) == []
    bookkeeping = said.model_copy(update={"time_sense": "record_keeping"})
    result = interpretation(metric(time_column="load_date"), columns=[bookkeeping])
    assert ["Audit timestamp" in i.problem for i in check(result, dated, PROFILE)] == [True]


def test_unknown_columns_non_numeric_sums_and_unseen_values_are_reported():
    result = interpretation(
        metric(name="a", target_column="nope"),
        metric(name="b", target_column="guid"),
        metric(name="c", time_column="memo"),
        metric(name="d", filters=[Filter(column="excl_user_yn", op="=", value="1")]),
        columns=[
            ColumnMeaning(column="ghost", label="", description="", role="other"),
            ColumnMeaning(column="memo", label="", description="", role="other", name_of="nobody"),
        ],
    )

    problems = {(i.where, i.problem) for i in check(result, TABLE, PROFILE)}

    assert ("metric a", "없는 컬럼 'nope'") in problems
    assert ("metric b", "sum은 숫자 컬럼에만") in problems
    assert ("metric c", "시간 컬럼이 아님: memo") in problems
    assert ("metric d", "excl_user_yn에 없는 값 '1'") in problems
    assert ("columns", "없는 컬럼 'ghost'") in problems
    # A name of the entity an identifier this table does not hold points at.
    assert ("column memo", "없는 컬럼 'nobody'") in problems


def test_answers_nested_under_one_key_are_unwrapped_and_noted():
    answer = interpretation(metric()).model_dump()

    def invoke(payload):
        return {
            "stopReason": "tool_use",
            "usage": {"inputTokens": 10, "outputTokens": 5},
            "output": {
                "message": {
                    "content": [{"toolUse": {"name": "record_table", "input": {"table": answer}}}]
                }
            },
        }

    result = interpret(TABLE, PROFILE, [], {}, invoke, "model")

    assert result.status == "interpreted"
    assert result.issues[0].where == "answer"
    assert result.interpretation.metrics[0].name == "revenue"


def test_cut_off_or_missing_tool_answers_fail_the_table():
    cut = interpret(
        TABLE, PROFILE, [], {}, lambda p: {"stopReason": "max_tokens", "output": {}}, "m"
    )
    assert (cut.status, cut.error) == ("failed", "model output was cut off (max tokens)")
    text = interpret(
        TABLE,
        PROFILE,
        [],
        {},
        lambda p: {"stopReason": "end_turn", "output": {"message": {"content": [{"text": "hi"}]}}},
        "m",
    )
    assert text.status == "failed"


def test_the_tool_schema_has_no_top_level_title():
    schema = tool_spec()["toolSpec"]["inputSchema"]["json"]
    assert "title" not in schema
    assert {"description", "role", "grain", "columns", "metrics"} <= set(schema["properties"])


def test_the_model_is_asked_for_a_table_s_short_name():
    """Without it the knowledge fell back on the description's first sentence as the
    table's name: seven of seventeen tables in one analysis."""
    schema = tool_spec()["toolSpec"]["inputSchema"]["json"]
    assert "label" in schema["required"]


def test_a_malformed_answer_is_asked_for_once_more():
    answers = [{"parameter name": "table"}, interpretation(metric()).model_dump()]

    def invoke(payload):
        return {
            "stopReason": "tool_use",
            "usage": {"inputTokens": 10, "outputTokens": 5},
            "output": {
                "message": {
                    "content": [{"toolUse": {"name": "record_table", "input": answers.pop(0)}}]
                }
            },
        }

    asked = []

    def recording(payload):
        asked.append(payload)
        return invoke(payload)

    result = interpret(TABLE, PROFILE, [], {}, recording, "model")

    assert result.status == "interpreted"
    assert (result.input_tokens, result.output_tokens) == (20, 10)
    # Asked again with why the first answer was not one: not the same request twice.
    assert "invalid answer" in asked[1]["previous_answer_was_not_used"]
    assert "previous_answer_was_not_used" not in asked[0]
    assert result.issues[0].problem.startswith("retried after: invalid answer")


def test_a_ratio_names_a_denominator_among_the_tables_metrics():
    payers = metric(name="payers", aggregation="count_distinct", target_column="guid")
    ratio = interpretation(metric(name="arppu", divide_by="payers"), payers)
    assert check(ratio, TABLE, PROFILE) == []
    missing = interpretation(metric(name="arppu", divide_by="ghost"))
    assert ("metric arppu", "분모 지표가 없음: ghost") in {
        (i.where, i.problem) for i in check(missing, TABLE, PROFILE)
    }
