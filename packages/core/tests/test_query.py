from datetime import UTC, date, datetime

import pytest

from knoria_core.analysis.athena import QueryResult
from knoria_core.analysis.interpret import Filter
from knoria_core.knowledge.model import (
    CodeDomain,
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from knoria_core.query.answer import answer
from knoria_core.query.compile import CompileError, compile_spec
from knoria_core.query.intent import to_spec
from knoria_core.query.spec import Dimension, Measure, Period, QuerySpec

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
    columns=[
        ColumnKnowledge(name="col_04", type="string", role="identifier"),
        ColumnKnowledge(name="col_03", type="string", role="attribute"),
        ColumnKnowledge(name="col_06", type="string", role="attribute"),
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
    tables=[SALES, COUNTRY, USERS],
    joins=[
        JoinKnowledge(
            id="j1",
            child_table="dw.sales",
            parent_table="meta.country",
            pairs=[("country_cd", "col_04")],
            cardinality="N:1",
            inner_safe=True,
        )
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


def by_country(**extra) -> QuerySpec:
    fields = {
        "answerable": True,
        "measures": [Measure(metric="dw.sales.revenue", label="매출")],
        "dimensions": [Dimension(table="dw.sales", column="country_cd", label="국가")],
    }
    return QuerySpec(**(fields | extra))


def test_a_code_that_joins_a_reference_table_shows_its_own_name_and_ranks_by_the_measure():
    compiled = compile_spec(SNAPSHOT, by_country(period=JULY, limit=5))
    assert 't1."col_06" AS "d0_name"' in compiled.sql
    assert 'ON t0."country_cd" = t1."col_04"' in compiled.sql
    assert "GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 5" in compiled.sql
    assert "t0.\"expt_yn\" = 'N'" in compiled.sql
    # The period restricts the time column and prunes the partition key.
    assert "t0.\"base_dt\" BETWEEN '2026-07-01' AND '2026-07-31'" in compiled.sql
    assert compiled.name_columns == {"d0": "col_06"}


def test_a_time_series_reads_in_time_order():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.payers", label="결제 유저")],
        dimensions=[Dimension(table="dw.sales", column="payment_time", label="일", time_grain="day")],
        period=JULY,
    )
    sql = compile_spec(SNAPSHOT, spec).sql
    assert "date_trunc('day', date(substr(t0.\"payment_time\", 1, 10)))" in sql
    assert "ORDER BY 1 ASC" in sql


def test_without_a_period_the_newest_partition_is_read_and_the_answer_says_so():
    compiled = compile_spec(SNAPSHOT, by_country())
    assert "t0.\"base_dt\" = '2026-07-29'" in compiled.sql
    assert any("2026-07-29" in note for note in compiled.notes)


def test_beside_other_measures_a_metric_keeps_its_filters_to_itself():
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric="dw.sales.revenue", label="매출"),
            Measure(metric="dw.sales.payers", label="결제 유저"),
        ],
        period=JULY,
    )
    sql = compile_spec(SNAPSHOT, spec).sql
    assert 'sum(CASE WHEN t0."expt_yn" = \'N\' THEN t0."amt" END)' in sql
    assert 'count(DISTINCT t0."guid")' in sql


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        (by_country(answerable=False, reason="모름"), "모름"),
        (
            QuerySpec(answerable=True, measures=[Measure(metric="dw.sales.broken", label="x")]),
            "검증되지 않았습니다",
        ),
        (
            QuerySpec(
                answerable=True,
                measures=[
                    Measure(metric="dw.sales.revenue", label="매출"),
                    Measure(aggregation="count", table="dw.users", label="유저"),
                ],
            ),
            "서로 다른 테이블",
        ),
        (
            # users has no join to sales: a dimension there cannot be reached.
            by_country(dimensions=[Dimension(table="dw.users", column="guid", label="유저")]),
            "확인된 조인이 없습니다",
        ),
        (
            by_country(dimensions=[Dimension(table="dw.sales", column="nope", label="x")]),
            "없는 컬럼",
        ),
    ],
)
def test_specs_that_cannot_be_compiled_say_why(spec, message):
    with pytest.raises(CompileError, match=message):
        compile_spec(SNAPSHOT, spec)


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
    assert tokens == {"input": 10, "cached": 900, "output": 5}
    system = model.calls[0]["system"]
    assert system[-1] == {"cachePoint": {"type": "default"}}
    assert "dw.sales.broken" not in system[1]["text"]  # invalid metrics are not offered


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
