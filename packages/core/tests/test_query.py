import json
from datetime import UTC, date, datetime

import pytest

from knoria_core.analysis.athena import QueryFailed, QueryResult
from knoria_core.analysis.interpret import Filter
from knoria_core.knowledge.model import (
    CodeDomain,
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from knoria_core.knowledge.sql import LiteralError, condition_sql
from knoria_core.query.answer import answer
from knoria_core.query.compile import CompileError, compile_spec
from knoria_core.query.direct import answer_directly, catalog
from knoria_core.query.intent import to_spec
from knoria_core.query.path import Path, PathAnswer
from knoria_core.query.spec import (
    Condition,
    Derived,
    Dimension,
    Measure,
    Membership,
    Period,
    QuerySpec,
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
    columns=[
        ColumnKnowledge(name="col_04", type="string", role="identifier"),
        ColumnKnowledge(name="col_03", type="string", role="attribute"),
        ColumnKnowledge(name="col_06", type="string", role="attribute"),
    ],
)
SERVER = TableKnowledge(
    id="meta.server",
    source_id="s",
    database="meta",
    name="server",
    role="dimension",
    columns=[
        ColumnKnowledge(name="game_id", type="string", role="identifier"),
        ColumnKnowledge(name="server_cd", type="string", role="identifier"),
        ColumnKnowledge(name="server_nm", type="string", role="attribute"),
        ColumnKnowledge(name="col_09", type="string", role="attribute"),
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
    tables=[SALES, COUNTRY, SERVER, USERS],
    joins=[
        JoinKnowledge(
            id="j1",
            child_table="dw.sales",
            parent_table="meta.country",
            pairs=[("country_cd", "col_04")],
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


def test_a_composite_key_names_only_the_column_it_is_named_for():
    spec = by_country(
        dimensions=[
            Dimension(table="dw.sales", column="server_cd", label="서버"),
            Dimension(table="dw.sales", column="game_id", label="게임"),
        ]
    )
    compiled = compile_spec(SNAPSHOT, spec)
    assert compiled.name_columns == {"d0": "server_nm"}
    assert 't0."game_id" = t1."game_id"' in compiled.sql
    assert "GROUP BY 1, 2, 3 ORDER BY 4 DESC" in compiled.sql


def test_a_time_series_reads_in_time_order():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.payers", label="결제 유저")],
        dimensions=[Dimension(table="dw.sales", column="payment_time", label="일", time_grain="day")],
        period=JULY,
    )
    sql = compile_spec(SNAPSHOT, spec).sql
    assert "date_trunc('day', try(date(substr(CAST(t0.\"payment_time\" AS VARCHAR), 1, 10))))" in sql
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
                # Users reach no country: their count cannot be broken down by it.
                dimensions=[Dimension(table="meta.country", column="col_06", label="국가")],
            ),
            "나눌 방법이 없습니다",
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


def result(columns, rows):
    return QueryResult(columns=columns, rows=rows, scanned_bytes=0)


def test_results_match_regardless_of_order_names_and_extra_name_columns():
    from knoria_core.query.evaluate import same_result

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
    from knoria_core.query.evaluate import NotReadOnly, read_only_tables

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
        pairs=[("first_cd", "col_04")],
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
    sql = compile_spec(snapshot, by_country()).sql
    # The name of country_cd comes through country_cd's own join, not the first one.
    assert 'ON t0."country_cd" = t1."col_04"' in sql
    assert "first_cd" not in sql


def test_a_trend_without_a_period_reads_every_partition():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.revenue", label="매출")],
        dimensions=[
            Dimension(table="dw.sales", column="payment_time", label="월", time_grain="month")
        ],
    )
    compiled = compile_spec(SNAPSHOT, spec)
    assert "base_dt" not in compiled.sql
    assert compiled.notes == ["기간을 지정하지 않아 전체 기간을 읽었습니다."]


def test_a_ratio_divides_two_metrics_each_with_its_own_filters():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.revenue", divide_by="dw.sales.payers", label="ARPPU")],
        period=JULY,
    )
    sql = compile_spec(SNAPSHOT, spec).sql
    assert (
        'CAST(sum(CASE WHEN t0."expt_yn" = \'N\' THEN t0."amt" END) AS DOUBLE)'
        ' / nullif(count(DISTINCT t0."guid"), 0) AS "m0"'
    ) in sql
    with pytest.raises(CompileError, match="등록된 지표끼리"):
        compile_spec(
            SNAPSHOT,
            QuerySpec(
                answerable=True,
                measures=[
                    Measure(
                        aggregation="count",
                        table="dw.sales",
                        divide_by="dw.sales.payers",
                        label="x",
                    )
                ],
            ),
        )


def test_the_catalog_lists_values_of_uncoded_columns():
    from knoria_core.query.intent import catalog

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
    retry = model.calls[1]["messages"][-1]["content"][0]["text"]
    assert "없는 지표 dw.sales.ghost" in retry
    assert result.tokens["cached"] == 1800
    assert any("다시 해석" in n for n in result.notes)


def result_rows():
    return QueryResult(
        columns=["d0", "d0_name", "m0"], rows=[["KR", "대한민국", "1"]], scanned_bytes=0
    )


def test_ontop_sql_is_taken_from_its_one_native_node():
    from knoria_core.query.sparql import TranslationError, native_sql

    text = (
        "ans1(t, n)\nCONSTRUCT [t, n] [t/RDF(t1,xsd:string)]\n   NATIVE [t1, v2]\n"
        'SELECT r1."t" AS "t1", COUNT(*) AS "v2"\nFROM "dw"."users" r1\nGROUP BY r1."t"\n'
    )
    assert native_sql(text).startswith('SELECT r1."t"')
    assert native_sql(text).endswith('GROUP BY r1."t"')
    with pytest.raises(TranslationError):
        native_sql("ans1(t)\nUNION\n  NATIVE [a]\nSELECT 1\n  NATIVE [b]\nSELECT 2")


def test_the_sparql_vocabulary_names_the_mapping_iris():
    from knoria_core.query.sparql import vocabulary

    words = vocabulary(SNAPSHOT)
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
    from knoria_core.query.sparql import to_sparql

    bad = {"answerable": True, "sparql": "PREFIX c: <urn:x/> SELECT ?a WHERE { ?s c:t/amt ?a"}
    good = {"answerable": True, "sparql": "SELECT ?a WHERE { ?s <urn:x/t/amt> ?a }"}

    class Model(FakeModel):
        def converse(self, **request):
            self.spec = bad if not self.calls else good
            return super().converse(**request)

    model = Model(bad)
    written, tokens = to_sparql("매출", SNAPSHOT, model, "m", date(2026, 9, 24))
    assert written.sparql == good["sparql"]
    assert "SPARQL 문법 오류" in model.calls[1]["messages"][-1]["content"][0]["text"]
    assert tokens["input"] == 20


def test_rows_a_table_marks_as_excluded_leave_every_figure():
    from knoria_core.knowledge.sql import metric_sql

    columns = [
        c.model_copy(update={"excludes_rows_when": "Y"}) if c.name == "expt_yn" else c
        for c in SALES.columns
    ]
    sales = SALES.model_copy(update={"columns": columns})
    snapshot = SNAPSHOT.model_copy(update={"tables": [sales, COUNTRY, SERVER, USERS]})
    rule = '(t0."expt_yn" IS NULL OR t0."expt_yn" != \'Y\')'
    # An ad-hoc aggregate as well as a published metric.
    adhoc = QuerySpec(
        answerable=True,
        measures=[Measure(aggregation="sum", table="dw.sales", column="amt", label="합계")],
    )
    for spec in [by_country(), adhoc]:
        compiled = compile_spec(snapshot, spec)
        assert rule in compiled.sql
        assert "expt_yn = Y인 행은 집계에서 뺐습니다." in compiled.notes
    payers = next(m for m in snapshot.metrics if m.name == "payers")
    assert '("expt_yn" IS NULL OR "expt_yn" != \'Y\')' in metric_sql(snapshot, payers)


def test_an_exclusion_the_latest_analysis_missed_waits_as_a_proposal():
    from knoria_core.knowledge.merge import replace_source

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
    from knoria_core.knowledge.verify import verify_exclusions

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
    assert asked == [
        'SELECT count(*) FROM "dw"."sales" WHERE "expt_yn" = \'Y\' AND "base_dt" = \'2026-07-29\''
    ]


def test_an_exclusion_is_only_applied_where_it_looks_like_a_flag_for_exceptions():
    from knoria_core.knowledge.verify import verify_exclusions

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
    notes = compile_spec(SNAPSHOT, spec).notes
    assert (
        "요청 기간(2026-09-14~2026-09-20)에는 데이터가 없습니다. "
        "최신 데이터는 2026-07-29까지입니다." in notes
    )


def test_the_sparql_vocabulary_carries_the_learned_terms():
    from knoria_core.knowledge.model import TermKnowledge, TermRef
    from knoria_core.query.sparql import vocabulary

    term = TermKnowledge(
        term="term_01",
        meaning="게임",
        refers=[TermRef(table="dw.sales", column="game_id", values=["code_04"])],
        source="conversation:c1",
        added_by="alice",
        added_at=datetime.now(UTC),
    )
    [entry] = vocabulary(SNAPSHOT.model_copy(update={"terms": [term]}))["terms"]
    assert entry["refers"] == [
        {
            "class": "urn:knoria:p:table/dw__sales",
            "property": "urn:knoria:p:column/dw__sales/game_id",
            "values": ["code_04"],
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

    def compiled(j):
        snapshot = SNAPSHOT.model_copy(
            update={"tables": [*SNAPSHOT.tables, users], "joins": [*SNAPSHOT.joins, j]}
        )
        return compile_spec(snapshot, spec).sql

    # Not aligned: the user as of the newest day, whatever day the sale was.
    assert "t1.\"base_dt\" = '2026-07-29'" in compiled(join)
    # Aligned: each sale meets that day's user.
    aligned = compiled(join.model_copy(update={"aligned_on": ("base_dt", "base_dt")}))
    assert 'CAST(t0."base_dt" AS VARCHAR) = CAST(t1."base_dt" AS VARCHAR)' in aligned
    assert "t1.\"base_dt\" = '2026-07-29'" not in aligned


def test_a_ratio_metric_divides_by_its_own_denominator():
    payers = next(m for m in SNAPSHOT.metrics if m.name == "payers")
    arppu = metric("arppu", "sum", "amt").model_copy(update={"divide_by": payers.id})
    snapshot = SNAPSHOT.model_copy(update={"metrics": [*SNAPSHOT.metrics, arppu]})
    sql = compile_spec(
        snapshot,
        QuerySpec(answerable=True, measures=[Measure(metric=arppu.id, label="ARPPU")]),
    ).sql
    assert "/ nullif(" in sql and "DISTINCT" in sql


def test_rows_of_what_another_table_excludes_leave_a_table_that_marks_none():
    import sqlglot

    from knoria_core.knowledge.sql import metric_sql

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
            ColumnKnowledge(name="col_07", type="string", excludes_rows_when="Y"),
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

    compiled = compile_spec(snapshot(join), spec)
    assert (
        'NOT EXISTS (SELECT 1 FROM "dw"."daily_users" x0 WHERE x0."guid" = t0."guid" '
        "AND x0.\"base_dt\" = '2026-07-29' AND (x0.\"col_07\" = 'Y'))"
    ) in compiled.sql
    assert "유저에서 col_07 = Y인 대상의 행은 집계에서 뺐습니다." in compiled.notes
    # Aligned by date: the user as of the sale's own day.
    aligned = compile_spec(
        snapshot(join.model_copy(update={"aligned_on": ("base_dt", "base_dt")})), spec
    ).sql
    assert 'CAST(x0."base_dt" AS VARCHAR) = CAST(t0."base_dt" AS VARCHAR)' in aligned
    revenue = next(m for m in SNAPSHOT.metrics if m.id == "dw.sales.revenue")
    checked = metric_sql(snapshot(join), revenue)
    assert 'FROM "dw"."sales" t0 WHERE' in checked
    for sql in [compiled.sql, aligned, checked]:
        sqlglot.parse_one(sql, read="trino")

    # A table that marks its own excluded rows has said which ones.
    own = SALES.model_copy(
        update={
            "columns": [
                c.model_copy(update={"excludes_rows_when": "Y"}) if c.name == "expt_yn" else c
                for c in SALES.columns
            ]
        }
    )
    assert "NOT EXISTS" not in compile_spec(snapshot(join, own), spec).sql
    # A join that does not name one user is not who the row belongs to.
    loose = users.model_copy(update={"key_verified": False})
    unkeyed = SNAPSHOT.model_copy(
        update={"tables": [SALES, COUNTRY, SERVER, USERS, loose], "joins": [*SNAPSHOT.joins, join]}
    )
    assert "NOT EXISTS" not in compile_spec(unkeyed, spec).sql


def test_a_key_several_tables_exclude_by_is_checked_once_against_the_fullest():
    from knoria_core.knowledge.sql import inherited_exclusions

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
                ColumnKnowledge(name="col_07", type="string", excludes_rows_when="Y"),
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
    [only] = inherited_exclusions(snapshot, snapshot.table("dw.sales"))
    assert only.parent_table == "dw.user_mst"


def test_a_person_sees_the_knowledge_without_what_their_scope_keeps_from_them():
    from knoria_core.query.firewall import EVERYTHING, DataScope, visible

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
    with pytest.raises(CompileError):
        compile_spec(seen, spec)


def test_figures_of_two_tables_meet_on_their_breakdown():
    import sqlglot

    from knoria_core.knowledge.model import SharedAxis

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
    compiled = compile_spec(snapshot, spec)
    sql = compiled.sql
    sqlglot.parse_one(sql, dialect="trino")
    # Each side over its own table: revenue by the buyer's channel, spend by the campaign's.
    part_revenue, part_spend = sql.split(" SELECT coalesce(")[0].split("), p1 AS (")
    assert '"acquisition_channel"' in part_revenue and '"amount_usd"' in part_revenue
    assert '"channel"' in part_spend and '"spend_usd"' in part_spend
    assert "FULL OUTER JOIN p1 ON" in sql
    assert 'CAST(p0."m0" AS DOUBLE) / nullif(p1."m0", 0) AS "m0"' in sql
    assert 'p0."m1" AS "m1"' in sql and 'p1."m1" AS "m2"' in sql
    assert any("같은 기준으로 맞췄습니다" in n for n in compiled.notes)
    assert compiled.notes[0].startswith("purchases, ad_campaigns의 수치를 각각 집계해 게임, 채널")

    # Without the shared axis, a campaign's channel is nowhere in purchases: said, not guessed.
    alone = snapshot.model_copy(update={"shared_axes": []})
    with pytest.raises(CompileError, match="나눌 방법이 없습니다"):
        compile_spec(alone, spec)


def test_a_ratio_of_two_tables_is_checked_as_each_read_on_its_own():
    import sqlglot

    from knoria_core.knowledge.sql import metric_sql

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
    assert sql.startswith("SELECT CAST((SELECT sum(")
    assert 'FROM "dw"."users"' in sql and 'FROM "dw"."sales"' in sql
    sqlglot.parse_one(sql, dialect="trino")


def test_groups_whose_figures_disagree_are_kept_after_aggregating():
    import sqlglot

    from knoria_core.query.spec import MeasureCompare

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
    compiled = compile_spec(snapshot, spec)
    sqlglot.parse_one(compiled.sql, dialect="trino")
    assert "(WITH p0 AS (" in compiled.sql
    assert 'WHERE "m0" IS DISTINCT FROM "m1"' in compiled.sql
    assert compiled.sql.endswith("ORDER BY 2 DESC NULLS LAST LIMIT 100")
    assert "저장된 인원 != 실제 인원인 경우만 남겼습니다." in compiled.notes

    # On one table, against a number.
    over = QuerySpec(
        answerable=True,
        measures=[
            Measure(aggregation="max", table="g.guilds", column="member_count", label="인원")
        ],
        dimensions=[Dimension(table="g.guilds", column="guild_name", label="길드")],
        compare=[MeasureCompare(measure=0, op=">", value=50)],
    )
    single = compile_spec(snapshot, over).sql
    assert 'WHERE "m0" > 50.0' in single and single.count("LIMIT") == 1
    with pytest.raises(CompileError, match="없는 측정값"):
        compile_spec(
            snapshot,
            over.model_copy(update={"compare": [MeasureCompare(measure=3, op=">", value=1)]}),
        )


def test_a_cohort_counts_each_players_purchases_within_days_of_their_own_signup():
    import sqlglot

    from knoria_core.query.spec import ColumnRef, Window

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
    compiled = compile_spec(snapshot, spec)
    sqlglot.parse_one(compiled.sql, dialect="trino")
    assert "date_trunc('month', t1.\"signup_date\")" in compiled.sql
    assert (
        'try(date(substr(CAST(t0."purchase_date" AS VARCHAR), 1, 10))) >= '
        "date_add('day', 0, t1.\"signup_date\")"
    ) in compiled.sql
    assert "< date_add('day', 90, t1.\"signup_date\")" in compiled.sql
    assert any("결제일이(가) 가입일부터 90일 이내인 행만" in n for n in compiled.notes)


def _parses(sql: str) -> str:
    import sqlglot

    sqlglot.parse_one(sql, dialect="trino")
    return sql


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
    sql = _parses(compile_spec(SNAPSHOT, spec).sql)
    assert 'sum("b0") OVER (ORDER BY "d0" ROWS UNBOUNDED PRECEDING) AS "m1"' in sql
    assert 'lag("b0") OVER (ORDER BY "d0")' in sql
    assert 'avg("b0") OVER (ORDER BY "d0" ROWS BETWEEN 2 PRECEDING AND CURRENT ROW)' in sql
    assert sql.endswith("ORDER BY 1 ASC LIMIT 100")

    share = compile_spec(
        SNAPSHOT,
        by_country(
            measures=[revenue, Measure(label="비중", derive=Derived(op="share", of=0))],
            period=JULY,
        ),
    )
    assert 'CAST("b0" AS DOUBLE) / nullif(sum("b0") OVER (), 0) AS "m1"' in _parses(share.sql)

    with pytest.raises(CompileError, match="시간 기준"):
        compile_spec(
            SNAPSHOT,
            by_country(
                measures=[revenue, Measure(label="누적", derive=Derived(op="running_total", of=0))]
            ),
        )
    with pytest.raises(CompileError, match="집계한 측정값에서만"):
        compile_spec(
            SNAPSHOT,
            by_country(
                measures=[
                    revenue,
                    Measure(label="x", derive=Derived(op="difference", of=0, other=1)),
                ]
            ),
        )


def test_a_measure_moved_in_time_is_read_over_the_period_before_and_met_on_the_breakdown():
    spec = by_country(
        measures=[
            Measure(metric="dw.sales.revenue", label="이번 달"),
            Measure(metric="dw.sales.revenue", label="지난 달", period_shift="previous"),
            Measure(label="증감률", derive=Derived(op="change_rate", of=0, other=1)),
        ],
        period=JULY,
    )
    compiled = compile_spec(SNAPSHOT, spec)
    sql = _parses(compiled.sql)
    assert "FULL OUTER JOIN" in sql
    assert "BETWEEN '2026-06-01' AND '2026-06-30'" in sql
    assert "coalesce(coalesce(" not in sql
    assert '("b0" AS DOUBLE) - "b1") / nullif("b1", 0) AS "m2"' in sql
    assert any("직전 기간" in n for n in compiled.notes)
    year = compile_spec(
        SNAPSHOT,
        by_country(
            measures=[
                Measure(metric="dw.sales.revenue", label="올해"),
                Measure(metric="dw.sales.revenue", label="작년", period_shift="year_ago"),
            ],
            period=JULY,
        ),
    )
    assert "2025-07-01" in _parses(year.sql) or "20250701" in year.sql
    with pytest.raises(CompileError, match="기간이 필요"):
        compile_spec(
            SNAPSHOT,
            by_country(
                measures=[Measure(metric="dw.sales.revenue", label="x", period_shift="previous")]
            ),
        )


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
    compiled = compile_spec(SNAPSHOT, spec)
    sql = _parses(compiled.sql)
    assert 'row_number() OVER (PARTITION BY "d0" ORDER BY "m0" DESC NULLS LAST) AS rn' in sql
    assert "WHERE rn <= 3" in sql
    assert sql.endswith("OFFSET 20 LIMIT 100")
    assert '"rn"' not in sql.split(" FROM ")[0]


def test_numbers_fall_in_ranges_and_rows_are_kept_by_whether_another_table_has_theirs():
    binned = compile_spec(
        SNAPSHOT,
        QuerySpec(
            answerable=True,
            measures=[Measure(aggregation="count", table="dw.sales", label="건수")],
            dimensions=[Dimension(table="dw.sales", column="amt", label="금액대", bins=[10, 100])],
        ),
    )
    sql = _parses(binned.sql)
    assert "WHEN t0.\"amt\" < 10 THEN '< 10'" in sql and "ELSE '≥ 100'" in sql
    assert "'10~100'" in sql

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
    compiled = compile_spec(
        snapshot,
        by_country(
            memberships=[
                Membership(
                    table="dw.refunds",
                    present=False,
                    filters=[
                        Condition(table="dw.refunds", column="reason", op="like", value="%fraud%")
                    ],
                )
            ]
        ),
    )
    sql = _parses(compiled.sql)
    assert 'NOT EXISTS (SELECT 1 FROM "dw"."refunds" e0 WHERE e0."guid" = ' in sql
    assert "CAST(e0.\"reason\" AS VARCHAR) LIKE '%fraud%'" in sql
    assert "refunds에 행이 없는 users만 셌습니다." in compiled.notes


def test_ranges_patterns_and_missing_values_are_conditions():
    table = SALES
    assert condition_sql(table, "amt", "between", ["10", "20"]) == '"amt" BETWEEN 10 AND 20'
    assert condition_sql(table, "guid", "is null", "") == '"guid" IS NULL'
    assert (
        condition_sql(table, "guid", "not like", "x%") == "CAST(\"guid\" AS VARCHAR) NOT LIKE 'x%'"
    )
    with pytest.raises(LiteralError):
        condition_sql(table, "amt", "between", ["10"])


def test_a_cohorts_size_stays_whole_while_its_figures_keep_to_their_window():
    from knoria_core.query.spec import ColumnRef, Window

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
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(aggregation="count", table="g.players", label="가입자"),
            Measure(aggregation="sum", table="g.purchases", column="amount", label="90일 결제"),
            Measure(label="1인당", derive=Derived(op="ratio", of=1, other=0)),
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
    sql = _parses(compile_spec(snapshot, spec).sql)
    players_part, purchases_part = sql.split(" SELECT coalesce(")[0].split("), p1 AS (")
    assert "date_add" not in players_part
    assert "date_add('day', 90" in purchases_part
    assert 'CAST("b1" AS DOUBLE) / nullif("b0", 0) AS "m2"' in sql


def test_figures_made_after_aggregating_pass_the_firewall_of_a_person_kept_from_a_column():
    from knoria_core.query.firewall import DataScope, guard_sql, source_columns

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
        sql = compile_spec(SNAPSHOT, spec).sql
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
    no_purchase = Membership(table="g.purchases", present=False)

    def spec(measure, *memberships):
        return QuerySpec(answerable=True, measures=[measure], memberships=list(memberships))

    players = Measure(
        aggregation="count_distinct", table="g.sessions", column="player_id", label="플레이어"
    )
    # A count of distinct players with a session: players who never purchased, not games.
    compiled = compile_spec(snapshot, spec(players, Membership(table="g.sessions"), no_purchase))
    sql = _parses(compiled.sql)
    assert sql.count("EXISTS") == 1  # a session's own table always has it
    assert 'NOT EXISTS (SELECT 1 FROM "g"."purchases" e0 WHERE e0."player_id" = ' in sql
    assert "purchases에 행이 없는 players만 셌습니다." in compiled.notes

    # Rows counted, nothing saying whose: asked, not chosen by name.
    rows = Measure(aggregation="count", table="g.sessions", label="세션")
    with pytest.raises(CompileError, match="대상이 여럿"):
        compile_spec(snapshot, spec(rows, no_purchase))
    games = compile_spec(
        snapshot, spec(rows, no_purchase.model_copy(update={"subject": "g.games"}))
    ).sql
    assert 'e0."game_id" = ' in games


def test_before_and_after_a_date_picked_from_another_table_of_the_same_subject():
    from knoria_core.query.spec import ColumnRef, Window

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
    compiled = compile_spec(snapshot, spec)
    sql = _parses(compiled.sql)
    # The latest patch of each session's own game, picked beside the rows, not joined.
    picked = 'FROM "g"."patches" a0 WHERE a0."game_id" = t1."game_id")'
    assert f'(SELECT max(a0."release_date") {picked}' in sql
    assert "date_add('day', -7, (SELECT max(" in sql
    assert 'avg(CASE WHEN t0."session_date" >= ' in sql
    assert '(CAST("b1" AS DOUBLE) - "b0") / nullif("b0", 0) AS "m2"' in sql
    assert (
        "패치 전 7일: session_date이(가) games마다 가장 늦은 patches의 release_date 전 7일인 "
        "행만 셌습니다." in compiled.notes
    )

    # A version named: that patch's date.
    named = around(
        0, 7, anchor_filters=[Condition(table="g.patches", column="version", op="=", value="7.0")]
    )
    sql = _parses(
        compile_spec(
            snapshot,
            spec.model_copy(
                update={
                    "measures": [playtime("7.0 이후", named)],
                }
            ),
        ).sql
    )
    assert "a0.\"version\" = '7.0'" in sql


def test_the_time_from_one_date_of_each_subject_to_another_is_aggregated():
    from knoria_core.query.spec import Between, DatePoint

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
    compiled = compile_spec(snapshot, spec)
    sql = _parses(compiled.sql)
    first = (
        '(SELECT min(a0."purchase_date") FROM "g"."purchases" a0 '
        'WHERE a0."player_id" = t0."player_id")'
    )
    assert (
        f"approx_percentile(date_diff('day', t0.\"signup_date\", {first}), 1, 0.5, 0.0001)" in sql
    )
    assert (
        "첫 결제까지 소요일: signup_date부터 players마다 가장 이른 purchases의 purchase_date까지 "
        "일 수를 행마다 계산했습니다."
    ) in compiled.notes

    hours = to_first_purchase.model_copy(
        update={
            "unit": "hour",
            "end": DatePoint(table="g.purchases", column="paid_at", pick="earliest"),
        }
    )
    sql = _parses(
        compile_spec(
            snapshot,
            spec.model_copy(
                update={"measures": [spec.measures[0].model_copy(update={"between": hours})]}
            ),
        ).sql
    )
    assert (
        'date_diff(\'hour\', CAST(t0."signup_date" AS TIMESTAMP), (SELECT min(a0."paid_at")' in sql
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
    refunded = Membership(table="dw.refunds")
    grouped = compile_spec(
        snapshot,
        by_country(dimensions=[Dimension(table="dw.refunds", label="환불", membership=refunded)]),
    ).sql
    assert 'LEFT JOIN (SELECT DISTINCT "guid" AS k FROM "dw"."refunds"' in _parses(grouped)
    assert "CASE WHEN g0.k IS NOT NULL THEN '있음' ELSE '없음' END AS \"d0\"" in grouped

    # With and without at once leaves nothing: said, not run.
    with pytest.raises(CompileError, match="남는 행이 없습니다"):
        compile_spec(
            snapshot,
            by_country(memberships=[refunded, refunded.model_copy(update={"present": False})]),
        )
    # Two measures computed alike under two names read as two groups: said, not run.
    revenue = Measure(metric="dw.sales.revenue", label="있음")
    with pytest.raises(CompileError, match="계산이 같은"):
        compile_spec(
            snapshot, by_country(measures=[revenue, revenue.model_copy(update={"label": "없음"})])
        )


def test_a_spec_wrapped_or_out_of_shape_is_unwrapped_or_sent_back_once():
    from knoria_core.query.intent import _unwrapped

    good = by_country().model_dump(mode="json")
    assert _unwrapped({"$PARAMETER_NAME": "query", "$PARAMETER_VALUE": good}) == good
    assert _unwrapped({"query": json.dumps(good)}) == good

    class Model(FakeModel):
        def converse(self, **request):
            self.spec = {"$PARAMETER_NAME": "query"} if not self.calls else good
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
    assert "QuerySpec 형식이 아니었습니다" in model.calls[1]["messages"][-1]["content"][0]["text"]


PATH_DAY = date(2026, 9, 24)
SHAPE = {"answerable": False, "reason": "표현할 수 없음", "unsupported": "집계한 값을 다시 집계"}


def ask(model, run_sql, later=(), heard=None):
    return answer(
        "질문",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=run_sql,
        today=PATH_DAY,
        later=later,
        on_path=heard.append if heard is not None else None,
    )


def test_a_question_the_spec_cannot_say_goes_to_each_later_path_in_turn():
    tried = []

    def ontop(question, snapshot):
        tried.append("ontop")
        return PathAnswer(status="failed", message="Ontop이 번역하지 못함", source="SELECT ?x")

    def direct(question, snapshot):
        tried.append("direct")
        return PathAnswer(
            status="answered", sql="SELECT 1", columns=["값"], rows=[["1"]], notes=["가정"]
        )

    heard: list[str] = []
    result = ask(
        FakeModel(SHAPE),
        lambda *_: result_rows(),
        [Path("ontop", ontop), Path("direct", direct)],
        heard,
    )
    assert (result.status, result.engine, result.rows) == ("answered", "direct", [["1"]])
    assert tried == ["ontop", "direct"] and heard == ["queryspec", "ontop", "direct"]
    [spec, by_ontop] = result.fallthrough
    assert (spec.engine, spec.kind, spec.shape) == ("queryspec", "shape", "집계한 값을 다시 집계")
    assert (by_ontop.engine, by_ontop.kind) == ("ontop", "failed")
    assert "가정" in result.notes


def test_an_answer_the_spec_gives_goes_no_further():
    called = []
    result = ask(
        FakeModel(by_country().model_dump(mode="json")),
        lambda *_: result_rows(),
        [Path("direct", lambda *_: called.append(1) or PathAnswer(status="failed"))],
    )
    assert (result.engine, result.fallthrough, called) == ("queryspec", [], [])


def test_figures_all_empty_fall_through_and_when_no_path_answers_the_first_answer_stays():
    empty = QueryResult(
        columns=["d0", "d0_name", "m0"], rows=[["KR", "대한민국", None]], scanned_bytes=0
    )

    def refuses(question, snapshot):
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
        return QueryResult(columns=["국가", "매출"], rows=[["KR", "10"]], scanned_bytes=7)

    got = answer_directly(
        "국가별 매출", SNAPSHOT, client=model, model_id="m", run_sql=run, today=PATH_DAY
    )
    assert got.status == "answered" and got.rows == [["KR", "10"]] and ran[0][0] == "dw.sales"
    assert "column not found" in model.calls[1]["messages"][-1]["content"][0]["text"]
    # The published metrics reach the model as the SQL that computes them.
    assert any("sum(" in m["sql"] for m in catalog(SNAPSHOT)["metrics"])


def test_sql_that_reads_a_table_but_not_its_rule_says_so():
    from knoria_core.knowledge.model import ColumnKnowledge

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
    assert any("test_yn" in n or "규칙" in n for n in got.notes)


def test_a_share_within_the_only_breakdown_is_sent_back_and_a_cut_answer_says_so():
    revenue = Measure(metric="dw.sales.revenue", label="매출")
    with pytest.raises(CompileError, match="모두 100%"):
        compile_spec(
            SNAPSHOT,
            by_country(
                measures=[
                    revenue,
                    Measure(label="비중", derive=Derived(op="share", of=0, within=0)),
                ]
            ),
        )
    many = QueryResult(
        columns=["d0", "d0_name", "m0"],
        rows=[["KR", "대한민국", "1"]] * 2,
        scanned_bytes=0,
    )
    result = answer(
        "국가별 매출",
        SNAPSHOT,
        client=FakeModel(by_country(limit=2).model_dump(mode="json")),
        model_id="m",
        run_sql=lambda *_: many,
        today=date(2026, 9, 24),
    )
    assert any("2행에서 잘렸습니다" in n for n in result.notes)


def test_a_query_over_another_aggregates_the_rows_the_inner_one_made():
    from knoria_core.query.spec import InnerQuery

    per_user = InnerQuery(
        measures=[Measure(metric="dw.sales.revenue", label="대상별 매출")],
        dimensions=[
            Dimension(table="dw.sales", column="guid", label="대상"),
            Dimension(table="dw.sales", column="country_cd", label="국가"),
        ],
        period=JULY,
    )
    spec = QuerySpec(
        answerable=True,
        over=per_user,
        measures=[Measure(aggregation="median", table="over", column="m0", label="중앙값")],
        dimensions=[Dimension(table="over", column="d1", label="국가")],
    )
    compiled = compile_spec(SNAPSHOT, spec)
    sql = _parses(compiled.sql)
    assert sql.startswith(
        'SELECT q."d1" AS "d0", q."d1_name" AS "d0_name", approx_percentile(q."m0", 1, 0.5, 0.0001)'
    )
    assert ") q GROUP BY 1, 2 ORDER BY 3 DESC NULLS LAST LIMIT 100" in sql
    # The inner query keeps the knowledge's rules: the metric's filter, the period.
    assert "expt_yn" in sql and "2026-07-31" in sql
    assert compiled.name_columns == {"d0": "col_06"}
    assert compiled.notes[0].startswith("먼저 대상, 국가마다 대상별 매출을(를) 구한 뒤")

    # How many subjects fall in each range of their totals, kept to those above a line.
    ranges = spec.model_copy(
        update={
            "measures": [Measure(aggregation="count", table="over", label="대상 수")],
            "dimensions": [Dimension(table="over", column="m0", label="매출 구간", bins=[10, 100])],
            "filters": [Condition(table="over", column="m0", op=">", value="0")],
        }
    )
    sql = _parses(compile_spec(SNAPSHOT, ranges).sql)
    assert 'CASE WHEN q."m0" IS NULL THEN NULL WHEN q."m0" < 10 THEN \'< 10\'' in sql
    assert 'WHERE q."m0" > 0 GROUP BY 1 ORDER BY min(q."m0")' in sql

    with pytest.raises(CompileError, match="안쪽 결과에 없는 컬럼"):
        compile_spec(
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
    sql = _parses(compile_spec(SNAPSHOT, share).sql)
    assert 'nullif(sum("b0") OVER (PARTITION BY "d0"), 0) AS "m1"' in sql
    assert ") q GROUP BY 1, 2, 3) s0" in sql  # the composed rows, unranked, as a part
    with pytest.raises(CompileError, match="기간을 옮겨"):
        compile_spec(
            SNAPSHOT,
            share.model_copy(
                update={
                    "period": JULY,
                    "measures": [
                        Measure(aggregation="count", table="over", label="n"),
                        Measure(
                            aggregation="count", table="over", label="전", period_shift="previous"
                        ),
                    ],
                }
            ),
        )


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
    sql = _parses(compile_spec(snapshot, spec).sql)
    # The campaigns read their game through their own join, not the purchases' column.
    assert 'SELECT t1."game_id" AS "d0", sum(t0."spend")' in sql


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
    assert "수치가 모두 비었습니다" in model.calls[1]["messages"][-1]["content"][0]["text"]


def test_a_breakdown_by_a_tables_own_key_shows_the_name_it_holds_beside_it():
    guilds = TableKnowledge(
        id="g.guilds",
        source_id="s",
        database="g",
        name="guilds",
        role="dimension",
        key_columns=["guild_id"],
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
    compiled = compile_spec(snapshot, spec)
    assert 't0."guild_name" AS "d0_name"' in _parses(compiled.sql)
    assert compiled.name_columns == {"d0": "guild_name"}
    # By the name itself: nothing beside it.
    by_name = spec.model_copy(
        update={"dimensions": [Dimension(table="g.guilds", column="guild_name", label="길드")]}
    )
    assert "d0_name" not in compile_spec(snapshot, by_name).sql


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
    retry = model.calls[2]["messages"][-1]["content"][0]["text"]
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
    result = ask(
        FakeModel({"answerable": False, "reason": "환불 사유를 담은 컬럼이 없습니다."}),
        lambda *_: result_rows(),
        [Path("direct", lambda *_: called.append(1) or PathAnswer(status="answered"))],
    )
    assert (result.status, result.message) == (
        "not_answerable",
        "환불 사유를 담은 컬럼이 없습니다.",
    )
    assert [f.kind for f in result.fallthrough] == ["not_answerable"] and called == []


def test_the_spec_is_written_by_the_engine_the_deployment_chose():
    from knoria_core.query.engines import ENGINES, Authored, spec_engine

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


def test_a_value_that_does_not_fit_its_column_is_sent_back_not_raised():
    from knoria_core.query.spec import Condition as Filter_

    spec = by_country(filters=[Filter_(table="dw.sales", column="amt", op="=", value="<UNKNOWN>")])
    with pytest.raises(CompileError, match="타입에 맞지 않습니다"):
        compile_spec(SNAPSHOT, spec)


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
    from knoria_core.query.spec import InnerQuery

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
    sql = _parses(compile_spec(SNAPSHOT, spec).sql)
    assert 'min_by(t0."country_cd", t0."payment_time") AS "m0"' in sql
    assert sql.startswith('SELECT q."m0" AS "d0", count(*) AS "m0" FROM (')
    # A string, not a number: a condition on it is written as text.
    kept = spec.model_copy(
        update={"filters": [Condition(table="over", column="m0", op="=", value="KR")]}
    )
    assert "q.\"m0\" = 'KR'" in compile_spec(SNAPSHOT, kept).sql
    with pytest.raises(CompileError, match="column과 by"):
        compile_spec(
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


def test_rows_during_another_tables_periods_are_counted_with_that_periods_columns():
    from knoria_core.query.spec import ColumnRef, During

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
    compiled = compile_spec(snapshot, spec)
    sql = _parses(compiled.sql)
    assert (
        'JOIN "g"."events" p0 ON p0."game_id" = t1."game_id" AND t0."paid_on" >= p0."starts" '
        'AND t0."paid_on" <= p0."ends" AND p0."kind" != \'test\''
    ) in sql
    assert sql.startswith('SELECT p0."kind" AS "d0", sum(t0."amount") AS "m0"')
    assert any("기간마다 한 번씩" in n for n in compiled.notes)


def test_a_list_the_model_wrote_as_json_text_is_read_as_the_list():
    from knoria_core.query.shapes import write_probes

    wrapped = {"probes": json.dumps({"probes": [{"shape": "total", "question": "국가별 건수"}]})}
    assert write_probes({}, FakeModel(wrapped), "m") == {"total": "국가별 건수"}


def test_a_list_of_which_ones_and_rows_matched_on_an_identifier_named_alike():
    refunds = TableKnowledge(
        id="dw.refunds",
        source_id="s",
        database="dw",
        name="refunds",
        role="event",
        columns=[ColumnKnowledge(name="guid", type="string", role="identifier")],
    )
    snapshot = SNAPSHOT.model_copy(update={"tables": [*SNAPSHOT.tables, refunds]})
    # Which ones: the breakdown's values, listed, kept to those with no refund.
    spec = QuerySpec(
        answerable=True,
        dimensions=[Dimension(table="dw.sales", column="guid", label="대상")],
        memberships=[Membership(table="dw.refunds", present=False)],
    )
    compiled = compile_spec(snapshot, spec)
    sql = _parses(compiled.sql)
    assert sql.startswith('SELECT t0."guid" AS "d0" FROM "dw"."sales" t0')
    # No join between sales and refunds: the guid both name.
    assert 'NOT EXISTS (SELECT 1 FROM "dw"."refunds" e0 WHERE e0."guid" = t0."guid")' in sql
    assert sql.endswith("GROUP BY 1 ORDER BY 1 ASC LIMIT 100")

    # A date written as text that is no date ("_") reads as none, not as a failed query.
    from knoria_core.query.compile import _as_day

    assert _as_day(SALES, "payment_time", "x") == "try(date(substr(CAST(x AS VARCHAR), 1, 10)))"


def test_the_share_of_subjects_past_a_line_counts_them_on_the_numerator_alone():
    from knoria_core.query.spec import InnerQuery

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
    sql = _parses(compile_spec(SNAPSHOT, spec).sql)
    assert 'count(CASE WHEN q."m0" > 100 THEN 1 END) AS "m0", count(*) AS "m1"' in sql
    assert 'CAST("b0" AS DOUBLE) / nullif("b1", 0) AS "m2"' in sql


def test_of_several_identifiers_named_alike_the_one_keying_an_entity_ties_the_tables():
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
        }
    )
    kept = by_country(memberships=[Membership(table="dw.refunds", present=False)])
    sql = compile_spec(snapshot, kept).sql
    assert 'e0."guid" = t0."guid"' in sql  # the users' key, not the order's
    # With nothing to tell them apart, it asks.
    alone = snapshot.model_copy(update={"joins": SNAPSHOT.joins})
    with pytest.raises(CompileError, match="식별자가 여럿"):
        compile_spec(alone, kept)


def test_a_month_so_far_is_set_against_the_same_days_of_the_month_before():
    spec = by_country(
        measures=[
            Measure(metric="dw.sales.revenue", label="이번 달"),
            Measure(metric="dw.sales.revenue", label="지난달", period_shift="previous"),
        ],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 20)),
    )
    sql = compile_spec(SNAPSHOT, spec).sql
    assert "BETWEEN '2026-06-01' AND '2026-06-20'" in sql


def test_periods_without_rows_are_filled_with_zero_and_carried_by_running_totals():
    daily = Dimension(table="dw.sales", column="payment_time", label="일", time_grain="day", fill=True)
    revenue = Measure(metric="dw.sales.revenue", label="매출")
    spec = QuerySpec(
        answerable=True,
        measures=[revenue, Measure(label="누적", derive=Derived(op="running_total", of=0))],
        dimensions=[daily],
        period=JULY,
    )
    sql = _parses(compile_spec(SNAPSHOT, spec).sql)
    assert (
        "FROM UNNEST(sequence(CAST(date_trunc('day', DATE '2026-07-01') AS DATE), "
        "CAST(date_trunc('day', DATE '2026-07-31') AS DATE), INTERVAL '1' DAY)) AS u(d)) c "
        "LEFT JOIN ("
    ) in sql
    assert 'coalesce(s0."m0", 0) AS "b0"' in sql and 'c.d AS "d0"' in sql
    assert 'sum("b0") OVER (ORDER BY "d0" ROWS UNBOUNDED PRECEDING)' in sql
    # With no period, from the first period the rows hold to the last.
    open_ended = compile_spec(SNAPSHOT, spec.model_copy(update={"period": None})).sql
    assert "min(CAST(r0.d0 AS DATE)) AS low" in _parses(open_ended)
    with pytest.raises(CompileError, match="시간 기준 하나로만"):
        compile_spec(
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
    from knoria_core.query.spec import Gap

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
    compiled = compile_spec(SNAPSHOT, spec)
    sql = _parses(compiled.sql)
    moment = 'try(date(substr(CAST(g."payment_time" AS VARCHAR), 1, 10)))'
    assert (
        f"FROM (SELECT g.*, date_diff('day', lag({moment}) OVER (PARTITION BY g.\"guid\" "
        f'ORDER BY {moment}), {moment}) AS "gap0" FROM "dw"."sales" g) t0'
    ) in sql
    assert 'avg(t0."gap0") AS "m0"' in sql
    assert any("직전 행부터" in n for n in compiled.notes)


def test_of_each_months_subjects_those_back_the_month_after_are_counted():
    from knoria_core.query.spec import ColumnRef, Presence

    subjects = Measure(aggregation="count_distinct", table="dw.sales", column="guid", label="활동")
    back = subjects.model_copy(
        update={
            "label": "다음 달에도",
            "presence": [
                Presence(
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
    compiled = compile_spec(SNAPSHOT, spec)
    sql = _parses(compiled.sql)
    day = 'try(date(substr(CAST("payment_time" AS VARCHAR), 1, 10)))'
    assert (
        f"LEFT JOIN (SELECT DISTINCT \"guid\" AS k, date_trunc('month', {day}) AS p "
        'FROM "dw"."sales" WHERE "guid" IS NOT NULL) h0 ON h0.k = t0."guid" AND h0.p = '
        "date_add('month', 1, date_trunc('month', "
    ) in sql
    assert 'count(DISTINCT CASE WHEN h0.k IS NOT NULL THEN t0."guid" END) AS "m1"' in sql
    assert any("1달 뒤에 행이 있는 대상만" in n for n in compiled.notes)


def test_a_funnel_counts_the_subjects_reaching_each_step_after_the_one_before():
    from knoria_core.query.spec import Funnel, Step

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
        period=JULY,
    )
    compiled = compile_spec(SNAPSHOT, spec)
    sql = _parses(compiled.sql)
    assert 'WHERE t1."guid" IS NOT NULL AND t1."user_type_cd" = \'NEW\'' in sql
    assert 'LEFT JOIN (SELECT t2."guid" AS k, min(' in sql and "f2 ON f2.k = f1.k" in sql
    assert (
        "WHEN 3 THEN s1 IS NOT NULL AND s2 IS NOT NULL AND s3 IS NOT NULL AND s2 >= s1 AND s3 >= s2"
        in sql
    )
    assert "CROSS JOIN (VALUES (1, '신규'), (2, '복귀'), (3, '유지')) AS u(i, label)" in sql
    assert compiled.labels == ["순서", "단계", "도달한 대상", "첫 단계 대비"]

    # The answer shows the funnel's own columns, not a breakdown's.
    rows = QueryResult(
        columns=["i", "label", "n", "r"], rows=[["1", "신규", "10", "1.0"]], scanned_bytes=0
    )
    result = answer(
        "퍼널",
        SNAPSHOT,
        client=FakeModel(spec.model_dump(mode="json")),
        model_id="m",
        run_sql=lambda *_: rows,
        today=date(2026, 9, 24),
    )
    assert (result.columns, result.rows) == (compiled.labels, [["1", "신규", "10", "1.0"]])


def test_a_funnels_steps_may_lie_in_different_tables():
    from knoria_core.query.spec import Funnel, Step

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
    sql = _parses(compile_spec(snapshot, spec).sql)
    assert 'min(t2."refunded_at") AS s FROM "dw"."refunds" t2' in sql
    paid = 'min(try(CAST(CAST(t1."payment_time" AS VARCHAR) AS TIMESTAMP))) AS s FROM "dw"."sales" t1'
    assert paid in sql


def test_distinct_subjects_so_far_count_each_subject_once_on_its_first_day():
    from knoria_core.query.spec import InnerQuery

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
    sql = _parses(compile_spec(SNAPSHOT, spec).sql)
    assert 'date_trunc(\'day\', try(date(substr(CAST(q."m0" AS VARCHAR), 1, 10)))) AS "d0"' in sql
    assert 'min(t0."payment_time") AS "m0"' in sql
    assert 'sum("b0") OVER (ORDER BY "d0" ROWS UNBOUNDED PRECEDING) AS "m1"' in sql


def test_a_retention_whose_next_period_the_data_does_not_hold_yet_is_sent_back():
    from knoria_core.query.spec import ColumnRef, Presence

    subjects = Measure(aggregation="count_distinct", table="dw.sales", column="guid", label="활동")
    back = subjects.model_copy(
        update={
            "label": "다음 달에도",
            "presence": [
                Presence(
                    table="dw.sales",
                    date="payment_time",
                    of=ColumnRef(table="dw.sales", column="payment_time"),
                )
            ],
        }
    )
    # The sales hold July 29th at the newest: August has no rows yet.
    spec = QuerySpec(answerable=True, measures=[subjects, back], period=JULY)
    with pytest.raises(CompileError, match="아직 없습니다"):
        compile_spec(SNAPSHOT, spec)
    june = Period(start=date(2026, 6, 1), end=date(2026, 6, 30))
    assert "h0" in compile_spec(SNAPSHOT, spec.model_copy(update={"period": june})).sql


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
    snapshot = SNAPSHOT.model_copy(update={"tables": [*SNAPSHOT.tables, refunds, members]})
    with pytest.raises(CompileError, match=r"이을 수 있는 테이블: dw\.members\(member_no\)"):
        compile_spec(snapshot, by_country(memberships=[Membership(table="dw.refunds")]))


def test_a_column_written_as_text_is_read_as_that_column_and_the_data_newest_day_is_said():
    from knoria_core.query.intent import _newest_data
    from knoria_core.query.spec import ColumnRef, During

    during = During.model_validate(
        {"column": "dw.sales.payment_time", "table": "dw.events", "start": "s", "end": "e"}
    )
    assert during.column == ColumnRef(table="dw.sales", column="payment_time")
    assert _newest_data(SNAPSHOT) == "2026-07-29"
    model = FakeModel(by_country().model_dump(mode="json"))
    to_spec("국가별 매출", SNAPSHOT, model, "m", date(2026, 9, 24))
    assert '"data_until": "2026-07-29"' in model.calls[0]["messages"][-1]["content"][0]["text"]


def test_the_reader_is_told_what_a_published_metric_computes():
    from knoria_core.query.review import read_of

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
    from knoria_core.untrusted import BLOCK

    model = FakeModel(by_country().model_dump(mode="json"))
    to_spec("국가별 매출", SNAPSHOT, model, "m", date(2026, 9, 24))
    [call] = model.calls
    assert BLOCK in call["system"]
    # Before the catalog, whose descriptions and values come from the data.
    assert call["system"].index(BLOCK) < next(
        i for i, b in enumerate(call["system"]) if b.get("text", "").startswith("CATALOG ")
    )


def test_one_figure_defined_on_several_tables_is_listed_alike_with_each_tables_role():
    from knoria_core.query.intent import catalog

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
    found = {m["id"]: m for m in catalog(snapshot)["metrics"]}
    assert found["dw.sales.payers"]["alike"] == ["dw.user_daily.payers"]
    assert found["dw.user_daily.payers"]["table_role"] == "snapshot"
    assert found["dw.sales.payers"]["table_role"] == "event"
    assert "alike" not in found["dw.sales.revenue"]
