import json
from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError
from test_query_semantics import compiled as plan_compiled

from core.analysis.athena import QueryFailed, QueryResult
from core.analysis.interpret import Filter
from core.knowledge.model import (
    CodeDomain,
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermRef,
)
from core.knowledge.sql import LiteralError, condition
from core.query.answer import MOST_PARTS, REFUSED_BY_SPEC, Answer, Refusal, answer
from core.query.direct import answer_directly, catalog
from core.query.intent import to_spec
from core.query.notes import texts
from core.query.path import Path, PathAnswer
from core.query.plan import PlanRefusal
from core.query.spec import (
    ROWS_SHOWN,
    Condition,
    Derived,
    Dimension,
    Measure,
    Period,
    QuerySpec,
    RecordSource,
    RowsIn,
    Top,
    TopPerGroup,
)

SALES = TableKnowledge(
    id="dw.sales",
    source_id="s",
    database="dw",
    name="sales",
    role="event",
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-29"},
    columns=[
        ColumnKnowledge(name="base_dt", type="string", role="time", partition_key=True),
        ColumnKnowledge(name="payment_time", type="string", role="time"),
        ColumnKnowledge(name="country_cd", type="string", role="code"),
        ColumnKnowledge(name="game_id", type="string", role="dimension"),
        ColumnKnowledge(name="server_cd", type="string", role="code"),
        ColumnKnowledge(name="user_type_cd", type="string", role="code", code_domain="G1"),
        ColumnKnowledge(name="expt_yn", type="string", role="code"),
        ColumnKnowledge(name="guid", type="string", role="identifier"),
        ColumnKnowledge(name="amt", type="double", role="measure"),
    ],
)
COUNTRY = TableKnowledge(
    id="meta.country",
    source_id="s",
    database="meta",
    name="country",
    role="dimension",
    # Measured by the analysis: the text as varied as the codes.
    names={"country_iso2_cd": "country_ko_nm"},
    columns=[
        ColumnKnowledge(name="country_iso2_cd", type="string", role="identifier"),
        ColumnKnowledge(name="continent_ko_nm", type="string", role="attribute"),
        ColumnKnowledge(name="country_ko_nm", type="string", role="attribute"),
    ],
)
SERVER = TableKnowledge(
    id="meta.server",
    source_id="s",
    database="meta",
    name="server",
    role="dimension",
    names={"server_cd": "server_nm"},
    columns=[
        ColumnKnowledge(name="game_id", type="string", role="identifier"),
        ColumnKnowledge(name="server_cd", type="string", role="identifier"),
        ColumnKnowledge(name="server_nm", type="string", role="attribute"),
        ColumnKnowledge(name="server_ko_nm", type="string", role="attribute"),
    ],
)

USERS = TableKnowledge(
    id="dw.users",
    source_id="s",
    database="dw",
    name="users",
    role="snapshot",
    columns=[ColumnKnowledge(name="guid", type="string", role="identifier")],
)


# Tests of what phase 1 answered that the plan does not yet, each with its unit.
# A new plan capability, not yet defined (c): today refused as rows_in.tie.
UNIT_J = (
    "unit (j), new capability: no definition row ties rows elsewhere through a measured "
    "shared domain with no join (SharedAxis: values measured to be the same subject's). "
    "Missing: the 정의 표 row (which axis is the subject's when several identifiers are "
    "alike: the one keying an entity; its NULL and many-to-many reading), the "
    "interpreter's Presence reading and an oracle world with shared axes, and a SemiJoin "
    "keyed by the axis' column pair instead of a BoundJoin chain (resolve_fields._tied)"
)


def metric(name: str, aggregation: str, target: str | None, **extra) -> MetricKnowledge:
    return MetricKnowledge(
        id=f"dw.sales.{name}",
        name=name,
        label=name,
        table="dw.sales",
        aggregation=aggregation,
        target_column=target,
        time_column="payment_time",
        **extra,
    )


SNAPSHOT = KnowledgeSnapshot(
    project_id="p",
    version=3,
    created_at=datetime.now(UTC),
    analysis_runs=[],
    tables=[SALES, COUNTRY, SERVER, USERS],
    joins=[
        JoinKnowledge(
            id="j1",
            child_table="dw.sales",
            parent_table="meta.country",
            pairs=[("country_cd", "country_iso2_cd")],
            cardinality="N:1",
            inner_safe=True,
        ),
        JoinKnowledge(
            id="j2",
            child_table="dw.sales",
            parent_table="meta.server",
            pairs=[("server_cd", "server_cd"), ("game_id", "game_id")],
            cardinality="N:1",
            inner_safe=True,
        ),
    ],
    code_domains=[
        CodeDomain(
            id="G1",
            table="meta.code",
            code_column="cd",
            label_column="nm",
            values={"NEW": "신규"},
        )
    ],
    concepts=[],
    metrics=[
        metric("revenue", "sum", "amt", filters=[Filter(column="expt_yn", op="=", value="N")]),
        metric("payers", "count_distinct", "guid"),
        metric("broken", "sum", "amt", status="invalid", problems=["plan failed"]),
    ],
)
JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
# July as a question states it: the words naming its year, which the answer path asks of
# stated days (relative_days.days_not_stated).
JULY_ASKED = JULY.model_copy(update={"quote": "2026년 7월"})


def stated(spec: QuerySpec, question: str = "질문") -> tuple[QuerySpec, str]:
    """A spec of stated days with the words a question says them in, and that question:
    the answer path asks stated days for their quote (relative_days.days_not_stated)."""
    period = spec.period
    if period is None or period.quote is not None:
        return spec, question
    quote = f"{period.start}~{period.end}"
    said = spec.model_copy(update={"period": period.model_copy(update={"quote": quote})})
    return said, f"{quote} {question}"


def by_country(**extra) -> QuerySpec:
    fields = {
        "answerable": True,
        "measures": [Measure(metric="dw.sales.revenue", label="매출")],
        "dimensions": [Dimension(table="dw.sales", column="country_cd", label="국가")],
    }
    return QuerySpec(**(fields | extra))


def test_a_code_that_joins_a_reference_table_shows_its_own_name_and_ranks_by_the_measure():
    compiled = plan_compiled(SNAPSHOT, by_country(period=JULY, top=Top(n=5)))
    # The period restricts the time column and prunes the partition key.
    assert compiled.name_columns == {"d0": "country_ko_nm"}


def test_a_composite_key_names_only_the_column_it_is_named_for():
    spec = by_country(
        dimensions=[
            Dimension(table="dw.sales", column="server_cd", label="서버"),
            Dimension(table="dw.sales", column="game_id", label="게임"),
        ]
    )
    compiled = plan_compiled(SNAPSHOT, spec)
    assert compiled.name_columns == {"d0": "server_nm"}


def test_a_time_series_reads_in_time_order():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.payers", label="결제 유저")],
        dimensions=[
            Dimension(table="dw.sales", column="payment_time", label="일", time_grain="day")
        ],
        period=JULY,
    )
    plan_compiled(SNAPSHOT, spec)


def test_without_a_period_the_newest_partition_is_read_and_the_answer_says_so():
    compiled = plan_compiled(SNAPSHOT, by_country())
    assert any("2026-07-29" in note for note in texts(compiled.notes))


def test_beside_other_measures_a_metric_keeps_its_filters_to_itself():
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric="dw.sales.revenue", label="매출"),
            Measure(metric="dw.sales.payers", label="결제 유저"),
        ],
        period=JULY,
    )
    plan_compiled(SNAPSHOT, spec)


@pytest.mark.parametrize(
    ("spec", "code"),
    [
        (by_country(answerable=False, reason="모름"), "answer.unanswerable"),
        (
            QuerySpec(answerable=True, measures=[Measure(metric="dw.sales.broken", label="x")]),
            "metric.invalid",
        ),
        (
            QuerySpec(
                answerable=True,
                measures=[
                    Measure(metric="dw.sales.revenue", label="매출"),
                    Measure(aggregation="count", table="dw.users", label="유저"),
                ],
                # Users reach no country: their count cannot be broken down by it.
                dimensions=[Dimension(table="meta.country", column="country_ko_nm", label="국가")],
            ),
            "across.unreachable",
        ),
        (
            # users has no join to sales: a dimension there cannot be reached.
            by_country(dimensions=[Dimension(table="dw.users", column="guid", label="유저")]),
            "path.none",
        ),
        (
            by_country(dimensions=[Dimension(table="dw.sales", column="nope", label="x")]),
            "column.unknown",
        ),
    ],
)
def test_specs_that_cannot_be_compiled_say_why(spec, code):
    with pytest.raises(PlanRefusal) as refused:
        plan_compiled(SNAPSHOT, spec)
    assert refused.value.code == code


def told(request: dict) -> str:
    """What a request's last message says: its text, or the text of the tool result an
    answer is sent back with (intent._sent_back)."""
    block = request["messages"][-1]["content"][0]
    if "toolResult" in block:
        return "".join(c["text"] for c in block["toolResult"]["content"])
    return block["text"]


class FakeModel:
    def __init__(self, spec: dict):
        self.spec = spec
        self.calls: list[dict] = []

    def converse(self, **request):
        self.calls.append(request)
        return {
            "output": {"message": {"content": [{"toolUse": {"input": self.spec}}]}},
            "usage": {"inputTokens": 10, "cacheReadInputTokens": 900, "outputTokens": 5},
        }


def test_the_catalog_is_cached_and_a_wrapped_spec_is_unwrapped():
    spec = by_country().model_dump(mode="json")
    model = FakeModel({"query_spec": spec})
    parsed, tokens = to_spec("국가별 매출", SNAPSHOT, model, "m", date(2026, 9, 24))
    assert parsed == by_country()
    assert tokens == {"input": 10, "cached": 900, "written": 0, "output": 5}
    system = model.calls[0]["system"]
    assert system[-1] == {"cachePoint": {"type": "default"}}
    assert "dw.sales.broken" not in system[1]["text"]  # invalid metrics are not offered


def test_a_query_spec_rejects_a_key_the_model_adds_even_inside_a_reference():
    from core.knowledge.model import TermRef
    from core.query.intent import IntentError
    from core.query.spec import Clarification
    from core.query.terms import term_from_text

    ref = {"table": "dw.sales", "column": "country_cd", "values": ["KR"]}
    stray = ref | {"confidence": 0.9}
    answer = {
        "answerable": False,
        "assumed_terms": [{"term": "국내", "meaning": "한국", "refers": [stray]}],
        "clarify": {
            "term": "주요 국가",
            "question": "어느 국가인가요?",
            "options": [{"label": "한국 (KR)", "refers": [stray]}],
        },
    }
    with pytest.raises(IntentError, match="confidence") as refused:
        to_spec("국내 매출", SNAPSHOT, FakeModel(answer), "m", date(2026, 9, 24))
    assert "confidence" in refused.value.raw
    # Term learning is a different model contract; its existing behavior is unchanged.
    clarification = Clarification(term="주요 국가", question="어느 국가인가요?")
    draft = FakeModel({"meaning": "한국", "refers": [stray]})
    term = term_from_text(clarification, "한국", SNAPSHOT, draft, "m", source="", added_by="a")
    assert term.refers == [TermRef(**ref)]
    # Anything else (a request) naming the key is still refused.
    with pytest.raises(ValidationError, match="confidence"):
        QuerySpec.model_validate(answer)


@pytest.mark.parametrize(
    "raw",
    [
        {"answerable": True, "unexpected": "ignored before"},
        {
            "answerable": True,
            "measures": [
                {"metric": "dw.sales.revenue", "label": "매출", "filter": {"value": "KR"}}
            ],
        },
        {
            "answerable": True,
            "measures": [
                {
                    "metric": "dw.sales.revenue",
                    "label": "매출",
                    "filters": [
                        {
                            "table": "dw.sales",
                            "column": "country_cd",
                            "op": "=",
                            "value": "KR",
                            "negated": True,
                        }
                    ],
                }
            ],
        },
    ],
)
def test_model_spec_contract_is_closed_but_stored_specs_remain_readable(raw):
    from core.knowledge.model import STORED
    from core.query.intent import IntentError

    with pytest.raises(IntentError):
        to_spec("매출", SNAPSHOT, FakeModel(raw), "m", date(2026, 9, 24))
    stored = QuerySpec.model_validate(raw, context=STORED)
    assert stored.answerable
    if stored.measures:
        assert stored.measures[0].metric == "dw.sales.revenue"


def test_the_model_schema_closes_every_nested_object():
    from core.query.intent import tool_spec

    schema = tool_spec()["toolSpec"]["inputSchema"]["json"]
    objects = [schema, *schema["$defs"].values()]
    assert all(
        model["additionalProperties"] is False for model in objects if model.get("type") == "object"
    )


def test_an_answer_adds_names_beside_codes():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.revenue", label="매출")],
        dimensions=[
            Dimension(table="dw.sales", column="country_cd", label="국가"),
            Dimension(table="dw.sales", column="user_type_cd", label="유형"),
        ],
    )
    ran: list[str] = []

    def run_sql(base_table: str, sql: str) -> QueryResult:
        ran.append(base_table)
        return QueryResult(
            columns=["d0", "d0_name", "d1", "m0"],
            rows=[["KR", "대한민국", "NEW", "100"], ["JP", "일본", "OLD", "50"]],
            scanned_bytes=0,
        )

    result = answer(
        "국가·유형별 매출",
        SNAPSHOT,
        client=FakeModel(spec.model_dump(mode="json")),
        model_id="m",
        run_sql=run_sql,
        today=date(2026, 9, 24),
    )
    assert result.status == "answered"
    assert ran == ["dw.sales"]
    assert result.columns == ["국가", "국가 이름", "유형", "유형 이름", "매출"]
    assert result.rows == [
        ["KR", "대한민국", "NEW", "신규", "100"],
        ["JP", "일본", "OLD", None, "50"],
    ]
    assert result.knowledge_version == 3


def _names_and_codes(types: tuple[str, ...]):
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.revenue", label="매출")],
        dimensions=[
            Dimension(table="dw.sales", column="country_cd", label="국가"),
            Dimension(table="dw.sales", column="user_type_cd", label="유형"),
        ],
    )
    ran = QueryResult(
        columns=["d0", "d0_name", "d1", "m0"],
        rows=[["202606", "대한민국", "001", "100.50"]],
        scanned_bytes=0,
        types=types,
    )
    return answer(
        "국가·유형별 매출",
        SNAPSHOT,
        client=FakeModel(spec.model_dump(mode="json")),
        model_id="m",
        run_sql=lambda *_: ran,
        today=date(2026, 9, 24),
    )


def test_each_column_carries_the_engine_type_of_the_sql_column_it_shows():
    result = _names_and_codes(("varchar", "varchar", "varchar", "decimal(38,2)"))
    # The name joined beside a code keeps its SQL column's type; the name of a code from
    # its code list is made after the SQL, and is text.
    assert result.columns == ["국가", "국가 이름", "유형", "유형 이름", "매출"]
    assert result.column_types == ["varchar", "varchar", "varchar", "varchar", "decimal(38,2)"]
    assert result.rows == [["202606", "대한민국", "001", None, "100.50"]]


def test_types_the_engine_did_not_say_or_not_one_for_each_column_are_not_known():
    assert _names_and_codes(()).column_types == []
    # One type short: none is said rather than each beside another column.
    assert _names_and_codes(("varchar", "varchar", "decimal(38,2)")).column_types == []
    # An answer stored before types were kept reads as not known.
    stored = {"question": "q", "status": "answered", "columns": ["a"], "knowledge_version": 1}
    assert Answer.model_validate(stored).column_types == []
    assert PathAnswer.model_validate({"status": "answered", "columns": ["a"]}).column_types == []


def test_column_types_not_one_for_each_column_are_refused():
    with pytest.raises(ValidationError, match="column_types"):
        Answer(
            question="q",
            status="answered",
            columns=["a", "b"],
            column_types=["bigint"],
            knowledge_version=1,
        )
    with pytest.raises(ValidationError, match="column_types"):
        PathAnswer(status="answered", columns=["a"], column_types=["bigint", "date"])
    both = PathAnswer(status="answered", columns=["a", "b"], column_types=["bigint", ""])
    assert both.column_types == ["bigint", ""]


def test_an_unanswerable_question_is_not_run():
    result = answer(
        "날씨",
        SNAPSHOT,
        client=FakeModel({"answerable": False, "reason": "날씨 데이터가 없습니다"}),
        model_id="m",
        run_sql=lambda *_: pytest.fail("must not run"),
        today=date(2026, 9, 24),
    )
    assert (result.status, result.message) == ("not_answerable", "날씨 데이터가 없습니다")


@pytest.mark.parametrize(
    ("said", "message"),
    [
        # The spec's words out, the person's kept.
        (
            "QuerySpec의 rows_in/filters 구조로는 표현할 수 없습니다. 날씨 데이터가 없습니다.",
            "날씨 데이터가 없습니다.",
        ),
        # Nothing left for a reader: the refusal is said by its kind, never empty.
        ("rows_in과 over로는 표현할 수 없습니다.", REFUSED_BY_SPEC["not_answerable"]),
        ("", REFUSED_BY_SPEC["not_answerable"]),
    ],
)
def test_a_refusal_is_said_in_the_reader_s_words_and_never_empty(said, message):
    result = answer(
        "날씨",
        SNAPSHOT,
        client=FakeModel({"answerable": False, "reason": said}),
        model_id="m",
        run_sql=lambda *_: pytest.fail("must not run"),
        today=date(2026, 9, 24),
    )
    assert (result.status, result.message) == ("not_answerable", message)
    assert result.fallthrough[0].reason == message


def test_a_shape_refused_with_nothing_for_a_reader_says_it_is_a_shape():
    result = answer(
        "날씨",
        SNAPSHOT,
        client=FakeModel(
            {"answerable": False, "unsupported": "cohort", "reason": "derive(over)로는 못 합니다."}
        ),
        model_id="m",
        run_sql=lambda *_: pytest.fail("must not run"),
        today=date(2026, 9, 24),
    )
    assert result.message == REFUSED_BY_SPEC["shape"]


def result(columns, rows):
    return QueryResult(columns=columns, rows=rows, scanned_bytes=0)


def test_results_match_regardless_of_order_names_and_extra_name_columns():
    from core.query.evaluate import same_result

    gold = result(["country", "revenue"], [["JP", "1881288545"], ["KR", "24799765699"]])
    answer = result(
        ["d0", "d0_name", "m0"],
        [["KR", "대한민국", "2.4799765699E10"], ["JP", "일본", "1.881288545E9"]],
    )
    assert same_result(gold, answer)
    assert not same_result(gold, result(["d0", "m0"], [["KR", "2.48E10"], ["JP", "1"]]))
    assert not same_result(gold, result(["d0", "m0"], [["KR", "2.4799765699E10"]]))
    # A day is a day in any of its text forms; a month is its first day.
    assert same_result(
        result(["d"], [["2026-07-01"]]), result(["d"], [["2026-07-01 00:00:00.000"]])
    )
    assert same_result(result(["m"], [["2026-07"]]), result(["m"], [["2026-07-01"]]))


def test_gold_queries_must_only_read():
    from core.query.evaluate import NotReadOnly, read_only_tables

    sql = "WITH x AS (SELECT * FROM dw.sales) SELECT * FROM x JOIN meta.country c ON 1=1"
    assert read_only_tables(sql) == {"dw.sales", "meta.country"}
    for bad in ["DROP TABLE dw.sales", "SELECT 1; SELECT 2", "INSERT INTO dw.a SELECT 1"]:
        with pytest.raises(NotReadOnly):
            read_only_tables(bad)


def test_two_joins_into_one_table_are_two_aliases():
    first = JoinKnowledge(
        id="first",
        child_table="dw.sales",
        parent_table="meta.country",
        pairs=[("first_cd", "country_iso2_cd")],
        cardinality="N:1",
        inner_safe=True,
    )
    columns = [*SALES.columns, ColumnKnowledge(name="first_cd", type="string", role="code")]
    snapshot = SNAPSHOT.model_copy(
        update={
            "tables": [SALES.model_copy(update={"columns": columns}), COUNTRY, SERVER, USERS],
            "joins": [first, *SNAPSHOT.joins],
        }
    )
    plan_compiled(snapshot, by_country())
    # The name of country_cd comes through country_cd's own join, not the first one.


def test_a_trend_without_a_period_reads_every_partition():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.revenue", label="매출")],
        dimensions=[
            Dimension(table="dw.sales", column="payment_time", label="월", time_grain="month")
        ],
    )
    compiled = plan_compiled(SNAPSHOT, spec)
    # Of no first day measured, the calendar is of the months with rows, and it says so.
    assert texts(compiled.notes) == [
        "기간을 지정하지 않아 전체 기간을 읽었습니다.",
        "sales: 데이터가 언제부터 있는지 아직 재지 않아, 기간은 질문 기간(없으면 행이 있는 "
        "기간)의 구간마다 셌습니다. 재고 나면 데이터가 덮는 구간만 셉니다.",
    ]


def test_a_ratio_divides_two_metrics_each_with_its_own_filters():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.revenue", divide_by="dw.sales.payers", label="ARPPU")],
        period=JULY,
    )
    plan_compiled(SNAPSHOT, spec)
    # A count of rows over a metric too (phase 1 divided registered metrics only): each
    # side is counted by its own conditions, the plan's divided_by.
    plan_compiled(
        SNAPSHOT,
        QuerySpec(
            answerable=True,
            measures=[
                Measure(
                    aggregation="count", table="dw.sales", divide_by="dw.sales.payers", label="x"
                )
            ],
        ),
    )


def test_the_catalog_lists_values_of_uncoded_columns():
    from core.query.intent import catalog

    column = ColumnKnowledge(name="platform", type="string", role="code", values=["MOBILE", "PC"])
    table = SALES.model_copy(update={"columns": [*SALES.columns, column]})
    listed = catalog(SNAPSHOT.model_copy(update={"tables": [table]}))
    [entry] = [c for c in listed["tables"][0]["columns"] if c["name"] == "platform"]
    assert entry["values"] == ["MOBILE", "PC"]


def test_a_spec_that_does_not_compile_is_sent_back_once():
    good = by_country().model_dump(mode="json")
    bad = {**good, "measures": [{"metric": "dw.sales.ghost", "label": "매출"}]}

    class Model(FakeModel):
        def converse(self, **request):
            self.spec = bad if not self.calls else good
            return super().converse(**request)

    model = Model(bad)
    result = answer(
        "국가별 매출",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=date(2026, 9, 24),
    )
    assert result.status == "answered"
    assert len(model.calls) == 2
    retry = told(model.calls[1])
    assert "없는 지표 dw.sales.ghost" in retry
    assert result.tokens["cached"] == 1800
    assert any("다시 해석" in n for n in texts(result.notes))
    # Sent back as the tool call it was and that call's error, never as a text turn: told
    # as text, the model answered the forced call with its bare template.
    first, again = model.calls[0]["messages"], model.calls[1]["messages"]
    assert again[: len(first)] == first
    [call], [failed] = again[-2]["content"], again[-1]["content"]
    assert (again[-2]["role"], again[-1]["role"]) == ("assistant", "user")
    assert call["toolUse"]["name"] == "record_query"
    assert call["toolUse"]["input"]["measures"][0]["metric"] == "dw.sales.ghost"
    assert failed["toolResult"]["toolUseId"] == call["toolUse"]["toolUseId"]
    assert failed["toolResult"]["status"] == "error"


def test_a_spec_sent_back_says_its_relative_period_as_written_not_the_days_found():
    """Echoed with the days code found for "지난주" (and no quote), the model copied them,
    were read as days the question does not state, and the question went unanswered
    (period.unstated): the call sent back is the one the model made."""
    last_week = {"relative": "last_week"}
    good = by_country().model_dump(mode="json") | {"period_relative": last_week}
    bad = {**good, "measures": [{"metric": "dw.sales.ghost", "label": "매출"}]}

    class Model(FakeModel):
        def converse(self, **request):
            self.spec = bad if not self.calls else good
            return super().converse(**request)

    model = Model(bad)
    result = answer(
        "지난주 국가별 매출",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=date(2026, 9, 24),
    )
    assert result.status == "answered"
    assert len(model.calls) == 2
    [call] = model.calls[1]["messages"][-2]["content"]
    assert call["toolUse"]["input"]["period"] is None
    assert call["toolUse"]["input"]["period_relative"]["relative"] == "last_week"
    assert result.spec.period is not None and result.spec.period_relative is None


def result_rows():
    return QueryResult(
        columns=["d0", "d0_name", "m0"], rows=[["KR", "대한민국", "1"]], scanned_bytes=0
    )


def _mapped(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """The snapshot with every table's key counted: each is in the Ontop mapping."""
    return snapshot.model_copy(
        update={
            "tables": [
                t.model_copy(
                    update={
                        "key_verified": True,
                        "key_columns": t.key_columns or [t.columns[0].name],
                    }
                )
                for t in snapshot.tables
            ]
        }
    )


def test_ontop_sql_is_taken_from_its_one_native_node():
    from core.query.sparql import TranslationError, native_head, native_sql

    head = "ans1(t, n)\nCONSTRUCT [t, n] [t/RDF(t1,xsd:string)]\n   NATIVE [t1, v2]"
    sql = 'SELECT r1."t" AS "t1", COUNT(*) AS "v2"\nFROM "dw"."users" r1\nGROUP BY r1."t"'
    assert native_sql(f"{head}\n{sql}\n") == sql
    # The head above it: Ontop's own mapping of the SQL's columns to the variables.
    assert native_head(f"{head}\n{sql}\n") == head
    with pytest.raises(TranslationError):
        native_sql("ans1(t)\nUNION\n  NATIVE [a]\nSELECT 1\n  NATIVE [b]\nSELECT 2")


def test_the_sparql_vocabulary_names_the_mapping_iris():
    from core.query.sparql import vocabulary

    words = vocabulary(_mapped(SNAPSHOT))
    sales = next(t for t in words["tables"] if t["table"] == "dw.sales")
    assert sales["class"] == "urn:knoria:p:table/dw__sales"
    assert (sales["partition"], sales["newest"]) == ("base_dt", "2026-07-29")
    assert any(p["property"].endswith("column/dw__sales/amt") for p in sales["columns"])
    assert {j["to"] for j in sales["joins"]} == {
        "urn:knoria:p:table/meta__country",
        "urn:knoria:p:table/meta__server",
    }
    assert "broken" not in json.dumps(words["metrics"])


def test_sparql_that_does_not_parse_goes_back_once():
    from core.query.sparql import to_sparql

    bad = {"answerable": True, "sparql": "PREFIX c: <urn:x/> SELECT ?a WHERE { ?s c:t/amt ?a"}
    good = {"answerable": True, "sparql": "SELECT ?a WHERE { ?s <urn:x/t/amt> ?a }"}

    class Model(FakeModel):
        def converse(self, **request):
            self.spec = bad if not self.calls else good
            return super().converse(**request)

    model = Model(bad)
    written, tokens = to_sparql("매출", SNAPSHOT, model, "m", date(2026, 9, 24))
    assert written.sparql == good["sparql"]
    assert "SPARQL 문법 오류" in told(model.calls[1])
    assert tokens["input"] == 20


def test_rows_a_table_marks_as_excluded_leave_every_figure():

    columns = [
        c.model_copy(update={"excludes_rows_when": "Y"}) if c.name == "expt_yn" else c
        for c in SALES.columns
    ]
    sales = SALES.model_copy(update={"columns": columns})
    snapshot = SNAPSHOT.model_copy(update={"tables": [sales, COUNTRY, SERVER, USERS]})
    # An ad-hoc aggregate as well as a published metric.
    adhoc = QuerySpec(
        answerable=True,
        measures=[Measure(aggregation="sum", table="dw.sales", column="amt", label="합계")],
    )
    for spec in [by_country(), adhoc]:
        compiled = plan_compiled(snapshot, spec)
        assert "expt_yn = Y인 행은 집계에서 뺐습니다." in texts(compiled.notes)
    next(m for m in snapshot.metrics if m.name == "payers")


def test_an_exclusion_the_latest_analysis_missed_waits_as_a_proposal():
    from core.knowledge.merge import replace_source

    marked = [
        c.model_copy(update={"excludes_rows_when": "Y"}) if c.name == "expt_yn" else c
        for c in SALES.columns
    ]
    published = SNAPSHOT.model_copy(
        update={"tables": [SALES.model_copy(update={"columns": marked})]}
    )
    fresh = SNAPSHOT.model_copy(update={"tables": [SALES]})
    merged = replace_source(published, fresh, "s")
    column = next(c for c in merged.table("dw.sales").columns if c.name == "expt_yn")
    assert (column.excludes_rows_when, column.proposed_exclusion) == (None, "Y")


def test_the_rows_an_exclusion_leaves_out_are_counted():
    from core.knowledge.verify import verify_exclusions

    marked = [
        c.model_copy(update={"excludes_rows_when": "Y"}) if c.name == "expt_yn" else c
        for c in SALES.columns
    ]
    snapshot = SNAPSHOT.model_copy(
        update={"tables": [SALES.model_copy(update={"columns": marked})]}
    )
    asked: list[str] = []

    def query(sql):
        asked.append(sql)
        return QueryResult(["n"], [["12"]], 0)

    [table] = verify_exclusions(snapshot, query).tables
    assert next(c for c in table.columns if c.name == "expt_yn").excluded_rows == 12
    # One count of the flagged rows, in the newest partition.
    [counted] = asked
    assert "expt_yn" in counted and "base_dt" in counted and "'Y'" in counted


def test_an_exclusion_is_only_applied_where_it_looks_like_a_flag_for_exceptions():
    from core.knowledge.verify import verify_exclusions

    def marked(table, column, rows):
        return table.model_copy(
            update={
                "rows": rows,
                "columns": [
                    *table.columns,
                    ColumnKnowledge(name=column, type="string", excludes_rows_when="N"),
                ],
            }
        )

    events = marked(SALES, "std_yn", 100)
    names = marked(COUNTRY, "use_yn", 100)
    snapshot = SNAPSHOT.model_copy(update={"tables": [events, names]})
    # 35 of 100 rows carry the mark: a way of dividing rows, not exceptions.
    verified = verify_exclusions(snapshot, lambda sql: QueryResult(["n"], [["35"]], 0))
    for table, column in [(verified.tables[0], "std_yn"), (verified.tables[1], "use_yn")]:
        found = next(c for c in table.columns if c.name == column)
        assert (found.excludes_rows_when, found.proposed_exclusion) == (None, "N")
    # 2 of 100: applied.
    applied = verify_exclusions(
        SNAPSHOT.model_copy(update={"tables": [events]}),
        lambda sql: QueryResult(["n"], [["2"]], 0),
    )
    found = next(c for c in applied.tables[0].columns if c.name == "std_yn")
    assert (found.excludes_rows_when, found.excluded_rows) == ("N", 2)


def test_a_period_after_the_newest_data_says_so():
    spec = by_country(period=Period(start=date(2026, 9, 14), end=date(2026, 9, 20)))
    plan = plan_compiled(SNAPSHOT, spec)
    notes = texts([*plan.head, *plan.notes])
    assert (
        "요청 기간(2026-09-14~2026-09-20)에는 데이터가 없습니다. "
        "최신 데이터는 2026-07-29까지입니다." in notes
    )


def test_the_sparql_vocabulary_carries_the_learned_terms():
    from core.knowledge.model import TermKnowledge, TermRef
    from core.query.sparql import vocabulary

    term = TermKnowledge(
        term="하늘별",
        meaning="게임",
        refers=[TermRef(table="dw.sales", column="game_id", values=["PC_ASTRARI"])],
        source="conversation:c1",
        added_by="alice",
        added_at=datetime.now(UTC),
    )
    [entry] = vocabulary(_mapped(SNAPSHOT.model_copy(update={"terms": [term]})))["terms"]
    assert entry["refers"] == [
        {
            "class": "urn:knoria:p:table/dw__sales",
            "property": "urn:knoria:p:column/dw__sales/game_id",
            "values": ["PC_ASTRARI"],
        }
    ]


def test_a_date_aligned_join_meets_each_days_parent_not_the_newest():
    users = TableKnowledge(
        id="dw.daily_users",
        source_id="s",
        database="dw",
        name="daily_users",
        role="snapshot",
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": "2026-07-29"},
        columns=[
            ColumnKnowledge(name="base_dt", type="string", role="time", partition_key=True),
            ColumnKnowledge(name="guid", type="string", role="identifier"),
            ColumnKnowledge(name="grade_cd", type="string", role="code"),
        ],
    )
    join = JoinKnowledge(
        id="j-users",
        child_table="dw.sales",
        parent_table="dw.daily_users",
        pairs=[("guid", "guid")],
        cardinality="N:1",
        inner_safe=True,
    )
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.revenue", label="매출")],
        dimensions=[Dimension(table="dw.daily_users", column="grade_cd", label="등급")],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 29)),
    )

    def sql_with(j, asked=spec):
        snapshot = SNAPSHOT.model_copy(
            update={"tables": [*SNAPSHOT.tables, users], "joins": [*SNAPSHOT.joins, j]}
        )
        return plan_compiled(snapshot, asked).sql

    # Not aligned: the user as of the newest day, whatever day the sale was; over a
    # period another day's state, refused (definition table join.snapshot_day); with none,
    # now.
    with pytest.raises(PlanRefusal) as refused:
        sql_with(join)
    assert refused.value.code == "join.day_unmatched"
    now = spec.model_copy(update={"period": None})
    assert "t1.\"base_dt\" = '2026-07-29'" in sql_with(join, now)
    # Aligned: each sale meets that day's user. The sales' period is on their payment
    # time, its lag behind the partition not measured: every partition of the sales is
    # read, so of the users too (bounded only as the counted rows are).
    aligned = sql_with(join.model_copy(update={"aligned_on": ("base_dt", "base_dt")}))
    assert 'CAST(t0."base_dt" AS VARCHAR) = CAST(t1."base_dt" AS VARCHAR)' in aligned
    assert "t1.\"base_dt\" = '2026-07-29'" not in aligned
    assert 't0."base_dt" BETWEEN' not in aligned and 't1."base_dt" BETWEEN' not in aligned


def test_a_ratio_metric_divides_by_its_own_denominator():
    payers = next(m for m in SNAPSHOT.metrics if m.name == "payers")
    arppu = metric("arppu", "sum", "amt").model_copy(update={"divide_by": payers.id})
    snapshot = SNAPSHOT.model_copy(update={"metrics": [*SNAPSHOT.metrics, arppu]})
    plan_compiled(
        snapshot,
        QuerySpec(answerable=True, measures=[Measure(metric=arppu.id, label="ARPPU")]),
    )


def test_rows_of_what_another_table_excludes_leave_a_table_that_marks_none():
    import sqlglot

    from core.knowledge.sql import metric_sql

    users = TableKnowledge(
        id="dw.daily_users",
        source_id="s",
        database="dw",
        name="daily_users",
        label="유저",
        role="snapshot",
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": "2026-07-29"},
        key_columns=["base_dt", "guid"],
        key_verified=True,
        columns=[
            ColumnKnowledge(name="base_dt", type="string", role="time", partition_key=True),
            ColumnKnowledge(name="guid", type="string", role="identifier"),
            ColumnKnowledge(name="excl_user_yn", type="string", excludes_rows_when="Y"),
        ],
    )
    join = JoinKnowledge(
        id="j-users",
        child_table="dw.sales",
        parent_table="dw.daily_users",
        pairs=[("guid", "guid")],
        cardinality="N:1",
        inner_safe=True,
    )
    spec = QuerySpec(answerable=True, measures=[Measure(metric="dw.sales.revenue", label="매출")])

    def snapshot(j, sales=SALES):
        return SNAPSHOT.model_copy(
            update={"tables": [sales, COUNTRY, SERVER, USERS, users], "joins": [*SNAPSHOT.joins, j]}
        )

    compiled = plan_compiled(snapshot(join), spec)
    assert "유저에서 excl_user_yn = Y인 대상의 행은 집계에서 뺐습니다." in texts(compiled.notes)
    # Aligned by date: the user as of the sale's own day.
    aligned = plan_compiled(
        snapshot(join.model_copy(update={"aligned_on": ("base_dt", "base_dt")})), spec
    ).sql
    a, b = 'CAST(x0."base_dt" AS VARCHAR)', 'CAST(t0."base_dt" AS VARCHAR)'
    assert f"{a} = {b}" in aligned or f"{b} = {a}" in aligned
    revenue = next(m for m in SNAPSHOT.metrics if m.id == "dw.sales.revenue")
    checked = metric_sql(snapshot(join), revenue)
    for sql in [compiled.sql, aligned, checked]:
        sqlglot.parse_one(sql, read="trino")

    # A table that marks its own excluded rows has said which ones.
    SALES.model_copy(
        update={
            "columns": [
                c.model_copy(update={"excludes_rows_when": "Y"}) if c.name == "expt_yn" else c
                for c in SALES.columns
            ]
        }
    )
    # A join that does not name one user is not who the row belongs to.
    loose = users.model_copy(update={"key_verified": False})
    SNAPSHOT.model_copy(
        update={"tables": [SALES, COUNTRY, SERVER, USERS, loose], "joins": [*SNAPSHOT.joins, join]}
    )


def test_a_key_several_tables_exclude_by_is_checked_against_each_of_them():
    from core.knowledge.sql import inherited_exclusions

    def users(name):
        return TableKnowledge(
            id=f"dw.{name}",
            source_id="s",
            database="dw",
            name=name,
            role="snapshot",
            key_columns=["guid"],
            key_verified=True,
            columns=[
                ColumnKnowledge(name="guid", type="string", role="identifier"),
                ColumnKnowledge(name="excl_user_yn", type="string", excludes_rows_when="Y"),
            ],
        )

    def join(parent, coverage):
        return JoinKnowledge(
            id=f"j-{parent}",
            child_table="dw.sales",
            parent_table=f"dw.{parent}",
            pairs=[("guid", "guid")],
            cardinality="N:1",
            inner_safe=False,
            coverage=coverage,
        )

    snapshot = SNAPSHOT.model_copy(
        update={
            "tables": [*SNAPSHOT.tables, users("user_mst"), users("biz_users")],
            "joins": [join("biz_users", 0.4), join("user_mst", 0.99)],
        }
    )
    found = inherited_exclusions(snapshot, snapshot.table("dw.sales"))
    assert sorted(j.parent_table for j in found) == ["dw.biz_users", "dw.user_mst"]


def test_a_person_sees_the_knowledge_without_what_their_scope_keeps_from_them():
    from core.query.firewall import EVERYTHING, DataScope, visible

    assert visible(SNAPSHOT, EVERYTHING) is SNAPSHOT
    scope = DataScope(
        tables=frozenset({"dw.sales", "meta.server"}),
        denied_columns=frozenset({"dw.sales.amt"}),
    )
    seen = visible(SNAPSHOT, scope)
    assert [t.id for t in seen.tables] == ["dw.sales", "meta.server"]
    assert "amt" not in {c.name for c in seen.table("dw.sales").columns}
    # The country join goes with the country table; the server join stays.
    assert [j.id for j in seen.joins] == ["j2"]
    # Metrics over the hidden amount go; a count of payers stays.
    assert [m.name for m in seen.metrics] == ["payers"]
    # A dictionary on a table not shown goes, and the column no longer names it.
    assert seen.code_domains == []
    assert (
        seen.table("dw.sales")
        .columns[[c.name for c in seen.table("dw.sales").columns].index("user_type_cd")]
        .code_domain
        is None
    )
    # Nothing is written over the amount, whatever asks.
    spec = QuerySpec(answerable=True, measures=[Measure(metric="dw.sales.revenue", label="매출")])
    with pytest.raises(PlanRefusal):
        plan_compiled(seen, spec)


def test_figures_of_two_tables_meet_on_their_breakdown():
    import sqlglot

    from core.knowledge.model import SharedAxis

    def t(name, columns, role="event"):
        return TableKnowledge(
            id=f"g.{name}",
            source_id="s",
            database="g",
            name=name,
            role=role,
            columns=[ColumnKnowledge(name=c, type=ty, role=r) for c, ty, r in columns],
        )

    games = t(
        "games",
        [("game_id", "bigint", "identifier"), ("game_name", "string", "attribute")],
        "dimension",
    )
    players = t(
        "players",
        [("player_id", "bigint", "identifier"), ("acquisition_channel", "string", "dimension")],
        "dimension",
    )
    purchases = t(
        "purchases",
        [
            ("player_id", "bigint", "identifier"),
            ("game_id", "bigint", "identifier"),
            ("amount_usd", "double", "measure"),
            ("purchase_date", "date", "time"),
        ],
    )
    campaigns = t(
        "ad_campaigns",
        [
            ("game_id", "bigint", "identifier"),
            ("channel", "string", "dimension"),
            ("spend_usd", "double", "measure"),
            ("start_date", "date", "time"),
        ],
        "dimension",
    )

    def join(child, parent, column):
        return JoinKnowledge(
            id=f"{child}->{parent}",
            child_table=f"g.{child}",
            parent_table=f"g.{parent}",
            pairs=[(column, column)],
            cardinality="N:1",
            inner_safe=True,
        )

    def m(table, name, column, time):
        return MetricKnowledge(
            id=f"g.{table}.{name}",
            name=name,
            label=name,
            table=f"g.{table}",
            aggregation="sum",
            target_column=column,
            time_column=time,
        )

    snapshot = SNAPSHOT.model_copy(
        update={
            "tables": [games, players, purchases, campaigns],
            "joins": [
                join("purchases", "games", "game_id"),
                join("purchases", "players", "player_id"),
                join("ad_campaigns", "games", "game_id"),
            ],
            "shared_axes": [
                SharedAxis(
                    id="axis",
                    table="g.ad_campaigns",
                    column="channel",
                    other_table="g.players",
                    other_column="acquisition_channel",
                    shared=4,
                    overlap=0.8,
                )
            ],
            "code_domains": [],
            "metrics": [
                m("purchases", "revenue", "amount_usd", "purchase_date"),
                m("ad_campaigns", "spend", "spend_usd", "start_date"),
            ],
        }
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric="g.purchases.revenue", label="ROAS", divide_by="g.ad_campaigns.spend"),
            Measure(metric="g.purchases.revenue", label="매출"),
            Measure(metric="g.ad_campaigns.spend", label="광고비"),
        ],
        dimensions=[
            Dimension(table="g.games", column="game_name", label="게임"),
            Dimension(table="g.ad_campaigns", column="channel", label="채널"),
        ],
    )
    compiled = plan_compiled(snapshot, spec)
    sql = compiled.sql
    sqlglot.parse_one(sql, dialect="trino")
    # Each side over its own table: revenue by the buyer's channel, spend by the campaign's.

    said = texts([*compiled.head, *compiled.notes])
    assert any("같은 기준으로 맞췄습니다" in n for n in said)
    assert any(
        n.startswith("purchases, ad_campaigns의 수치를 각각 집계해 게임, 채널") for n in said
    )

    # Without the shared axis, a campaign's channel is nowhere in purchases: said, not guessed.
    alone = snapshot.model_copy(update={"shared_axes": []})
    with pytest.raises(PlanRefusal) as refused:
        plan_compiled(alone, spec)
    assert refused.value.code == "across.unreachable"


def test_a_ratio_of_two_tables_is_checked_as_each_read_on_its_own():
    import sqlglot

    from core.knowledge.sql import metric_sql

    spend = MetricKnowledge(
        id="dw.users.signups",
        name="signups",
        label="가입",
        table="dw.users",
        aggregation="count",
        target_column=None,
        time_column=None,
    )
    revenue = next(m for m in SNAPSHOT.metrics if m.name == "revenue")
    per_signup = revenue.model_copy(update={"id": "dw.sales.per_signup", "divide_by": spend.id})
    snapshot = SNAPSHOT.model_copy(update={"metrics": [*SNAPSHOT.metrics, spend, per_signup]})
    sql = metric_sql(snapshot, per_signup)
    sqlglot.parse_one(sql, dialect="trino")


def test_groups_whose_figures_disagree_are_kept_after_aggregating():
    import sqlglot

    from core.query.spec import MeasureCompare

    guilds = TableKnowledge(
        id="g.guilds",
        source_id="s",
        database="g",
        name="guilds",
        role="dimension",
        columns=[
            ColumnKnowledge(name="guild_id", type="bigint", role="identifier"),
            ColumnKnowledge(name="guild_name", type="string", role="attribute"),
            ColumnKnowledge(name="member_count", type="bigint", role="measure"),
        ],
    )
    members = TableKnowledge(
        id="g.guild_members",
        source_id="s",
        database="g",
        name="guild_members",
        role="event",
        columns=[
            ColumnKnowledge(name="id", type="bigint", role="identifier"),
            ColumnKnowledge(name="guild_id", type="bigint", role="identifier"),
        ],
    )
    snapshot = SNAPSHOT.model_copy(
        update={
            "tables": [guilds, members],
            "joins": [
                JoinKnowledge(
                    id="m->g",
                    child_table="g.guild_members",
                    parent_table="g.guilds",
                    pairs=[("guild_id", "guild_id")],
                    cardinality="N:1",
                    inner_safe=True,
                )
            ],
            "code_domains": [],
            "metrics": [],
        }
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                aggregation="max", table="g.guilds", column="member_count", label="저장된 인원"
            ),
            Measure(aggregation="count", table="g.guild_members", label="실제 인원"),
        ],
        dimensions=[Dimension(table="g.guilds", column="guild_name", label="길드")],
        compare=[MeasureCompare(measure=0, op="!=", other=1)],
    )
    compiled = plan_compiled(snapshot, spec)
    sqlglot.parse_one(compiled.sql, dialect="trino")
    assert "저장된 인원 != 실제 인원인 경우만 남겼습니다." in texts(compiled.notes)

    # On one table, against a number.
    over = QuerySpec(
        answerable=True,
        measures=[
            Measure(aggregation="max", table="g.guilds", column="member_count", label="인원")
        ],
        dimensions=[Dimension(table="g.guilds", column="guild_name", label="길드")],
        compare=[MeasureCompare(measure=0, op=">", value=50)],
    )
    single = plan_compiled(snapshot, over).sql
    assert 'WHERE "m0" > 50.0' in single and single.count("LIMIT") == 1
    with pytest.raises(PlanRefusal) as refused:
        plan_compiled(
            snapshot,
            over.model_copy(update={"compare": [MeasureCompare(measure=3, op=">", value=1)]}),
        )
    assert refused.value.code == "compare.index"


def test_a_cohort_counts_each_players_purchases_within_days_of_their_own_signup():
    import sqlglot

    from core.query.spec import ColumnRef, Window

    players = TableKnowledge(
        id="g.players",
        source_id="s",
        database="g",
        name="players",
        role="dimension",
        columns=[
            ColumnKnowledge(name="player_id", type="bigint", role="identifier"),
            ColumnKnowledge(name="signup_date", type="date", role="time", label="가입일"),
        ],
    )
    purchases = TableKnowledge(
        id="g.purchases",
        source_id="s",
        database="g",
        name="purchases",
        role="event",
        columns=[
            ColumnKnowledge(name="player_id", type="bigint", role="identifier"),
            ColumnKnowledge(name="amount_usd", type="double", role="measure"),
            ColumnKnowledge(name="purchase_date", type="string", role="time", label="결제일"),
        ],
    )
    snapshot = SNAPSHOT.model_copy(
        update={
            "tables": [players, purchases],
            "joins": [
                JoinKnowledge(
                    id="p->pl",
                    child_table="g.purchases",
                    parent_table="g.players",
                    pairs=[("player_id", "player_id")],
                    cardinality="N:1",
                    inner_safe=True,
                )
            ],
            "code_domains": [],
            "metrics": [],
        }
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                aggregation="sum", table="g.purchases", column="amount_usd", label="90일 결제액"
            )
        ],
        dimensions=[
            Dimension(table="g.players", column="signup_date", label="가입 월", time_grain="month")
        ],
        windows=[
            Window(
                column=ColumnRef(table="g.purchases", column="purchase_date"),
                anchor=ColumnRef(table="g.players", column="signup_date"),
                end_days=90,
            )
        ],
    )
    compiled = plan_compiled(snapshot, spec)
    sqlglot.parse_one(compiled.sql, dialect="trino")
    assert any(
        "purchases.결제일이(가) players.가입일부터 90일 이내인 행만" in n
        for n in texts(compiled.notes)
    )


def test_figures_made_after_aggregating_read_along_time_or_the_whole():
    revenue = Measure(metric="dw.sales.revenue", label="매출")
    monthly = Dimension(table="dw.sales", column="payment_time", label="월", time_grain="month")
    spec = QuerySpec(
        answerable=True,
        measures=[
            revenue,
            Measure(label="누적 매출", derive=Derived(op="running_total", of=0)),
            Measure(label="전월 대비", derive=Derived(op="change_rate", of=0)),
            Measure(label="3개월 평균", derive=Derived(op="moving_average", of=0, periods=3)),
        ],
        dimensions=[monthly],
        period=JULY,
    )
    plan_compiled(SNAPSHOT, spec)

    plan_compiled(
        SNAPSHOT,
        by_country(
            measures=[revenue, Measure(label="비중", derive=Derived(op="share", of=0))],
            period=JULY,
        ),
    )

    with pytest.raises(PlanRefusal) as refused:
        plan_compiled(
            SNAPSHOT,
            by_country(
                measures=[revenue, Measure(label="누적", derive=Derived(op="running_total", of=0))]
            ),
        )
    assert refused.value.code == "derive.no_time"
    with pytest.raises(PlanRefusal) as refused:
        plan_compiled(
            SNAPSHOT,
            by_country(
                measures=[
                    revenue,
                    Measure(label="x", derive=Derived(op="difference", of=0, other=1)),
                ]
            ),
        )
    assert refused.value.code == "derive.cycle"


def test_a_measure_moved_in_time_is_read_over_the_period_before_and_met_on_the_breakdown():
    spec = by_country(
        measures=[
            Measure(metric="dw.sales.revenue", label="이번 달"),
            Measure(metric="dw.sales.revenue", label="지난 달", period_shift="previous"),
            Measure(label="증감률", derive=Derived(op="change_rate", of=0, other=1)),
        ],
        period=JULY,
    )
    compiled = plan_compiled(SNAPSHOT, spec)

    assert any("직전 기간" in n for n in texts(compiled.notes))
    plan_compiled(
        SNAPSHOT,
        by_country(
            measures=[
                Measure(metric="dw.sales.revenue", label="올해"),
                Measure(metric="dw.sales.revenue", label="작년", period_shift="year_ago"),
            ],
            period=JULY,
        ),
    )
    with pytest.raises(PlanRefusal) as refused:
        plan_compiled(
            SNAPSHOT,
            by_country(
                measures=[Measure(metric="dw.sales.revenue", label="x", period_shift="previous")]
            ),
        )
    assert refused.value.code == "shift.period"


def test_a_trend_moved_in_time_is_told_to_compare_with_the_value_before_first():
    # The intent's retry reads this error: naming the period first sent it on to add one,
    # and the trend was refused again (a month-over-month question, twice in a row).
    monthly = Dimension(table="dw.sales", column="payment_time", label="월", time_grain="month")
    moved = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric="dw.sales.revenue", label="매출"),
            Measure(metric="dw.sales.revenue", label="전월", period_shift="previous"),
        ],
        dimensions=[monthly],
    )
    with pytest.raises(PlanRefusal) as refused:
        plan_compiled(SNAPSHOT, moved)
    assert refused.value.code == "shift.time_dimension"


def test_the_first_n_of_each_group_and_rows_after_an_offset():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.revenue", label="매출")],
        dimensions=[
            Dimension(table="dw.sales", column="country_cd", label="국가"),
            Dimension(table="dw.sales", column="game_id", label="게임"),
        ],
        top_per_group=TopPerGroup(dimension=0, n=3),
        offset=20,
    )
    plan_compiled(SNAPSHOT, spec)


def test_the_model_is_told_a_range_of_ranks_is_an_offset_and_the_rows_after_it():
    """Ranks 3 to 5 are offset 2 and n 3: n counts the rows shown after the offset, not
    the last rank (read as the last rank, 3위~5위 showed four rows)."""
    schema = QuerySpec.model_json_schema()
    n = schema["$defs"]["Top"]["properties"]["n"]["description"]
    offset = schema["properties"]["offset"]["description"]
    assert "offset 뒤" in n and "3위~5위 → offset 2, n 3" in n
    assert "n" in offset and "3위~5위" in offset


def test_numbers_fall_in_ranges_and_rows_are_kept_by_whether_another_table_has_theirs():
    plan_compiled(
        SNAPSHOT,
        QuerySpec(
            answerable=True,
            measures=[Measure(aggregation="count", table="dw.sales", label="건수")],
            dimensions=[Dimension(table="dw.sales", column="amt", label="금액대", bins=[10, 100])],
        ),
    )

    refunds = TableKnowledge(
        id="dw.refunds",
        source_id="s",
        database="dw",
        name="refunds",
        role="event",
        columns=[
            ColumnKnowledge(name="guid", type="string", role="identifier"),
            ColumnKnowledge(name="reason", type="string", role="code"),
        ],
    )
    snapshot = SNAPSHOT.model_copy(
        update={
            "tables": [*SNAPSHOT.tables, refunds],
            "joins": [
                *SNAPSHOT.joins,
                JoinKnowledge(
                    id="r",
                    child_table="dw.refunds",
                    parent_table="dw.users",
                    pairs=[("guid", "guid")],
                    cardinality="N:1",
                    inner_safe=True,
                ),
                JoinKnowledge(
                    id="s",
                    child_table="dw.sales",
                    parent_table="dw.users",
                    pairs=[("guid", "guid")],
                    cardinality="N:1",
                    inner_safe=True,
                ),
            ],
        }
    )
    compiled = plan_compiled(
        snapshot,
        by_country(
            rows_in=[
                RowsIn(
                    table="dw.refunds",
                    present=False,
                    filters=[
                        Condition(table="dw.refunds", column="reason", op="like", value="%fraud%")
                    ],
                )
            ]
        ),
    )

    assert "refunds에 행이 없는 users만 셌습니다." in texts(compiled.notes)


def test_ranges_patterns_and_missing_values_are_conditions():
    table = SALES
    with pytest.raises(LiteralError):
        condition(table, "amt", "between", ["10"])


def test_a_cohorts_size_stays_whole_while_its_figures_keep_to_their_window():
    from core.query.spec import ColumnRef, Window

    players = TableKnowledge(
        id="g.players",
        source_id="s",
        database="g",
        name="players",
        role="dimension",
        columns=[
            ColumnKnowledge(name="player_id", type="bigint", role="identifier"),
            ColumnKnowledge(name="signup_date", type="date", role="time"),
        ],
    )
    purchases = TableKnowledge(
        id="g.purchases",
        source_id="s",
        database="g",
        name="purchases",
        role="event",
        columns=[
            ColumnKnowledge(name="player_id", type="bigint", role="identifier"),
            ColumnKnowledge(name="amount", type="double", role="measure"),
            ColumnKnowledge(name="purchase_date", type="date", role="time"),
        ],
    )
    snapshot = SNAPSHOT.model_copy(
        update={
            "tables": [players, purchases],
            "joins": [
                JoinKnowledge(
                    id="p",
                    child_table="g.purchases",
                    parent_table="g.players",
                    pairs=[("player_id", "player_id")],
                    cardinality="N:1",
                    inner_safe=True,
                )
            ],
            "code_domains": [],
            "metrics": [],
        }
    )
    window = Window(
        column=ColumnRef(table="g.purchases", column="purchase_date"),
        anchor=ColumnRef(table="g.players", column="signup_date"),
        end_days=90,
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(aggregation="count", table="g.players", label="가입자"),
            Measure(
                aggregation="sum",
                table="g.purchases",
                column="amount",
                label="90일 결제",
                window=window,
            ),
            Measure(label="1인당", derive=Derived(op="ratio", of=1, other=0)),
        ],
        dimensions=[
            Dimension(table="g.players", column="signup_date", label="가입 월", time_grain="month")
        ],
    )
    plan_compiled(snapshot, spec)
    # The same window on the whole question would bound the cohort's size too, which has no
    # purchase date: refused, not left off that figure alone.
    whole = spec.model_copy(
        update={
            "measures": [
                spec.measures[0],
                spec.measures[1].model_copy(update={"window": None}),
                spec.measures[2],
            ],
            "windows": [window],
        }
    )
    with pytest.raises(PlanRefusal) as refused:
        plan_compiled(snapshot, whole)
    assert refused.value.code == "window.unreachable"


def test_figures_made_after_aggregating_pass_the_firewall_of_a_person_kept_from_a_column():
    from core.query.firewall import DataScope, guard_sql, source_columns

    scope = DataScope(denied_columns=frozenset({"dw.sales.guid"}))
    revenue = Measure(metric="dw.sales.revenue", label="매출")
    for spec in [
        by_country(measures=[revenue, Measure(label="비중", derive=Derived(op="share", of=0))]),
        by_country(top_per_group=TopPerGroup(dimension=0, n=2), offset=5),
        by_country(
            measures=[
                revenue,
                Measure(metric="dw.sales.revenue", label="전", period_shift="previous"),
            ],
            period=JULY,
        ),
    ]:
        sql = plan_compiled(SNAPSHOT, spec).sql
        assert guard_sql(sql, source_columns(SNAPSHOT), scope) == {
            "dw.sales",
            "meta.country",
        }


def test_rows_kept_by_another_table_are_matched_on_the_entity_the_figure_counts():
    def t(name, columns, role="event", key=None):
        return TableKnowledge(
            id=f"g.{name}",
            source_id="s",
            database="g",
            name=name,
            role=role,
            key_columns=key or [],
            columns=[ColumnKnowledge(name=c, type="bigint", role="identifier") for c in columns],
        )

    def join(child, parent, column):
        return JoinKnowledge(
            id=f"{child}->{parent}",
            child_table=f"g.{child}",
            parent_table=f"g.{parent}",
            pairs=[(column, column)],
            cardinality="N:1",
            inner_safe=True,
        )

    snapshot = SNAPSHOT.model_copy(
        update={
            "tables": [
                t("players", ["player_id"], "dimension", ["player_id"]),
                t("games", ["game_id"], "dimension", ["game_id"]),
                t("sessions", ["player_id", "game_id"]),
                t("purchases", ["player_id", "game_id"]),
            ],
            "joins": [
                join(child, parent, f"{parent[:-1]}_id")
                for child in ("sessions", "purchases")
                for parent in ("players", "games")
            ],
            "code_domains": [],
            "metrics": [],
        }
    )
    no_purchase = RowsIn(table="g.purchases", present=False)

    def spec(measure, *memberships):
        return QuerySpec(answerable=True, measures=[measure], rows_in=list(memberships))

    players = Measure(
        aggregation="count_distinct", table="g.sessions", column="player_id", label="플레이어"
    )
    # A count of distinct players with a session: players who never purchased, not games.
    compiled = plan_compiled(snapshot, spec(players, RowsIn(table="g.sessions"), no_purchase))

    assert "purchases에 행이 없는 players만 셌습니다." in texts(compiled.notes)

    # Rows counted, nothing saying whose: asked, not chosen by name.
    rows = Measure(aggregation="count", table="g.sessions", label="세션")
    with pytest.raises(PlanRefusal) as refused:
        plan_compiled(snapshot, spec(rows, no_purchase))
    assert refused.value.code == "rows_in.subject"
    # Named, the subject is chosen: it compiles.
    plan_compiled(snapshot, spec(rows, no_purchase.model_copy(update={"subject": "g.games"})))


def test_before_and_after_a_date_picked_from_another_table_of_the_same_subject():
    from core.query.spec import ColumnRef, Window

    def t(name, columns, role="event", key=None):
        return TableKnowledge(
            id=f"g.{name}",
            source_id="s",
            database="g",
            name=name,
            role=role,
            key_columns=key or [],
            columns=[ColumnKnowledge(name=c, type=ty, role="identifier") for c, ty in columns],
        )

    def join(child, parent, column):
        return JoinKnowledge(
            id=f"{child}->{parent}",
            child_table=f"g.{child}",
            parent_table=f"g.{parent}",
            pairs=[(column, column)],
            cardinality="N:1",
            inner_safe=True,
        )

    snapshot = SNAPSHOT.model_copy(
        update={
            "tables": [
                t("games", [("game_id", "bigint")], "dimension", ["game_id"]),
                t(
                    "sessions",
                    [("game_id", "bigint"), ("session_date", "date"), ("minutes", "double")],
                ),
                t(
                    "patches",
                    [("game_id", "bigint"), ("version", "string"), ("release_date", "date")],
                ),
            ],
            "joins": [join("sessions", "games", "game_id"), join("patches", "games", "game_id")],
            "code_domains": [],
            "metrics": [],
        }
    )

    def around(start, end, **extra):
        return Window(
            column=ColumnRef(table="g.sessions", column="session_date"),
            anchor=ColumnRef(table="g.patches", column="release_date"),
            anchor_pick="latest",
            start_days=start,
            end_days=end,
            **extra,
        )

    def playtime(label, window):
        return Measure(
            aggregation="avg", table="g.sessions", column="minutes", label=label, window=window
        )

    spec = QuerySpec(
        answerable=True,
        measures=[
            playtime("패치 전 7일", around(-7, 0)),
            playtime("패치 후 7일", around(0, 7)),
            Measure(label="변화율", derive=Derived(op="change_rate", of=1, other=0)),
        ],
        filters=[Condition(table="g.sessions", column="game_id", op="=", value="1")],
    )
    compiled = plan_compiled(snapshot, spec)

    # The latest patch of each session's own game, picked beside the rows, not joined.
    'FROM "g"."patches" a0 WHERE a0."game_id" = t1."game_id")'
    assert (
        "패치 전 7일: sessions.session_date이(가) games마다 가장 늦은 patches의 "
        "patches.release_date 전 7일인 행만 셌습니다." in texts(compiled.notes)
    )

    # A version named: that patch's date.
    named = around(
        0, 7, anchor_filters=[Condition(table="g.patches", column="version", op="=", value="7.0")]
    )
    plan_compiled(
        snapshot,
        spec.model_copy(
            update={
                "measures": [playtime("7.0 이후", named)],
            }
        ),
    )


def test_the_time_from_one_date_of_each_subject_to_another_is_aggregated():
    from core.query.spec import Between, DatePoint

    players = TableKnowledge(
        id="g.players",
        source_id="s",
        database="g",
        name="players",
        role="dimension",
        key_columns=["player_id"],
        columns=[
            ColumnKnowledge(name="player_id", type="bigint", role="identifier"),
            ColumnKnowledge(name="country", type="string", role="dimension"),
            ColumnKnowledge(name="signup_date", type="date", role="time"),
        ],
    )
    purchases = TableKnowledge(
        id="g.purchases",
        source_id="s",
        database="g",
        name="purchases",
        role="event",
        columns=[
            ColumnKnowledge(name="player_id", type="bigint", role="identifier"),
            ColumnKnowledge(name="purchase_date", type="date", role="time"),
            ColumnKnowledge(name="paid_at", type="timestamp", role="time"),
        ],
    )
    snapshot = SNAPSHOT.model_copy(
        update={
            "tables": [players, purchases],
            "joins": [
                JoinKnowledge(
                    id="p",
                    child_table="g.purchases",
                    parent_table="g.players",
                    pairs=[("player_id", "player_id")],
                    cardinality="N:1",
                    inner_safe=True,
                )
            ],
            "code_domains": [],
            "metrics": [],
        }
    )
    to_first_purchase = Between(
        start=DatePoint(table="g.players", column="signup_date"),
        end=DatePoint(table="g.purchases", column="purchase_date", pick="earliest"),
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                aggregation="median",
                table="g.players",
                label="첫 결제까지 소요일",
                between=to_first_purchase,
            )
        ],
        dimensions=[Dimension(table="g.players", column="country", label="국가")],
    )
    compiled = plan_compiled(snapshot, spec)

    (
        '(SELECT min(a0."purchase_date") FROM "g"."purchases" a0 '
        'WHERE a0."player_id" = t0."player_id")'
    )
    assert (
        "첫 결제까지 소요일: players.signup_date부터 players마다 가장 이른 purchases의 "
        "purchases.purchase_date까지 일 수를 행마다 계산했습니다."
    ) in texts(compiled.notes)

    hours = to_first_purchase.model_copy(
        update={
            "unit": "hour",
            "end": DatePoint(table="g.purchases", column="paid_at", pick="earliest"),
        }
    )
    plan_compiled(
        snapshot,
        spec.model_copy(
            update={"measures": [spec.measures[0].model_copy(update={"between": hours})]}
        ),
    )


def test_those_with_rows_elsewhere_against_those_without_are_two_groups_never_two_filters():
    refunds = TableKnowledge(
        id="dw.refunds",
        source_id="s",
        database="dw",
        name="refunds",
        role="event",
        columns=[ColumnKnowledge(name="guid", type="string", role="identifier")],
    )
    joins = [
        JoinKnowledge(
            id=name,
            child_table=child,
            parent_table="dw.users",
            pairs=[("guid", "guid")],
            cardinality="N:1",
            inner_safe=True,
        )
        for name, child in (("r", "dw.refunds"), ("s", "dw.sales"))
    ]
    snapshot = SNAPSHOT.model_copy(
        update={"tables": [*SNAPSHOT.tables, refunds], "joins": [*SNAPSHOT.joins, *joins]}
    )
    refunded = RowsIn(table="dw.refunds")
    plan_compiled(
        snapshot,
        by_country(dimensions=[Dimension(table="dw.refunds", label="환불", rows_in=refunded)]),
    )

    # With and without at once leaves nothing: said, not run.
    with pytest.raises(PlanRefusal) as refused:
        plan_compiled(
            snapshot,
            by_country(rows_in=[refunded, refunded.model_copy(update={"present": False})]),
        )
    assert refused.value.code == "rows_in.opposite"
    # Two measures computed alike under two names read as two groups: said, not run.
    revenue = Measure(metric="dw.sales.revenue", label="있음")
    with pytest.raises(PlanRefusal) as refused:
        plan_compiled(
            snapshot, by_country(measures=[revenue, revenue.model_copy(update={"label": "없음"})])
        )
    assert refused.value.code == "measure.duplicate"


def test_a_spec_wrapped_or_out_of_shape_is_unwrapped_or_sent_back_once():
    from core.query.intent import _unwrapped

    good = by_country().model_dump(mode="json")
    assert _unwrapped({"$PARAMETER_NAME": "query", "$PARAMETER_VALUE": good}) == good
    assert _unwrapped({"query": json.dumps(good)}) == good

    def asked(first):
        class Model(FakeModel):
            def converse(self, **request):
                self.spec = first if not self.calls else good
                return super().converse(**request)

        model = Model(good)
        result = answer(
            "국가별 매출",
            SNAPSHOT,
            client=model,
            model_id="m",
            run_sql=lambda *_: result_rows(),
            today=date(2026, 9, 24),
        )
        assert result.status == "answered"
        return model.calls[1]["messages"]

    # Out of shape: sent back with what was wrong, as the call it made and its error.
    again = asked({"answerable": "maybe"})
    assert again[-2]["content"][0]["toolUse"]["input"] == {"answerable": "maybe"}
    assert "QuerySpec 형식이 아니었습니다" in told({"messages": again})
    # The call's bare template, no spec in it: sent back alike, never asked afresh (the
    # same request, which came back a template again).
    template = {"$PARAMETER_NAME": "answerable", "$PARAMETER_NAME2": False}
    again = asked(template)
    assert again[-2]["content"][0]["toolUse"]["input"] == template
    assert again[-1]["content"][0]["toolResult"]["status"] == "error"
    assert "QuerySpec 형식이 아니었습니다" in told({"messages": again})


def test_an_answer_sent_back_that_is_no_call_input_is_its_text_turn():
    from core.query.intent import _sent_back

    cut = '{"answerable": true, "reason": "잘린'
    said, retry = _sent_back(None, cut)
    assert said == {"role": "assistant", "content": [{"text": cut}]}
    assert "QuerySpec 형식이 아니었습니다" in retry["content"][0]["text"]
    assert _sent_back(None, "  ")[0]["content"] == [{"text": "(빈 답)"}]


def test_a_sent_back_call_is_counted_in_the_prompt_size():
    from core.query.context import prompt_text
    from core.query.intent import _sent_back

    sent = _sent_back(by_country(), "없는 지표")
    text = prompt_text({"messages": sent})
    assert "dw.sales.revenue" in text and "없는 지표" in text


PATH_DAY = date(2026, 9, 24)
SHAPE = {"answerable": False, "reason": "표현할 수 없음", "unsupported": "집계한 값을 다시 집계"}


def ask(model, run_sql, later=(), heard=None, question="질문"):
    return answer(
        question,
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=run_sql,
        today=PATH_DAY,
        later=later,
        on_path=heard.append if heard is not None else None,
        on_step=heard.append if heard is not None else None,
    )


def test_a_question_the_spec_cannot_say_goes_to_each_later_path_in_turn():
    tried = []

    def ontop(question, snapshot, periods):
        tried.append("ontop")
        return PathAnswer(status="failed", message="Ontop이 번역하지 못함", source="SELECT ?x")

    def direct(question, snapshot, periods):
        tried.append("direct")
        return PathAnswer(
            status="answered",
            sql="SELECT 1",
            columns=["값"],
            column_types=["bigint"],
            rows=[["1"]],
            notes=["가정"],
        )

    heard: list[str] = []
    result = ask(
        FakeModel(SHAPE),
        lambda *_: result_rows(),
        [Path("ontop", ontop), Path("direct", direct)],
        heard,
    )
    assert (result.status, result.engine, result.rows) == ("answered", "direct", [["1"]])
    # The later path's columns come with its own types, not the spec's.
    assert (result.columns, result.column_types) == (["값"], ["bigint"])
    # The spec is read once (a shape it cannot say is not read again), then each path
    # tries: begun together, heard and read in their order.
    assert sorted(tried) == ["direct", "ontop"]
    assert heard == ["queryspec", "interpret", "ontop", "direct"]
    [spec, by_ontop] = result.fallthrough
    assert (spec.engine, spec.kind, spec.shape) == ("queryspec", "shape", "집계한 값을 다시 집계")
    assert (by_ontop.engine, by_ontop.kind) == ("ontop", "failed")
    assert "가정" in texts(result.notes)


def test_the_later_paths_are_begun_together_and_read_in_their_order():
    # Neither path reads what the other said (Path.run): the model's SQL is not kept
    # waiting on Ontop's run (which held it for tens of seconds).
    import threading

    direct_begun = threading.Event()

    def ontop(question, snapshot, periods):
        # Ends only once the direct path has begun beside it (or after 5 s, alone).
        together = direct_begun.wait(timeout=5)
        return PathAnswer(status="failed", message=f"together={together}")

    def direct(question, snapshot, periods):
        direct_begun.set()
        return PathAnswer(status="answered", sql="SELECT 1", columns=["값"], rows=[["1"]])

    result = ask(
        FakeModel(SHAPE),
        lambda *_: result_rows(),
        [Path("ontop", ontop), Path("direct", direct)],
        [],
    )

    assert (result.status, result.engine) == ("answered", "direct")
    assert [(f.engine, f.reason) for f in result.fallthrough][1:] == [("ontop", "together=True")]


def test_no_later_path_begins_once_the_questions_time_to_start_them_is_spent():
    # Two paths begun together: past start_by neither is asked.
    import time

    ran: list[str] = []

    def path(name):
        def run(question, snapshot, periods):
            ran.append(name)
            return PathAnswer(status="answered", sql="SELECT 1", columns=["값"], rows=[["1"]])

        return Path(name, run)

    result = answer(
        "질문",
        SNAPSHOT,
        client=FakeModel(SHAPE),
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=PATH_DAY,
        later=[path("ontop"), path("direct")],
        start_by=time.monotonic() - 1,
    )

    assert ran == []
    assert [(f.engine, f.kind) for f in result.fallthrough][1:] == [
        ("ontop", "question.out_of_time")
    ]


def test_a_path_begun_beside_the_one_that_answered_is_spent_on_the_answer():
    # Ontop answers while the model's SQL still runs: the answer waits for it and counts
    # its tokens, never drops them.
    import threading
    import time

    ontop_done = threading.Event()
    direct_ended = threading.Event()

    def ontop(question, snapshot, periods):
        ontop_done.set()
        return PathAnswer(
            status="answered",
            sql="SELECT 2",
            columns=["값"],
            column_types=["bigint"],
            rows=[["2"]],
            tokens={"input": 30, "output": 3},
        )

    def direct(question, snapshot, periods):
        ontop_done.wait(timeout=5)
        time.sleep(0.05)  # still running when Ontop's answer is read
        direct_ended.set()
        return PathAnswer(
            status="answered",
            sql="SELECT 1",
            columns=["값"],
            rows=[["1"]],
            tokens={"input": 70, "output": 7},
        )

    before = ask(FakeModel(SHAPE), lambda *_: result_rows(), [], None)
    result = ask(
        FakeModel(SHAPE), lambda *_: result_rows(), [Path("ontop", ontop), Path("direct", direct)]
    )

    assert direct_ended.is_set()
    assert (result.engine, result.rows) == ("ontop", [["2"]])
    for key, spent in {"input": 100, "output": 10}.items():
        assert result.tokens[key] == before.tokens.get(key, 0) + spent


def answering(rows, tokens=None):
    return PathAnswer(
        status="answered",
        sql="SELECT 2",
        columns=["값"],
        column_types=["bigint"],
        rows=rows,
        tokens=tokens or {},
    )


def test_an_answer_whose_runner_bills_the_rest_is_given_while_a_path_still_runs():
    # A path that looks at the data before it writes may run for a minute beside Ontop's
    # five seconds: the answer Ontop gave is not kept from its asker meanwhile.
    import threading

    from core.stopping import SetAside, setting_aside

    given, ended = threading.Event(), threading.Event()

    def direct(question, snapshot, periods):
        assert given.wait(timeout=5)  # only once the answer was given
        ended.set()
        return answering([["1"]], {"input": 70, "output": 7})

    before = ask(FakeModel(SHAPE), lambda *_: result_rows(), [], None)
    aside = SetAside()
    with setting_aside(aside):
        result = ask(
            FakeModel(SHAPE),
            lambda *_: result_rows(),
            [
                Path("ontop", lambda *_: answering([["2"]], {"input": 30, "output": 3})),
                Path("direct", direct),
            ],
        )

    assert not ended.is_set()
    assert (result.engine, result.rows) == ("ontop", [["2"]])
    # Only what had ended by then: the rest is its runner's to bill.
    assert result.tokens == {
        **before.tokens,
        "input": before.tokens["input"] + 30,
        "output": before.tokens["output"] + 3,
    }
    assert not aside.ended(0)
    given.set()
    assert aside.ended(5) and ended.is_set()


def test_a_path_wanted_no_longer_begins_nothing_more_and_only_that_path():
    import threading

    from core.stopping import Cancelled, SetAside, check, setting_aside, unwanted

    began, given, stopped = threading.Event(), threading.Event(), threading.Event()

    def ontop(question, snapshot, periods):
        assert began.wait(timeout=5)
        check(None)  # wanted: it is the path being read
        return answering([["2"]])

    def direct(question, snapshot, periods):
        check(None)
        began.set()
        assert given.wait(timeout=5)
        try:
            check(None)  # as before each model call and each query
        except Cancelled:
            stopped.set()
            raise
        return answering([["1"]])

    aside = SetAside()
    with setting_aside(aside):
        result = ask(
            FakeModel(SHAPE),
            lambda *_: result_rows(),
            [Path("ontop", ontop), Path("direct", direct)],
        )
        # The question goes on: what is asked for its answer after is not stopped.
        assert not unwanted()
        check(None)
    given.set()

    assert result.engine == "ontop"
    assert aside.ended(5) and stopped.is_set()


def test_a_question_that_ends_otherwise_stops_the_paths_beside_and_waits_for_them():
    import threading

    from core.stopping import Cancelled, SetAside, setting_aside, unwanted

    began, ended = threading.Event(), threading.Event()

    def ontop(question, snapshot, periods):
        assert began.wait(timeout=5)
        raise Cancelled  # its asker stopped the question

    def direct(question, snapshot, periods):
        began.set()
        for _ in range(500):
            if unwanted():
                break
            threading.Event().wait(0.01)
        ended.set()
        raise Cancelled

    aside = SetAside()
    with setting_aside(aside), pytest.raises(Cancelled):
        ask(
            FakeModel(SHAPE),
            lambda *_: result_rows(),
            [Path("ontop", ontop), Path("direct", direct)],
        )

    # Ended before the stop is raised, told at once: a stopped question is kept with all it
    # was billed, and none is left to its runner.
    assert ended.is_set() and aside.ended(0)


def test_the_instants_of_an_answer_are_marked_and_a_path_says_how_it_ended():
    from core.query.execution_trace import Trace, tracing

    trace = Trace({})
    with tracing(trace):
        ask(
            FakeModel(SHAPE),
            lambda *_: result_rows(),
            [
                Path("ontop", lambda *_: PathAnswer(status="not_answerable")),
                Path("direct", lambda *_: answering([["1"]])),
            ],
        )

    spans = trace.payload()["spans"]
    assert {s["path"]: s["outcome"] for s in spans if s["kind"] == "path"} == {
        "queryspec": "not_answerable",
        "ontop": "not_answerable",
        "direct": "answered",
    }
    marked = [s for s in spans if s["kind"].startswith("answer.")]
    assert [(s["kind"], s["path"]) for s in marked] == [
        ("answer.ready", "direct"),
        ("answer.chosen", "direct"),
    ]
    assert (marked[1]["outcome"], marked[1]["running"]) == ("answered", [])


def test_a_path_after_one_that_answered_is_not_read():
    def ontop(question, snapshot, periods):
        return PathAnswer(
            status="answered", sql="SELECT 2", columns=["값"], column_types=["bigint"], rows=[["2"]]
        )

    def direct(question, snapshot, periods):
        return PathAnswer(status="answered", sql="SELECT 1", columns=["값"], rows=[["1"]])

    heard: list[str] = []
    result = ask(
        FakeModel(SHAPE),
        lambda *_: result_rows(),
        [Path("ontop", ontop), Path("direct", direct)],
        heard,
    )

    assert (result.status, result.engine, result.rows) == ("answered", "ontop", [["2"]])
    assert heard == ["queryspec", "interpret", "ontop"]


def test_an_answer_the_spec_gives_goes_no_further():
    called = []
    result = ask(
        FakeModel(by_country().model_dump(mode="json")),
        lambda *_: result_rows(),
        [Path("direct", lambda *_: called.append(1) or PathAnswer(status="failed"))],
    )
    assert (result.engine, result.fallthrough, called) == ("queryspec", [], [])


def test_a_spec_answer_is_heard_step_by_step_and_a_spec_that_does_not_compile_is_read_again():
    heard: list[str] = []
    ask(FakeModel(by_country().model_dump(mode="json")), lambda *_: result_rows(), heard=heard)
    assert heard == ["queryspec", "interpret", "query"]

    heard.clear()
    wrong = by_country(measures=[Measure(metric="dw.sales.nothing", label="없는 지표")])
    right = by_country()
    model = FakeModel(wrong.model_dump(mode="json"))
    first = model.converse

    def then_right(**request):
        # The first reading names a metric that does not exist; the second is right.
        if model.calls:
            model.spec = right.model_dump(mode="json")
        return first(**request)

    model.converse = then_right
    ask(model, lambda *_: result_rows(), heard=heard)
    assert heard == ["queryspec", "interpret", "retry", "query"]


def test_figures_all_empty_fall_through_and_when_no_path_answers_the_first_answer_stays():
    empty = QueryResult(
        columns=["d0", "d0_name", "m0"], rows=[["KR", "대한민국", None]], scanned_bytes=0
    )

    def refuses(question, snapshot, periods):
        return PathAnswer(status="not_answerable", message="모름")

    result = ask(
        FakeModel(by_country().model_dump(mode="json")),
        lambda *_: empty,
        [Path("direct", refuses)],
    )
    assert result.engine == "queryspec" and result.rows == [["KR", "대한민국", None]]
    assert [(f.engine, f.kind) for f in result.fallthrough] == [
        ("queryspec", "empty"),
        ("direct", "not_answerable"),
    ]


def test_sql_the_model_writes_is_run_through_the_runner_and_written_again_once():
    sql = 'SELECT country_cd AS "국가", sum(amt) AS "매출" FROM dw.sales GROUP BY 1'
    model = FakeModel({"answerable": True, "sql": sql, "reason": ""})
    ran = []

    def run(table, text):
        ran.append((table, text))
        if len(ran) == 1:
            raise QueryFailed("column not found")
        return QueryResult(
            columns=["국가", "매출"],
            rows=[["KR", "10"]],
            scanned_bytes=7,
            types=("varchar", "decimal(38,2)"),
        )

    got = answer_directly(
        "국가별 매출", SNAPSHOT, client=model, model_id="m", run_sql=run, today=PATH_DAY
    )
    assert got.status == "answered" and got.rows == [["KR", "10"]] and ran[0][0] == "dw.sales"
    # The engine's types of what it ran, one for each column.
    assert got.column_types == ["varchar", "decimal(38,2)"]
    assert "column not found" in told(model.calls[1])
    # The published metrics reach the model as the SQL that computes them.
    assert any("sum(" in m["sql"].lower() for m in catalog(SNAPSHOT)["metrics"])


def test_sql_that_omits_a_rule_is_protected_before_execution():
    from core.knowledge.model import ColumnKnowledge

    sales = SNAPSHOT.tables[0].model_copy(
        update={
            "columns": [
                *SNAPSHOT.tables[0].columns,
                ColumnKnowledge(name="test_yn", type="string", role="code", excludes_rows_when="Y"),
            ]
        }
    )
    snapshot = SNAPSHOT.model_copy(update={"tables": [sales, *SNAPSHOT.tables[1:]]})
    [rule] = catalog(snapshot)["tables"][0]["rules"]
    assert 't."test_yn"' in rule
    model = FakeModel({"answerable": True, "sql": 'SELECT sum(amt) AS "매출" FROM dw.sales'})
    got = answer_directly(
        "매출",
        snapshot,
        client=model,
        model_id="m",
        run_sql=lambda *_: QueryResult(columns=["매출"], rows=[["1"]], scanned_bytes=0),
        today=PATH_DAY,
    )
    assert "test_yn" in got.sql and "'Y'" in got.sql and "WHERE" in got.sql
    assert not any("SQL에 보이지 않습니다" in n for n in got.notes)


def test_a_share_within_the_only_breakdown_is_sent_back_and_a_cut_answer_says_so():
    revenue = Measure(metric="dw.sales.revenue", label="매출")
    with pytest.raises(PlanRefusal) as refused:
        plan_compiled(
            SNAPSHOT,
            by_country(
                measures=[
                    revenue,
                    Measure(label="비중", derive=Derived(op="share", of=0, within=0)),
                ]
            ),
        )
    assert refused.value.code == "derive.within_whole"

    def asked(spec: QuerySpec, rows: int):
        many = QueryResult(
            columns=["d0", "d0_name", "m0"], rows=[["KR", "대한민국", "1"]] * rows, scanned_bytes=0
        )
        return answer(
            "국가별 매출",
            SNAPSHOT,
            client=FakeModel(spec.model_dump(mode="json")),
            model_id="m",
            run_sql=lambda *_: many,
            today=date(2026, 9, 24),
        )

    # One row beyond those an answer shows came back: there were more.
    result = asked(by_country(), ROWS_SHOWN + 1)
    assert len(result.rows) == ROWS_SHOWN
    assert any(f"{ROWS_SHOWN}행에서 잘렸습니다" in n for n in texts(result.notes))
    # The top two asked are the answer, not a cut one.
    result = asked(by_country(top=Top(n=2)), 2)
    assert not any("잘렸습니다" in n for n in texts(result.notes))


def _median_over_users() -> QuerySpec:
    from core.query.spec import InnerQuery

    per_user = InnerQuery(
        measures=[Measure(metric="dw.sales.revenue", label="대상별 매출")],
        dimensions=[
            Dimension(table="dw.sales", column="guid", label="대상"),
            Dimension(table="dw.sales", column="country_cd", label="국가"),
        ],
        period=JULY,
    )
    return QuerySpec(
        answerable=True,
        over=per_user,
        measures=[Measure(aggregation="median", table="over", column="m0", label="중앙값")],
        dimensions=[Dimension(table="over", column="d1", label="국가")],
    )


def test_an_outer_breakdown_by_an_inner_code_shows_the_code_s_name():
    assert plan_compiled(SNAPSHOT, _median_over_users()).name_columns == {"d0": "country_ko_nm"}


def test_a_query_over_another_aggregates_the_rows_the_inner_one_made():
    spec = _median_over_users()
    compiled = plan_compiled(SNAPSHOT, spec)
    # The inner query keeps the knowledge's rules: the metric's filter, the period.
    said = texts([*compiled.head, *compiled.notes])
    assert any(n.startswith("먼저 대상, 국가마다 대상별 매출을(를) 구한 뒤") for n in said)

    # How many subjects fall in each range of their totals, kept to those above a line.
    ranges = spec.model_copy(
        update={
            "measures": [Measure(aggregation="count", table="over", label="대상 수")],
            "dimensions": [Dimension(table="over", column="m0", label="매출 구간", bins=[10, 100])],
            "filters": [Condition(table="over", column="m0", op=">", value="0")],
        }
    )
    plan_compiled(SNAPSHOT, ranges)

    with pytest.raises(PlanRefusal, match=r"^spec\.over_dimension:"):
        plan_compiled(
            SNAPSHOT,
            spec.model_copy(
                update={"dimensions": [Dimension(table="over", column="d7", label="x")]}
            ),
        )
    # Over it, figures derived after: each range's share of subjects within its country.
    share = spec.model_copy(
        update={
            "measures": [
                Measure(aggregation="count", table="over", label="대상 수"),
                Measure(label="비중", derive=Derived(op="share", of=0, within=0)),
            ],
            "dimensions": [
                Dimension(table="over", column="d1", label="국가"),
                Dimension(table="over", column="m0", label="매출 구간", bins=[100]),
            ],
        }
    )
    plan_compiled(SNAPSHOT, share)


def test_a_figure_moved_in_time_over_an_inner_query_is_refused_not_read_unmoved():
    # The inner result has no period to move: read over the inner query's own period, the
    # moved figure was the unmoved one (live since phase 1, which refused it, went).
    moved = _median_over_users().model_copy(
        update={
            "period": JULY,
            "measures": [
                Measure(aggregation="count", table="over", label="n"),
                Measure(aggregation="count", table="over", label="전", period_shift="previous"),
            ],
        }
    )
    with pytest.raises(PlanRefusal) as refused:
        plan_compiled(SNAPSHOT, moved)
    assert refused.value.code == "shift.over_unsupported"


def test_a_key_pointing_at_a_parent_is_that_parents_axis_for_another_table():
    def t(name, columns):
        return TableKnowledge(
            id=f"g.{name}",
            source_id="s",
            database="g",
            name=name,
            role="event",
            columns=[ColumnKnowledge(name=c, type=ty, role="measure") for c, ty in columns],
        )

    def join(child):
        return JoinKnowledge(
            id=child,
            child_table=f"g.{child}",
            parent_table="g.games",
            pairs=[("game_id", "game_id")],
            cardinality="N:1",
            inner_safe=True,
        )

    snapshot = SNAPSHOT.model_copy(
        update={
            "tables": [
                t("games", [("game_id", "bigint")]),
                t("purchases", [("game_id", "bigint"), ("amount", "double")]),
                t("campaigns", [("game_id", "bigint"), ("spend", "double")]),
            ],
            "joins": [join("purchases"), join("campaigns")],
            "code_domains": [],
            "metrics": [],
        }
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(aggregation="sum", table="g.purchases", column="amount", label="매출"),
            Measure(aggregation="sum", table="g.campaigns", column="spend", label="광고비"),
        ],
        dimensions=[Dimension(table="g.purchases", column="game_id", label="게임")],
    )
    plan_compiled(snapshot, spec)
    # The campaigns read their game through their own join, not the purchases' column.


def test_figures_all_empty_are_read_once_more_before_another_path_tries():
    empty = QueryResult(
        columns=["d0", "d0_name", "m0"], rows=[["KR", "대한민국", None]], scanned_bytes=0
    )
    ran = []

    def run(*_):
        ran.append(1)
        return empty if len(ran) == 1 else result_rows()

    model = FakeModel(by_country().model_dump(mode="json"))
    result = answer(
        "국가별 매출", SNAPSHOT, client=model, model_id="m", run_sql=run, today=date(2026, 9, 24)
    )
    assert result.status == "answered" and result.fallthrough == [] and len(model.calls) == 2
    assert "수치가 모두 비었습니다" in told(model.calls[1])


def test_a_breakdown_by_a_tables_own_key_shows_the_name_it_holds_beside_it():
    guilds = TableKnowledge(
        id="g.guilds",
        source_id="s",
        database="g",
        name="guilds",
        role="dimension",
        key_columns=["guild_id"],
        names={"guild_id": "guild_name"},
        columns=[
            ColumnKnowledge(name="guild_id", type="bigint", role="identifier"),
            ColumnKnowledge(name="guild_name", type="string", role="attribute"),
            ColumnKnowledge(name="member_count", type="bigint", role="measure"),
        ],
    )
    snapshot = SNAPSHOT.model_copy(
        update={"tables": [guilds], "joins": [], "code_domains": [], "metrics": []}
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(aggregation="max", table="g.guilds", column="member_count", label="인원")
        ],
        dimensions=[Dimension(table="g.guilds", column="guild_id", label="길드")],
    )
    compiled = plan_compiled(snapshot, spec)
    assert compiled.name_columns == {"d0": "guild_name"}
    # By the name itself: nothing beside it.
    spec.model_copy(
        update={"dimensions": [Dimension(table="g.guilds", column="guild_name", label="길드")]}
    )


def test_a_doubted_answer_is_read_again_by_the_spec_first_and_an_unsure_reader_lets_it_be():
    class Model(FakeModel):
        def __init__(self, verdicts):
            super().__init__(by_country().model_dump(mode="json"))
            self.verdicts = list(verdicts)

        def converse(self, **request):
            if request["toolConfig"]["tools"][0]["toolSpec"]["name"] == "record_review":
                self.calls.append(request)
                verdict = self.verdicts.pop(0) if self.verdicts else {"answers": True}
                return {"output": {"message": {"content": [{"toolUse": {"input": verdict}}]}}}
            return super().converse(**request)

    later = [Path("direct", lambda *_: PathAnswer(status="answered", columns=["v"], rows=[["9"]]))]
    doubt = {"answers": False, "problem": "건별 금액의 중앙값이지 대상별 합계가 아닙니다"}

    def ask_with(verdicts):
        model = Model(verdicts)
        return model, answer(
            "국가별 매출",
            SNAPSHOT,
            client=model,
            model_id="m",
            run_sql=lambda *_: result_rows(),
            today=date(2026, 9, 24),
            later=later,
            check=True,
        )

    # Doubted once: the spec engine reads the question again with the doubt, and its new
    # reading holds; no later path is tried.
    model, reread = ask_with([doubt])
    assert (reread.engine, reread.spec_engine, reread.fallthrough) == ("queryspec", "llm", [])
    retry = told(model.calls[2])
    assert "건별 금액의 중앙값이지 대상별 합계가 아닙니다" in retry
    # Doubted again: then it goes on like any other.
    _, moved = ask_with([doubt, doubt])
    assert moved.engine == "direct"
    [fell] = moved.fallthrough
    assert (fell.kind, fell.reason) == ("doubted", "건별 금액의 중앙값이지 대상별 합계가 아닙니다")
    # A doubt that names nothing, or a reply out of shape, lets the answer be.
    for verdict in ({"answers": False, "problem": ""}, {"nonsense": 1}, {"answers": True}):
        _, kept = ask_with([verdict])
        assert (kept.engine, kept.fallthrough) == ("queryspec", [])


def test_a_question_the_knowledge_does_not_hold_goes_to_no_later_path():
    called = []
    # Refused for a column it names that the catalog lacks (catalog_lacks): final. One
    # naming nothing goes on (test_refusal_routing).
    refused = {
        "answerable": False,
        "reason": "환불 사유를 담은 컬럼이 없습니다.",
        "refused_for": "data",
        "lacks": ["dw.sales.refund_reason"],
    }
    result = ask(
        FakeModel(refused),
        lambda *_: result_rows(),
        [Path("direct", lambda *_: called.append(1) or PathAnswer(status="answered"))],
    )
    assert (result.status, result.message) == (
        "not_answerable",
        "환불 사유를 담은 컬럼이 없습니다.",
    )
    assert [f.kind for f in result.fallthrough] == ["not_answerable"] and called == []


def test_the_spec_is_written_by_the_engine_the_deployment_chose():
    from core.query.engines import ENGINES, Authored, spec_engine

    class Fixed:
        name = "fixed"

        def author(self, request):
            return Authored(by_country(), {"input": 1})

    ENGINES["fixed"] = lambda client, model_id: Fixed()
    try:
        engine = spec_engine("fixed", client=None, model_id="m")
        result = answer(
            "국가별 매출",
            SNAPSHOT,
            client=None,
            model_id="m",
            run_sql=lambda *_: result_rows(),
            today=date(2026, 9, 24),
            engine=engine,
        )
    finally:
        del ENGINES["fixed"]
    assert (result.status, result.spec_engine, result.tokens) == ("answered", "fixed", {"input": 1})
    with pytest.raises(ValueError, match="llm"):
        spec_engine("nothing", client=None, model_id="m")


def test_a_later_paths_answer_is_read_too_and_a_doubted_one_stands_only_for_want_of_another():
    shape = {"answerable": False, "reason": "못 함", "unsupported": "재집계"}

    class Model(FakeModel):
        def __init__(self, verdicts):
            super().__init__(shape)
            self.verdicts = list(verdicts)

        def converse(self, **request):
            if request["toolConfig"]["tools"][0]["toolSpec"]["name"] == "record_review":
                self.calls.append(request)
                verdict = self.verdicts.pop(0)
                return {"output": {"message": {"content": [{"toolUse": {"input": verdict}}]}}}
            return super().converse(**request)

    counts = PathAnswer(status="answered", source="SELECT ?x", columns=["n"], rows=[["3"]])
    ratio = PathAnswer(status="answered", columns=["r"], rows=[["0.5"]])
    doubt = {"answers": False, "problem": "비율이 아니라 건수입니다"}

    def ask_with(verdicts, direct):
        return answer(
            "비율",
            SNAPSHOT,
            client=Model(verdicts),
            model_id="m",
            run_sql=lambda *_: result_rows(),
            today=date(2026, 9, 24),
            later=[Path("ontop", lambda *_: counts), Path("direct", lambda *_: direct)],
            check=True,
        )

    # Ontop's counts are doubted: the next path's ratio answers.
    moved = ask_with([doubt, {"answers": True}], ratio)
    assert (moved.engine, moved.rows) == ("direct", [["0.5"]])
    assert [(f.engine, f.kind) for f in moved.fallthrough] == [
        ("queryspec", "shape"),
        ("ontop", "doubted"),
    ]
    # No path after answers: the doubted one stands, its doubt said.
    kept = ask_with([doubt], PathAnswer(status="not_answerable", message="모름"))
    assert (kept.status, kept.engine, kept.rows) == ("answered", "ontop", [["3"]])
    assert ("ontop", "doubted") in [(f.engine, f.kind) for f in kept.fallthrough]


def test_an_answer_doubted_in_a_difference_never_found_right_is_refused_with_its_doubt():
    """A condition missing or extra, or another figure: no doubted answer of these was found
    right, so the answer the cascade would serve doubted is refused with the doubt instead,
    its SQL kept. A doubt of another kind (a period) still stands for want of another."""

    class Model(FakeModel):
        def __init__(self, verdicts):
            super().__init__(by_country().model_dump(mode="json"))
            self.verdicts = list(verdicts)

        def converse(self, **request):
            if request["toolConfig"]["tools"][0]["toolSpec"]["name"] == "record_review":
                self.calls.append(request)
                verdict = self.verdicts.pop(0) if self.verdicts else {"answers": True}
                return {"output": {"message": {"content": [{"toolUse": {"input": verdict}}]}}}
            return super().converse(**request)

    none = PathAnswer(status="not_answerable", message="모름")
    figure = {"answers": False, "problem": "건수이지 비율이 아닙니다", "kind": "figure",
              "stated": "비율"}  # fmt: skip

    def ask_with(verdicts, later):
        return answer(
            "국가별 매출",
            SNAPSHOT,
            client=Model(verdicts),
            model_id="m",
            run_sql=lambda *_: result_rows(),
            today=date(2026, 9, 24),
            later=later,
            check=True,
        )

    for later in ([Path("direct", lambda *_: none)], []):
        refused = ask_with([figure, figure], later)
        assert (refused.status, refused.rows, refused.columns) == ("not_answerable", [], [])
        assert refused.refusal == Refusal(
            code="review.figure", params={"stated": "비율", "problem": "건수이지 비율이 아닙니다"}
        )
        assert refused.message == (
            "답을 질문과 대조해 보니 질문이 묻는 것과 다른 수치를 계산했습니다: "
            "건수이지 비율이 아닙니다"
        )
        assert refused.sql and refused.fallthrough[0].difference == "figure"
    period = {**figure, "kind": "period", "stated": "지난달"}
    assert ask_with([period, period], [Path("direct", lambda *_: none)]).status == "answered"
    # A later path's answer kept doubted is refused alike.
    shape = {"answerable": False, "reason": "못 함", "unsupported": "재집계"}
    counts = PathAnswer(status="answered", columns=["n"], rows=[["3"]])
    missing = {"answers": False, "problem": "첫 결제만 세지 않음", "kind": "condition_missing",
               "stated": "처음 결제한", "column": "dw.sales.first_yn"}  # fmt: skip
    model = Model([missing])
    model.spec = shape
    kept = answer(
        "처음 결제한 유저 수",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=date(2026, 9, 24),
        later=[Path("ontop", lambda *_: counts)],
        check=True,
    )
    assert (kept.status, kept.engine, kept.refusal.code) == (
        "not_answerable",
        "ontop",
        "review.condition_missing",
    )


def test_an_extra_condition_is_refused_only_when_it_is_surely_no_rule_the_answer_applied():
    from core.query.answer import refused_by_doubt
    from core.query.path import Fallthrough
    from core.query.read import Read, ReadRule

    def extra(column: str) -> Fallthrough:
        return Fallthrough(engine="queryspec", kind="doubted", reason="테스트 제외 조건",
                           difference="condition_extra", column=column)  # fmt: skip

    def read(*rules: ReadRule) -> Read:
        return Read(knowledge_version=1, tables=[], rules=list(rules))

    test_rows = ReadRule(how="excluded", table="dw.sales", column="test_yn", value="Y")
    banned = ReadRule(how="inherited", table="dw.users", column="banned_yn", value="Y")
    # A rule the answer applied, however much of its name the doubt writes: served.
    for column in ("dw.sales.test_yn", "sales.test_yn", '"dw"."sales"."TEST_YN"', "test_yn"):
        assert refused_by_doubt(extra(column), read(test_rows, banned)) is None, column
    # Surely none of its rules: refused.
    refusal = refused_by_doubt(extra("dw.sales.channel"), read(test_rows, banned))
    assert refusal is not None and refusal.code == "review.condition_extra"
    assert refused_by_doubt(extra("dw.sales.channel"), read()) is not None
    # What the gate cannot tell from a rule is served with its doubt: no column named, a
    # hidden rule, SQL that says nothing of its rules.
    assert refused_by_doubt(extra(""), read(test_rows)) is None
    assert refused_by_doubt(extra("dw.sales.channel"), read(ReadRule(how="hidden"))) is None
    unsaid = Read(knowledge_version=1, tables=[], rules=None)
    assert refused_by_doubt(extra("dw.sales.channel"), unsaid) is None
    assert refused_by_doubt(extra("dw.sales.channel"), None) is None
    # A missing condition or another figure needs no column; a period is never refused.
    for kind, refused in (("condition_missing", True), ("figure", True), ("period", False)):
        doubt = extra("").model_copy(update={"difference": kind})
        assert (refused_by_doubt(doubt, None) is not None) is refused, kind
    assert refused_by_doubt(None, None) is None


def test_a_later_paths_rows_past_those_shown_are_cut_before_they_are_read_or_kept():
    from core.query.spec import ROWS_SHOWN

    shape = {"answerable": False, "reason": "못 함", "unsupported": "재집계"}

    class Model(FakeModel):
        def converse(self, **request):
            if request["toolConfig"]["tools"][0]["toolSpec"]["name"] == "record_review":
                self.calls.append(request)
                reviewed.append(json.loads(request["messages"][0]["content"][0]["text"]))
                return {
                    "output": {"message": {"content": [{"toolUse": {"input": {"answers": True}}}]}}
                }
            return super().converse(**request)

    def ask_with(n):
        reviewed.clear()
        many = PathAnswer(status="answered", columns=["n"], rows=[[str(i)] for i in range(n)])
        return answer(
            "모든 유저",
            SNAPSHOT,
            client=Model(shape),
            model_id="m",
            run_sql=lambda *_: result_rows(),
            today=date(2026, 9, 24),
            later=[Path("direct", lambda *_: many)],
            check=True,
        )

    reviewed: list = []
    cut = ask_with(ROWS_SHOWN + 1)
    assert cut.rows == [[str(i)] for i in range(ROWS_SHOWN)]
    # Its SQL read no table known: the rows are not counted, said as more than shown.
    assert [n.code for n in cut.notes] == ["answer.truncated", "answer.rows_uncounted"]
    assert cut.total_rows is None
    # The reviewer is told the rows were cut, as the reader is.
    assert reviewed[0]["notes"] == [cut.notes[0].text]
    whole = ask_with(ROWS_SHOWN)
    assert len(whole.rows) == ROWS_SHOWN and whole.notes == []


def test_a_later_path_s_own_limit_at_the_rows_shown_is_a_cut_and_counted():
    """A model's SQL writing LIMIT 1000 (the rows shown) that comes back 1,000 rows is not
    read as whole, its answer "at least 1,000", never counted: a limit of its own at just
    the rows shown is the screen's cap, cut, counted without it."""
    from core.query.read import Read, ReadTable
    from core.query.spec import ROWS_SHOWN

    shape = {"answerable": False, "reason": "못 함", "unsupported": "재집계"}
    ran: list[str] = []
    sql = f"SELECT id FROM dw.users ORDER BY id LIMIT {ROWS_SHOWN}"

    def run_sql(_table, written, *_args, **_kwargs):
        ran.append(written)
        return QueryResult(["row_count"], [["7755"]], 0)

    def ask_with(written, n):
        rows = PathAnswer(
            status="answered", sql=written, columns=["id"], rows=[[str(i)] for i in range(n)],
            read=Read(knowledge_version=3, tables=[ReadTable(id="dw.users", label="유저")]),
        )  # fmt: skip
        return answer(
            "모든 유저", SNAPSHOT, client=FakeModel(shape), model_id="m", run_sql=run_sql,
            today=date(2026, 9, 24), later=[Path("direct", lambda *_: rows)],
        )  # fmt: skip

    cut = ask_with(sql, ROWS_SHOWN)
    assert "answer.truncated" in [n.code for n in cut.notes], cut.notes
    assert cut.total_rows == 7755
    assert ran and "LIMIT" not in ran[-1].upper() and ran[-1].upper().startswith("SELECT COUNT")
    # A top n of its own the question asked, or fewer rows than its limit: whole.
    ran.clear()
    top = ask_with("SELECT id FROM dw.users ORDER BY id LIMIT 5", 5)
    assert "answer.truncated" not in [n.code for n in top.notes] and not ran
    short = ask_with(sql, ROWS_SHOWN - 1)
    assert "answer.truncated" not in [n.code for n in short.notes] and not ran


def test_a_value_that_does_not_fit_its_column_is_sent_back_not_raised():
    from core.query.spec import Condition as Filter_

    spec = by_country(filters=[Filter_(table="dw.sales", column="amt", op="=", value="<UNKNOWN>")])
    with pytest.raises(PlanRefusal) as refused:
        plan_compiled(SNAPSHOT, spec)
    assert refused.value.code == "filter.value_type"


def test_a_message_that_is_not_about_the_data_is_replied_to_and_goes_no_further():
    called = []
    result = answer(
        "안녕",
        SNAPSHOT,
        client=FakeModel({"answerable": False, "chat": "안녕하세요. 데이터에 대해 물어보세요."}),
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=date(2026, 9, 24),
        later=[Path("direct", lambda *_: called.append(1) or PathAnswer(status="failed"))],
        check=True,
    )
    assert (result.status, result.message) == ("chat", "안녕하세요. 데이터에 대해 물어보세요.")
    assert (result.fallthrough, called) == ([], [])


def test_the_first_row_of_each_subject_is_read_for_its_value_and_grouped_on():
    from core.query.spec import InnerQuery

    first_country = InnerQuery(
        measures=[
            Measure(
                aggregation="first",
                table="dw.sales",
                column="country_cd",
                by="payment_time",
                label="첫 결제 국가",
            )
        ],
        dimensions=[Dimension(table="dw.sales", column="guid", label="대상")],
    )
    spec = QuerySpec(
        answerable=True,
        over=first_country,
        measures=[Measure(aggregation="count", table="over", label="대상 수")],
        dimensions=[Dimension(table="over", column="m0", label="첫 결제 국가")],
    )
    plan_compiled(SNAPSHOT, spec)
    # A string, not a number: a condition on it is written as text.
    spec.model_copy(update={"filters": [Condition(table="over", column="m0", op="=", value="KR")]})
    with pytest.raises(PlanRefusal) as refused:
        plan_compiled(
            SNAPSHOT,
            spec.model_copy(
                update={
                    "over": first_country.model_copy(
                        update={
                            "measures": [first_country.measures[0].model_copy(update={"by": None})]
                        }
                    )
                }
            ),
        )
    assert refused.value.code == "measure.by"


def test_rows_during_another_tables_periods_are_counted_with_that_periods_columns():
    from core.query.spec import ColumnRef, During

    def t(name, columns, key=None):
        return TableKnowledge(
            id=f"g.{name}",
            source_id="s",
            database="g",
            name=name,
            role="event",
            key_columns=key or [],
            columns=[ColumnKnowledge(name=c, type=ty, role="dimension") for c, ty in columns],
        )

    def join(child):
        return JoinKnowledge(
            id=child,
            child_table=f"g.{child}",
            parent_table="g.games",
            pairs=[("game_id", "game_id")],
            cardinality="N:1",
            inner_safe=True,
        )

    snapshot = SNAPSHOT.model_copy(
        update={
            "tables": [
                t("games", [("game_id", "bigint")], ["game_id"]),
                t("purchases", [("game_id", "bigint"), ("paid_on", "date"), ("amount", "double")]),
                t(
                    "events",
                    [
                        ("game_id", "bigint"),
                        ("kind", "string"),
                        ("starts", "date"),
                        ("ends", "date"),
                    ],
                ),
            ],
            "joins": [join("purchases"), join("events")],
            "code_domains": [],
            "metrics": [],
        }
    )
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(aggregation="sum", table="g.purchases", column="amount", label="매출")],
        dimensions=[Dimension(table="g.events", column="kind", label="이벤트 종류")],
        during=During(
            column=ColumnRef(table="g.purchases", column="paid_on"),
            table="g.events",
            start="starts",
            end="ends",
            filters=[Condition(table="g.events", column="kind", op="!=", value="test")],
        ),
    )
    compiled = plan_compiled(snapshot, spec)

    assert any("기간마다 한 번씩" in n for n in texts(compiled.notes))


def test_a_list_the_model_wrote_as_json_text_is_read_as_the_list():
    from core.query.shapes import write_probes

    wrapped = {"probes": json.dumps({"probes": [{"shape": "total", "question": "국가별 건수"}]})}
    assert write_probes({}, FakeModel(wrapped), "m") == {"total": "국가별 건수"}


class AnswersInTurn:
    """A model answering each call with the next of its tool inputs."""

    def __init__(self, *answers: dict):
        self.answers = list(answers)
        self.calls: list[dict] = []

    def converse(self, **request):
        self.calls.append(request)
        answer = self.answers[min(len(self.calls), len(self.answers)) - 1]
        return {"output": {"message": {"content": [{"toolUse": {"input": answer}}]}}}


def test_probes_the_model_answered_out_of_shape_are_asked_again_once_with_the_error():
    from core.query.shapes import write_probes

    malformed = {"probes": [{"shace": "total", "question": "국가별 건수"}]}
    valid = {"probes": [{"shape": "total", "question": "국가별 건수"}]}
    model = AnswersInTurn(malformed, valid)
    assert write_probes({}, model, "m") == {"total": "국가별 건수"}
    assert len(model.calls) == 2
    first, retry = model.calls[0]["messages"], model.calls[1]["messages"]
    assert retry[: len(first)] == first
    assert retry[len(first)]["role"] == "assistant"
    assert "shace" in retry[len(first)]["content"][0]["text"]
    said = retry[-1]["content"][0]["text"]
    assert retry[-1]["role"] == "user" and "shape" in said and "Field required" in said


def test_probes_out_of_shape_twice_are_none_and_the_model_is_asked_no_third_time():
    from core.query.shapes import write_probes

    model = AnswersInTurn({"probes": [{"shace": "total"}]})
    assert write_probes({}, model, "m") == {}
    assert len(model.calls) == 2


def test_probes_in_shape_are_asked_once():
    from core.query.shapes import write_probes

    model = AnswersInTurn({"probes": [{"shape": "total", "question": "국가별 건수"}]})
    assert write_probes({}, model, "m") == {"total": "국가별 건수"}
    assert len(model.calls) == 1


def alike(table, column, other_table, other_column):
    """Values the analysis measured to be the same subject's in two tables."""
    from core.knowledge.model import SharedAxis

    return SharedAxis(
        id=f"{table}.{column}~{other_table}.{other_column}",
        table=table,
        column=column,
        other_table=other_table,
        other_column=other_column,
        shared=40,
        overlap=0.9,
    )


@pytest.mark.xfail(strict=True, reason=UNIT_J)
def test_a_list_of_which_ones_and_rows_matched_on_values_measured_the_same():
    refunds = TableKnowledge(
        id="dw.refunds",
        source_id="s",
        database="dw",
        name="refunds",
        role="event",
        columns=[ColumnKnowledge(name="guid", type="string", role="identifier")],
    )
    snapshot = SNAPSHOT.model_copy(
        update={
            "tables": [*SNAPSHOT.tables, refunds],
            "shared_domains": [alike("dw.refunds", "guid", "dw.sales", "guid")],
        }
    )
    # Which ones: the breakdown's values, listed, kept to those with no refund.
    spec = QuerySpec(
        answerable=True,
        dimensions=[Dimension(table="dw.sales", column="guid", label="대상")],
        rows_in=[RowsIn(table="dw.refunds", present=False)],
    )
    plan_compiled(snapshot, spec)

    # No join between sales and refunds: the guid measured the same subject's. Named
    # alike alone, nothing ties them.
    unmeasured = snapshot.model_copy(update={"shared_domains": []})
    with pytest.raises(PlanRefusal, match="이을 키가 없습니다"):
        plan_compiled(unmeasured, spec)

    # A date written as text that is no date ("_") reads as none, not as a failed query.
    from core.query.dates import as_day
    from core.sqltree import column, render

    day = render(as_day(SALES, "payment_time", column(None, "x"))).lower()
    # Each way of reading it (2026-07-01..., 20260701) is tried, and none is forced.
    assert day.startswith("coalesce(try(") and day.count("try(") == 2 and "substr(cast(" in day


def test_the_share_of_subjects_past_a_line_counts_them_on_the_numerator_alone():
    from core.query.spec import InnerQuery

    per_user = InnerQuery(
        measures=[Measure(metric="dw.sales.revenue", label="대상별 매출")],
        dimensions=[Dimension(table="dw.sales", column="guid", label="대상")],
    )
    spec = QuerySpec(
        answerable=True,
        over=per_user,
        measures=[
            Measure(
                aggregation="count",
                table="over",
                label="100 넘는 대상",
                filters=[Condition(table="over", column="m0", op=">", value="100")],
            ),
            Measure(aggregation="count", table="over", label="전체 대상"),
            Measure(label="비율", derive=Derived(op="ratio", of=0, other=1)),
        ],
    )
    plan_compiled(SNAPSHOT, spec)


@pytest.mark.xfail(strict=True, reason=UNIT_J)
def test_of_several_identifiers_measured_alike_the_one_keying_an_entity_ties_the_tables():
    refunds = TableKnowledge(
        id="dw.refunds",
        source_id="s",
        database="dw",
        name="refunds",
        role="event",
        columns=[
            ColumnKnowledge(name="guid", type="string", role="identifier"),
            ColumnKnowledge(name="order_id", type="string", role="identifier"),
        ],
    )
    sales = SALES.model_copy(
        update={
            "columns": [
                *SALES.columns,
                ColumnKnowledge(name="order_id", type="string", role="identifier"),
            ]
        }
    )
    to_users = JoinKnowledge(
        id="u",
        child_table="dw.sales",
        parent_table="dw.users",
        pairs=[("guid", "guid")],
        cardinality="N:1",
        inner_safe=True,
    )
    snapshot = SNAPSHOT.model_copy(
        update={
            "tables": [sales, *SNAPSHOT.tables[1:], refunds],
            "joins": [*SNAPSHOT.joins, to_users],
            "shared_domains": [
                alike("dw.refunds", "guid", "dw.sales", "guid"),
                alike("dw.refunds", "order_id", "dw.sales", "order_id"),
            ],
        }
    )
    kept = by_country(rows_in=[RowsIn(table="dw.refunds", present=False)])
    plan_compiled(snapshot, kept)
    # With nothing to tell them apart, it asks.
    alone = snapshot.model_copy(update={"joins": SNAPSHOT.joins})
    with pytest.raises(PlanRefusal, match="식별자가 여럿"):
        plan_compiled(alone, kept)


def test_a_month_so_far_is_set_against_the_same_days_of_the_month_before():
    spec = by_country(
        measures=[
            Measure(metric="dw.sales.revenue", label="이번 달"),
            Measure(metric="dw.sales.revenue", label="지난달", period_shift="previous"),
        ],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 20)),
    )
    plan_compiled(SNAPSHOT, spec)


def test_periods_without_rows_are_filled_with_zero_and_carried_by_running_totals():
    daily = Dimension(
        table="dw.sales", column="payment_time", label="일", time_grain="day", fill=True
    )
    revenue = Measure(metric="dw.sales.revenue", label="매출")
    spec = QuerySpec(
        answerable=True,
        measures=[revenue, Measure(label="누적", derive=Derived(op="running_total", of=0))],
        dimensions=[daily],
        period=JULY,
    )
    plan_compiled(SNAPSHOT, spec)
    # With no period, from the first period the rows hold to the last.
    plan_compiled(SNAPSHOT, spec.model_copy(update={"period": None}))
    # With another breakdown too: every group has every day (test_query_semantics).
    plan_compiled(
        SNAPSHOT,
        spec.model_copy(
            update={
                "dimensions": [
                    daily,
                    Dimension(table="dw.sales", column="country_cd", label="국가"),
                ]
            }
        ),
    )


def test_the_time_between_each_subjects_consecutive_rows_is_aggregated():
    from core.query.spec import Gap

    spec = by_country(
        measures=[
            Measure(
                aggregation="avg",
                table="dw.sales",
                label="결제 간 평균 일수",
                gap=Gap(by="payment_time", per="guid"),
            )
        ]
    )
    compiled = plan_compiled(SNAPSHOT, spec)

    'try(date(substr(CAST(g."payment_time" AS VARCHAR), 1, 10)))'
    assert any("직전 행부터" in n for n in texts(compiled.notes))


def test_of_each_months_subjects_those_back_the_month_after_are_counted():
    from core.query.spec import ColumnRef, RowsIn

    subjects = Measure(aggregation="count_distinct", table="dw.sales", column="guid", label="활동")
    back = subjects.model_copy(
        update={
            "label": "다음 달에도",
            "rows_in": [
                RowsIn(
                    table="dw.sales",
                    date="payment_time",
                    of=ColumnRef(table="dw.sales", column="payment_time"),
                )
            ],
        }
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            subjects,
            back,
            Measure(label="유지율", derive=Derived(op="ratio", of=1, other=0)),
        ],
        dimensions=[
            Dimension(table="dw.sales", column="payment_time", label="월", time_grain="month")
        ],
    )
    compiled = plan_compiled(SNAPSHOT, spec)

    'try(date(substr(CAST("payment_time" AS VARCHAR), 1, 10)))'
    assert any("1달 뒤에 행이 있는 대상만" in n for n in texts(compiled.notes))


def test_a_funnel_counts_the_subjects_reaching_each_step_after_the_one_before():
    from core.query.spec import Funnel, Step

    def step(label, value):
        return Step(
            label=label,
            filters=[Condition(table="dw.sales", column="user_type_cd", op="=", value=value)],
        )

    spec = QuerySpec(
        answerable=True,
        funnel=Funnel(
            table="dw.sales",
            subject="guid",
            time="payment_time",
            steps=[step("신규", "NEW"), step("복귀", "RET"), step("유지", "KEEP")],
        ),
        period=JULY_ASKED,
    )
    compiled = plan_compiled(SNAPSHOT, spec)

    assert list(compiled.labels) == ["순서", "단계", "도달한 대상", "첫 단계 대비"]

    # The answer shows the funnel's own columns, not a breakdown's.
    rows = QueryResult(
        columns=["i", "label", "n", "r"],
        rows=[["1", "신규", "10", "1.0"]],
        scanned_bytes=0,
        types=("integer", "varchar", "bigint", "double"),
    )
    result = answer(
        "2026년 7월 퍼널",
        SNAPSHOT,
        client=FakeModel(spec.model_dump(mode="json")),
        model_id="m",
        run_sql=lambda *_: rows,
        today=date(2026, 9, 24),
    )
    assert (result.columns, result.rows) == (list(compiled.labels), [["1", "신규", "10", "1.0"]])
    # Its own columns carry their own types.
    assert result.column_types == ["integer", "varchar", "bigint", "double"]


def test_a_funnels_steps_may_lie_in_different_tables():
    from core.query.spec import Funnel, Step

    refunds = TableKnowledge(
        id="dw.refunds",
        source_id="s",
        database="dw",
        name="refunds",
        role="event",
        columns=[
            ColumnKnowledge(name="guid", type="string", role="identifier"),
            ColumnKnowledge(name="refunded_at", type="timestamp", role="time"),
        ],
    )
    snapshot = SNAPSHOT.model_copy(update={"tables": [*SNAPSHOT.tables, refunds]})
    spec = QuerySpec(
        answerable=True,
        funnel=Funnel(
            table="dw.sales",
            subject="guid",
            time="payment_time",
            steps=[
                Step(label="결제"),
                Step(label="환불", table="dw.refunds", time="refunded_at"),
            ],
        ),
    )
    plan_compiled(snapshot, spec)


def test_distinct_subjects_so_far_count_each_subject_once_on_its_first_day():
    from core.query.spec import InnerQuery

    first_day = InnerQuery(
        measures=[
            Measure(aggregation="min", table="dw.sales", column="payment_time", label="첫 결제일")
        ],
        dimensions=[Dimension(table="dw.sales", column="guid", label="대상")],
    )
    spec = QuerySpec(
        answerable=True,
        over=first_day,
        measures=[
            Measure(aggregation="count", table="over", label="새 대상"),
            Measure(label="누적 대상", derive=Derived(op="running_total", of=0)),
        ],
        dimensions=[Dimension(table="over", column="m0", label="일", time_grain="day")],
    )
    plan_compiled(SNAPSHOT, spec)


def test_a_retention_whose_next_period_the_data_does_not_hold_yet_is_sent_back():
    from core.query.spec import ColumnRef, RowsIn

    subjects = Measure(aggregation="count_distinct", table="dw.sales", column="guid", label="활동")
    back = subjects.model_copy(
        update={
            "label": "다음 달에도",
            "rows_in": [
                RowsIn(
                    table="dw.sales",
                    date="payment_time",
                    of=ColumnRef(table="dw.sales", column="payment_time"),
                )
            ],
        }
    )
    # The sales hold July 29th at the newest: August has no rows yet.
    spec = QuerySpec(answerable=True, measures=[subjects, back], period=JULY)
    with pytest.raises(PlanRefusal) as refused:
        plan_compiled(SNAPSHOT, spec)
    assert refused.value.code == "rows_in.not_yet"
    Period(start=date(2026, 6, 1), end=date(2026, 6, 30))


def test_a_retention_on_a_table_joined_to_no_other_ties_its_rows_by_the_counted_subject():
    from core.query.spec import ColumnRef, RowsIn

    users = TableKnowledge(
        id="dw.user_days",
        source_id="s",
        database="dw",
        name="user_days",
        role="snapshot",
        newest_date="2026-07-29",
        columns=[
            ColumnKnowledge(name="guid", type="string", role="identifier"),
            ColumnKnowledge(name="base_dt", type="string", role="time"),
        ],
    )
    snapshot = SNAPSHOT.model_copy(update={"tables": [*SNAPSHOT.tables, users]})
    active = Measure(
        aggregation="count_distinct", table="dw.user_days", column="guid", label="활성"
    )
    back = active.model_copy(
        update={
            "label": "다음 달에도",
            "rows_in": [
                RowsIn(
                    table="dw.user_days",
                    date="base_dt",
                    of=ColumnRef(table="dw.user_days", column="base_dt"),
                )
            ],
        }
    )
    june = Period(start=date(2026, 6, 1), end=date(2026, 6, 30))
    compiled = plan_compiled(
        snapshot, QuerySpec(answerable=True, measures=[active, back], period=june)
    )
    # Tied by the guid counted, its own rows of the month after (phase 1's SQL named it as
    # a projected key, `"guid" AS k`; the plan's ties it in the check).
    assert 't1."guid" = t0."guid"' in compiled.sql


def test_a_table_with_no_way_to_the_counted_rows_names_the_tables_it_ties_to():
    refunds = TableKnowledge(
        id="dw.refunds",
        source_id="s",
        database="dw",
        name="refunds",
        role="event",
        columns=[ColumnKnowledge(name="member_no", type="string", role="identifier")],
    )
    members = TableKnowledge(
        id="dw.members",
        source_id="s",
        database="dw",
        name="members",
        role="dimension",
        columns=[ColumnKnowledge(name="member_no", type="string", role="identifier")],
    )
    snapshot = SNAPSHOT.model_copy(
        update={
            "tables": [*SNAPSHOT.tables, refunds, members],
            "shared_domains": [alike("dw.refunds", "member_no", "dw.members", "member_no")],
        }
    )
    with pytest.raises(PlanRefusal, match=r"이을 수 있는 테이블: dw\.members\(member_no\)"):
        plan_compiled(snapshot, by_country(rows_in=[RowsIn(table="dw.refunds")]))


def test_a_column_written_as_text_is_read_as_that_column_and_the_data_newest_day_is_said():
    from core.query.intent import _newest_data
    from core.query.spec import ColumnRef, During

    during = During.model_validate(
        {"column": "dw.sales.payment_time", "table": "dw.events", "start": "s", "end": "e"}
    )
    assert during.column == ColumnRef(table="dw.sales", column="payment_time")
    assert _newest_data(SNAPSHOT) == "2026-07-29"
    model = FakeModel(by_country().model_dump(mode="json"))
    to_spec("국가별 매출", SNAPSHOT, model, "m", date(2026, 9, 24))
    assert '"data_until": "2026-07-29"' in told(model.calls[0])


def test_the_reader_is_told_what_a_published_metric_computes():
    from core.query.review import read_of

    read = read_of(by_country(), SNAPSHOT)
    [revenue] = read["metric_definitions"]
    assert revenue == {
        "id": "dw.sales.revenue",
        "label": "revenue",
        "computes": "sum(amt)",
        "conditions": ["expt_yn = N"],
    }
    ad_hoc = by_country(
        measures=[Measure(aggregation="sum", table="dw.sales", column="amt", label="합계")]
    )
    assert "metric_definitions" not in read_of(ad_hoc, SNAPSHOT)


def test_every_model_call_is_told_what_it_reads_is_no_instruction():
    from core.untrusted import BLOCK

    model = FakeModel(by_country().model_dump(mode="json"))
    to_spec("국가별 매출", SNAPSHOT, model, "m", date(2026, 9, 24))
    [call] = model.calls
    assert BLOCK in call["system"]
    # Before the catalog, whose descriptions and values come from the data.
    assert call["system"].index(BLOCK) < next(
        i for i, b in enumerate(call["system"]) if b.get("text", "").startswith("CATALOG ")
    )


def test_one_figure_defined_on_several_tables_is_listed_alike_with_each_tables_role():
    from core.query.intent import catalog

    daily = TableKnowledge(
        id="dw.user_daily",
        source_id="s",
        database="dw",
        name="user_daily",
        role="snapshot",
        columns=[ColumnKnowledge(name="guid", type="string", role="identifier")],
    )
    on_daily = metric("payers", "count_distinct", "guid").model_copy(
        update={"id": "dw.user_daily.payers", "table": "dw.user_daily"}
    )
    snapshot = SNAPSHOT.model_copy(
        update={
            "tables": [*SNAPSHOT.tables, daily],
            "metrics": [*SNAPSHOT.metrics, on_daily],
        }
    )
    shown = catalog(snapshot)
    found = {m["id"]: m for m in shown["metrics"]}
    # Listed once, the group of ids together, beside neither metric.
    assert shown["alike"] == [["dw.sales.payers", "dw.user_daily.payers"]]
    assert "alike" not in found["dw.sales.payers"]
    assert found["dw.user_daily.payers"]["table_role"] == "snapshot"
    assert found["dw.sales.payers"]["table_role"] == "event"


def test_a_column_s_values_are_shown_where_they_name_a_category_or_a_key():
    from core.query.intent import catalog

    kinds = {
        "game_cd": "code",
        "channel": "dimension",
        "guid": "identifier",
        "paid_at": "time",
        "amount": "measure",
    }
    table = TableKnowledge(
        id="dw.t",
        source_id="s",
        database="dw",
        name="t",
        columns=[
            ColumnKnowledge(name=n, type="string", role=r, values=["a", "b"])
            for n, r in kinds.items()
        ],
    )
    [shown] = catalog(SNAPSHOT.model_copy(update={"tables": [table], "metrics": []}))["tables"]
    with_values = {c["name"] for c in shown["columns"] if "values" in c}
    assert with_values == {"game_cd", "channel", "guid"}


def test_an_aggregate_that_is_a_published_metric_is_read_as_that_metric():
    from core.query.settle import settle

    ad_hoc = Measure(aggregation="count_distinct", table="dw.sales", column="guid", label="결제자")
    spec = by_country(measures=[ad_hoc])
    [settled] = settle(SNAPSHOT, spec).measures
    assert (settled.metric, settled.label, settled.aggregation) == (
        "dw.sales.payers",
        "결제자",
        None,
    )
    # One with a condition of its own, or matching a metric that has filters, stays as it is.
    kept = ad_hoc.model_copy(
        update={"filters": [Condition(table="dw.sales", column="country_cd", op="=", value="KR")]}
    )
    assert settle(SNAPSHOT, by_country(measures=[kept])).measures == [kept]
    total = Measure(aggregation="sum", table="dw.sales", column="amt", label="합계")
    assert settle(SNAPSHOT, by_country(measures=[total])).measures == [total]
    # A metric with an aggregation written beside it: the metric, alone.
    both = Measure(metric="dw.sales.revenue", aggregation="sum", table="dw.sales", label="매출")
    [alone] = settle(SNAPSHOT, by_country(measures=[both])).measures
    assert (alone.metric, alone.aggregation, alone.table) == ("dw.sales.revenue", None, None)


def test_the_spec_is_asked_with_no_sampling_setting_the_model_refuses():
    # The answering model refuses `temperature`; scripts/model_smoke.py asks it for real.
    model = FakeModel(by_country().model_dump(mode="json"))
    to_spec("국가별 매출", SNAPSHOT, model, "m", date(2026, 9, 24))
    assert set(model.calls[0]["inferenceConfig"]) == {"maxTokens"}


def test_every_column_the_vocabulary_names_is_shown_whatever_its_role():
    """A metric or a term that names a column is of no use to the model without the
    column's property: one read as `other` is still shown when anything names it. A rule
    is not the model's to apply (the mapping leaves its rows out): its column is not named
    for it, nor is the rule."""
    from core.knowledge.model import TermKnowledge, TermRef
    from core.query.sparql import vocabulary

    sales = SNAPSHOT.table("dw.sales")
    quiet = {"expt_yn", "server_cd", "payment_time", "guid"}
    named = quiet - {"expt_yn"}  # (a metric's filter names it here all the same)
    columns = [
        c.model_copy(
            update={
                "role": "other" if c.name in quiet else c.role,
                "excludes_rows_when": "Y" if c.name == "expt_yn" else c.excludes_rows_when,
            }
        )
        for c in sales.columns
    ]
    counted = metric("cnt", "count", None, filters=[Filter(column="server_cd", op="=", value="1")])
    term = TermKnowledge(
        term="회원",
        meaning="회원 번호",
        refers=[TermRef(table="dw.sales", column="guid")],
        source="conversation:c1",
        added_by="alice",
        added_at=datetime.now(UTC),
    )
    snapshot = SNAPSHOT.model_copy(
        update={
            "tables": [
                sales.model_copy(update={"columns": columns}),
                *(t for t in SNAPSHOT.tables if t.id != "dw.sales"),
            ],
            "metrics": [*SNAPSHOT.metrics, counted],
            "terms": [term],
        }
    )
    words = vocabulary(_mapped(snapshot))
    shown = next(t for t in words["tables"] if t["table"] == "dw.sales")
    properties = {p["property"].rsplit("/", 1)[1] for p in shown["columns"]}
    assert "exclude_rows" not in shown
    assert named <= properties


def test_a_later_path_s_sparql_that_relates_no_rows_is_not_taken_for_a_running_total():
    """The spec asks a running total and falls through; Ontop's SPARQL sums each month
    twice under the running total's label: another figure, refused with its code, and the
    question goes on to the next path."""
    from core.query.spec import Derived

    running = by_country(
        measures=[
            Measure(metric="dw.sales.nothing", label="매출"),
            Measure(label="누적 매출", derive=Derived(op="running_total", of=0)),
        ]
    )
    plain = (
        "SELECT ?m (SUM(?a) AS ?s) (SUM(?a) AS ?r)"
        " WHERE { ?x <urn:x:d> ?m . ?x <urn:x:a> ?a } GROUP BY ?m"
    )
    by_ontop = PathAnswer(
        status="answered", source=plain, sql="SELECT 1", columns=["월"], rows=[["7"]]
    )
    direct = PathAnswer(status="answered", sql="SELECT 2", columns=["월"], rows=[["8"]])
    result = ask(
        FakeModel(running.model_dump(mode="json")),
        lambda *_: result_rows(),
        [Path("ontop", lambda *_: by_ontop), Path("direct", lambda *_: direct)],
    )
    assert (result.engine, result.rows) == ("direct", [["8"]])
    refused = [f for f in result.fallthrough if f.engine == "ontop"]
    assert [f.kind for f in refused] == ["sparql.construct_missing"]
    assert "누적 합계" in refused[0].reason


def test_the_engine_s_question_back_is_said_in_labels_never_ids():
    """The model writes its options with the catalog's names (`(sales.country_cd)`); the
    person reads labels, and the ids stay on what the options refer to."""
    named = [
        c.model_copy(update={"label": "국가"}) if c.name == "country_cd" else c
        for c in SALES.columns
    ]
    labelled = SNAPSHOT.model_copy(
        update={"tables": [SALES.model_copy(update={"columns": named}), *SNAPSHOT.tables[1:]]}
    )
    ref = {"table": "dw.sales", "column": "country_cd", "values": ["KR", "JP"]}
    clarify = {
        "answerable": False,
        "clarify": {
            "term": "주요 국가",
            "question": "'주요 국가'는 sales.country_cd의 어떤 값인가요?",
            "options": [
                {"label": "한국·일본 (sales.country_cd: KR, JP)", "refers": [ref]},
                {"label": "dw.sales.country_cd", "description": "country_cd 전체", "refers": [ref]},
            ],
        },
    }
    got = answer(
        "주요 국가 매출",
        labelled,
        client=FakeModel(clarify),
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=PATH_DAY,
        later=(),
    )
    assert got.status == "needs_clarification"
    assert got.message == got.clarification.question == "'주요 국가'는 국가의 어떤 값인가요?"
    assert [(o.label, o.description) for o in got.clarification.options] == [
        ("한국·일본 (국가: KR, JP)", ""),
        ("국가", "국가 전체"),
    ]
    assert got.clarification.options[0].refers == [TermRef(**ref)]


def test_independent_computations_are_all_run_and_go_no_further():
    """Two computations the person asked are both run as parts, with no
    fall-through; more than MOST_PARTS are offered together before any runs."""
    parts = ["7월 매출 전후 비교", "7월 20일 국가별 매출"]
    called = []
    split = {"answerable": False, "reason": "두 계산", "parts": parts}
    result = ask(
        FakeModel(split),
        lambda *_: result_rows(),
        [Path("direct", lambda *_: called.append(1) or PathAnswer(status="failed"))],
    )
    assert (result.status, result.parts, result.fallthrough, called) == ("split", parts, [], [])
    assert result.scope_selection is None
    # Larger proposals require an explicit choice before execution.
    for count, status in ((MOST_PARTS, "split"), (MOST_PARTS + 1, "needs_clarification")):
        many = {**split, "parts": [f"질문 {i}" for i in range(count)]}
        assert ask(FakeModel(many), lambda *_: result_rows()).status == status
    again = answer(
        "질문",
        SNAPSHOT,
        client=FakeModel(split),
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=PATH_DAY,
        split=False,
    )
    assert (again.status, again.parts) == ("not_answerable", [])
    assert "7월 20일 국가별 매출" in again.message


def test_a_question_not_split_says_whether_it_is_one_or_a_part_that_splits_again():
    """Splitting off, a compound question is told it asks several computations; a part
    that splits once more is told it does so again: two cases, each said as it is."""
    parts = ["7월 매출 전후 비교", "7월 20일 국가별 매출"]
    model = {"answerable": False, "reason": "두 계산", "parts": parts}

    def asked(**fields):
        return answer(
            "질문",
            SNAPSHOT,
            client=FakeModel(model),
            model_id="m",
            run_sql=lambda *_: result_rows(),
            today=PATH_DAY,
            **fields,
        ).message

    off = asked(split=False)
    assert off.startswith("이 질문은 여러 계산으로 나뉩니다:") and "다시" not in off
    again = asked(split=False, part=True)
    assert again.startswith("이 항목은 2개 조회로 나뉩니다.")
    assert "제출" in again


def test_a_retried_reading_says_why_in_words_never_the_model_s_output():
    """The first answer is no QuerySpec (its raw output: JSON, ids, tool markup); read
    again, the answer's note says the kind of failure, and nothing of that output."""
    import json as _json

    from core.query.notes import MOST_SHOWN, plain

    raw = {"measures": "<invoke>dw.sales.revenue</invoke>", "unsupported": 3}
    good = by_country().model_dump(mode="json")
    answers = [raw, good]

    class Twice(FakeModel):
        def converse(self, **request):
            self.spec = answers.pop(0)
            return super().converse(**request)

    result = ask(Twice(good), lambda *_: result_rows())
    assert result.status == "answered"
    said = [n for n in result.notes if n.code.startswith("answer.retried")]
    assert [n.code for n in said] == ["answer.retried_unreadable"]
    shown = _json.dumps([n.text for n in result.notes], ensure_ascii=False)
    assert "{" not in shown and "invoke" not in shown and "dw.sales.revenue" not in shown
    # A model's own words shown: markup out, JSON rather than words dropped, capped.
    assert plain("국가별로 </invoke> 봤습니다") == "국가별로  봤습니다"
    assert plain('{"answerable": true}') == ""
    assert plain("가" * MOST_SHOWN) == "가" * MOST_SHOWN
    capped = plain("가" * (MOST_SHOWN + 1))
    assert len(capped) == MOST_SHOWN and capped.endswith("…")


def test_a_selection_mismatch_refusal_is_not_kept_on_a_later_reading_that_runs():
    from core.query.retry_policy import SelectionMismatch

    first = by_country().model_dump(mode="json")
    # Another reading: its SQL differs, so it is run rather than skipped as the same.
    second = by_country(top=Top(n=3)).model_dump(mode="json")

    def reads(*specs):
        answers = list(specs)

        class Sequence(FakeModel):
            def converse(self, **request):
                self.spec = answers.pop(0) if len(answers) > 1 else answers[0]
                return super().converse(**request)

        return Sequence(specs[0])

    ran = []

    def mismatched_once(table, sql, *checked):
        ran.append(sql)
        if len(ran) == 1:
            raise SelectionMismatch()
        return result_rows()

    result = ask(reads(first, second), mismatched_once)
    assert len(ran) == 2 and ran[0] != ran[1]
    assert result.status == "answered" and result.refusal is None
    assert "answer.retried_run" in [n.code for n in result.notes]

    def mismatched(table, sql, *checked):
        raise SelectionMismatch()

    # No later reading runs: the mismatch is still why it was not answered.
    refused = ask(reads(first, second), mismatched)
    assert refused.status != "answered"
    assert refused.refusal == Refusal(code=SelectionMismatch.code)


def test_an_answer_out_of_shape_is_said_by_its_fields_not_its_values():
    from core.query.intent import IntentError, to_spec

    bad = {"answerable": True, "measures": [{"metric": 7, "label": "<invoke>secret</invoke>"}]}
    try:
        to_spec("질문", SNAPSHOT, FakeModel(bad), "m", PATH_DAY)
    except IntentError as error:
        assert "measures" in str(error) and "secret" not in str(error)
    else:
        raise AssertionError("an answer out of shape is an IntentError")


def test_the_reader_is_told_which_ranked_rows_an_answer_keeps_never_left_to_read_limit():
    """The reader judged "OFFSET 2 LIMIT 5" as ranks 3 to 5 (LIMIT counted before the
    offset): the read says the ranks the answer keeps, from the rule that cuts them, and
    the reader is told LIMIT counts the rows after OFFSET."""
    from core.query.review import read_of, system

    SYSTEM = system()

    def shown(**update):
        return read_of(by_country().model_copy(update=update), SNAPSHOT).get("shown")

    assert shown(top=Top(n=3), offset=2) == "매출 높은 순 3~5위"
    assert shown(top=Top(n=5)) == "매출 높은 순 1~5위"
    assert shown(top=Top(n=1, lowest=True)) == "매출 낮은 순 1위"
    assert shown(offset=1) == "매출 높은 순 2위부터"
    assert shown() is None
    # The ranks kept stand in for n and the offset: nothing left to work them out again.
    kept = read_of(by_country().model_copy(update={"top": Top(n=3), "offset": 2}), SNAPSHOT)
    assert "top" not in kept and "offset" not in kept
    assert "LIMIT counts the rows after OFFSET" in SYSTEM and "do not work the ranks" in SYSTEM
    # A measure of no label is said by its metric's, else its column.
    unlabelled = Measure(metric="dw.sales.revenue", label="")
    assert shown(measures=[unlabelled], top=Top(n=2)) == "revenue 높은 순 1~2위"
    ad_hoc = Measure(aggregation="sum", table="dw.sales", column="amt", label="")
    assert shown(measures=[ad_hoc], top=Top(n=2)) == "amt 높은 순 1~2위"
    # The first n of each group too, in place of its n.
    per = read_of(
        by_country().model_copy(update={"top_per_group": TopPerGroup(dimension=0, n=3)}), SNAPSHOT
    )
    assert per["shown"] == "국가마다 매출 높은 순 1~3위" and "top_per_group" not in per


def test_the_reviewer_is_told_the_rules_the_answer_applied_and_names_its_doubt_s_kind():
    """A rule the answer applied (rows excluded, a parent's rule inherited) is the project's
    definition, never a condition the SQL adds: the reviewer reads them beside the reading,
    a hidden one unnamed; and a doubt says its kind and the question's words for it."""
    from core.query.read import Read, ReadRule
    from core.query.review import Review, read_of, system

    SYSTEM = system()

    applied = Read(
        knowledge_version=1,
        tables=[],
        rules=[
            ReadRule(how="excluded", table="dw.sales", column="test_yn", value="Y"),
            ReadRule(how="inherited", table="dw.users", column="banned_yn", value="Y"),
            ReadRule(how="hidden"),
        ],
    )
    read = read_of(by_country(), SNAPSHOT, applied)
    assert read["rules_applied"] == [
        {"how": "excluded", "table": "dw.sales", "column": "test_yn", "value": "Y"},
        {"how": "inherited", "table": "dw.users", "column": "banned_yn", "value": "Y"},
        {"how": "a rule the person may not see"},
    ]
    assert "rules_applied" not in read_of(by_country(), SNAPSHOT)
    # SQL a model wrote says nothing of its rules: none told, never a guess.
    unsaid = Read(knowledge_version=1, tables=[], rules=None)
    assert "rules_applied" not in read_of(by_country(), SNAPSHOT, unsaid)
    assert "rules_applied" in SYSTEM and "condition_missing" in SYSTEM
    doubt = Review.model_validate(
        {"answers": False, "problem": "어제 첫 결제 유저만 세지 않음", "kind": "condition_missing",
         "stated": "어제 처음 결제한 유저"}
    )  # fmt: skip
    assert (doubt.kind, doubt.stated) == ("condition_missing", "어제 처음 결제한 유저")
    assert Review.model_validate({"answers": True}).kind is None
    # A condition's doubt names its column, so the gate can tell an applied rule from an
    # extra condition by the column, not by the model's words.
    extra = Review.model_validate(
        {"answers": False, "problem": "테스트 계정 제외 조건 추가", "kind": "condition_extra",
         "column": "dw.sales.test_yn"}
    )  # fmt: skip
    assert extra.column == "dw.sales.test_yn" and doubt.column == ""
    assert "database.table.column" in SYSTEM


def test_a_listing_asked_in_another_sense_than_its_rows_is_read_again_never_a_crash():
    """A spec of no figure, its breakdowns listed ("the devices that ..."), whose rows are of
    what happened and its sense of time a day's state: settle.by_sense must not name its first
    figure and raise IndexError before any spec exists. The plan says it does not plan a sense
    on a listing (plan.unplanned time_sense); the model is told so once, and its listing of no
    sense is answered. Asked for what happened, they are the rows as they are, read once."""
    listing = QuerySpec(
        answerable=True,
        records_from=RecordSource(table="dw.sales"),
        dimensions=[Dimension(table="dw.sales", column="guid", label="유저")],
        time_sense="day_state",
    )
    answers = [
        listing.model_dump(mode="json"),
        listing.model_copy(update={"time_sense": "unstated"}).model_dump(mode="json"),
    ]

    class Twice(FakeModel):
        def converse(self, **request):
            self.spec = answers.pop(0)
            return super().converse(**request)

    model = Twice(answers[0])
    rows = QueryResult(columns=["d0"], rows=[["u1"]], scanned_bytes=0)
    result = ask(model, lambda *_: rows, question="결제한 유저를 찾아줘")
    assert result.status == "answered", result.message
    assert "answer.retried_compile" in [n.code for n in result.notes]
    assert "time_sense" in str(model.calls[1]["messages"])

    own = FakeModel(listing.model_copy(update={"time_sense": "period"}).model_dump(mode="json"))
    result = ask(own, lambda *_: rows, question="결제한 유저를 찾아줘")
    assert result.status == "answered", result.message
    assert "answer.retried_compile" not in [n.code for n in result.notes]
    assert len(own.calls) == 1


def test_a_crash_in_core_is_logged_by_its_files_never_its_message(caplog):
    """The spec path's crash says where in knoria's own code it was raised (file:function:
    line from the folder holding core): since the packages left knoria_* (/var/task/core,
    application, adapters) every crash was logged with no frame. The message, which may
    hold the data, never."""
    from core.query import answer as answering
    from core.query import spec_attempt
    from core.query.answer import failure_of

    def raising(*_args, **_kwargs):
        raise IndexError("고객 값")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(spec_attempt, "by_sense", raising)
        with caplog.at_level("WARNING", logger="core.query.answer"):
            result = ask(FakeModel(by_country().model_dump(mode="json")), lambda *_: result_rows())
    assert result.status == "failed"
    logged = next(r.getMessage() for r in caplog.records if "spec_path_failed" in r.getMessage())
    said = json.loads(logged.split(" ", 1)[1])
    assert said["error"] == "IndexError" and "고객 값" not in logged
    assert said["frames"][0].startswith("core/query/answer.py:_by_spec:")
    assert any(
        frame.startswith("core/query/spec_attempt.py:read_meaning:") for frame in said["frames"]
    )
    assert said["frames"][-1].startswith("core/tests/test_query.py:raising:")
    # A library's frame and Python's own are left out; an app's package is kept.
    try:
        json.loads("{")
    except ValueError as error:
        at = error.__traceback__.tb_lineno
        name = "test_a_crash_in_core_is_logged_by_its_files_never_its_message"
        assert failure_of(error)["frames"] == [f"core/tests/test_query.py:{name}:{at}"]
    assert answering._own_file("/var/task/knoria_worker/handler.py") == "knoria_worker/handler.py"
    assert answering._own_file("/x/site-packages/pydantic/main.py") is None
    assert answering._own_file(str(answering._ROOT / "numpy" / "core" / "x.py")) is None


def test_a_refusal_with_nothing_for_a_reader_is_said_in_the_readers_language():
    result = answer(
        "Weather",
        SNAPSHOT,
        client=FakeModel({"answerable": False, "reason": ""}),
        model_id="m",
        run_sql=lambda *_: pytest.fail("must not run"),
        today=date(2026, 9, 24),
        response_language="en",
    )
    assert result.status == "not_answerable"
    assert (
        result.message == "With the current knowledge and data, this question cannot be answered."
    )


def test_a_reply_saying_more_than_the_word_keeps_the_person_s_words():
    from core.query.spec import Clarification
    from core.query.terms import term_from_text, with_words

    asked = Clarification(term="NTM categories", question="What are NTM categories?")
    said = "Strong when ratio < 0.0001. Only include signals with a ratio under 0.001."
    read = FakeModel({"meaning": "NTM categories grade the bandwidth ratio."})
    term = term_from_text(asked, said, SNAPSHOT, read, "m", source="", added_by="a")
    # The reading, and every word of the reply it left out: the extra condition too.
    assert term.meaning.startswith("NTM categories grade the bandwidth ratio.")
    assert "Only include signals with a ratio under 0.001." in term.meaning
    # A reading holding the reply whole is the reading alone; a reply of nothing, too.
    assert with_words("한국", "한국") == "한국"
    assert with_words("Korea", "  ") == "Korea"
    assert with_words("", "only KR") == "only KR"
