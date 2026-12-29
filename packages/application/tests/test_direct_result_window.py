"""The real Direct/ScopedSql/cap/Answer boundary consumes the producer's window."""

from datetime import date, timedelta
from types import SimpleNamespace

import duckdb
import pytest
import sqlglot

from application.knowledge.evaluation_results import full_sql
from application.questions.question_runner import QuestionRunner
from core.analysis.athena import QueryResult
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)
from core.query.answer import _later_outside, answer
from core.query.direct import WrittenSql
from core.query.direct_order import direct_window
from core.query.engines import ReplayEngine
from core.query.firewall import EVERYTHING
from core.query.path import PathAnswer
from core.query.read import answer_read
from core.query.result_window import authored_window
from core.query.spec import Dimension, Measure, QuerySpec

TABLE = TableKnowledge(
    id="dw.sales",
    source_id="source",
    database="dw",
    name="sales",
    role="event",
    columns=[
        ColumnKnowledge(name="day", type="date", role="time"),
        ColumnKnowledge(name="category", type="varchar"),
        ColumnKnowledge(name="amount", type="bigint"),
        ColumnKnowledge(name="excluded", type="varchar", excludes_rows_when="Y"),
    ],
)
KNOWN = KnowledgeSnapshot(
    project_id="p",
    version=1,
    created_at="2026-01-01T00:00:00Z",
    tables=[TABLE],
    joins=[],
    metrics=[],
    concepts=[],
    code_domains=[],
    analysis_runs=[],
)


class Model:
    def converse(self, **request):
        assert request["toolConfig"]["toolChoice"]["tool"]["name"] == "record_query"
        return {
            "output": {
                "message": {
                    "content": [
                        {
                            "toolUse": {
                                "input": {
                                    "answerable": False,
                                    "reason": "표현할 수 없음",
                                    "unsupported": "집계한 값을 다시 집계",
                                }
                            }
                        }
                    ]
                }
            },
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


def run(
    database,
    monkeypatch,
    sql,
    *,
    snapshot=KNOWN,
    question="집계 결과",
    copy_queries=False,
    time_axis=None,
    count_queries=False,
):
    executed, written = [], []
    model = Model()

    def write(*_args, **_kwargs):
        written.append(sql)
        return WrittenSql(answerable=True, sql=sql, time_axis=time_axis), {}

    def query_factory(source, *_args, **_options):
        assert source.id == TABLE.source_id

        def execute(text):
            executed.append(text)
            result = database.execute(sqlglot.transpile(text, read="trino", write="duckdb")[0])
            return QueryResult(
                columns=[column[0] for column in result.description],
                rows=[
                    [None if value is None else str(value) for value in row]
                    for row in result.fetchall()
                ],
                scanned_bytes=17,
            )

        return execute

    monkeypatch.setattr("core.query.direct.write_sql", write)
    runner = QuestionRunner(
        questions=None,
        knowledge=None,
        artifacts=None,
        sources=SimpleNamespace(get=lambda *_: SimpleNamespace(id=TABLE.source_id)),
        verified=SimpleNamespace(list=lambda *_: []),
        model_id="synthetic",
        model_client=lambda: model,
        query_factory=query_factory,
        direct=True,
        translate=None,
        review=False,
        operational=False,
    )
    got = answer(
        question,
        snapshot,
        client=model,
        model_id="synthetic",
        run_sql=runner.sql_runner(snapshot.project_id, snapshot, EVERYTHING)
        if copy_queries or count_queries
        else lambda *_: pytest.fail("A window must not trigger an eager count"),
        today=date(2026, 1, 1),
        later=runner.later(snapshot.project_id, EVERYTHING, today=date(2026, 1, 1)),
        check=False,
    )
    assert len(written) == 1
    assert len(executed) == (3 if copy_queries else 2 if count_queries else 1)
    return got, executed[0]


@pytest.fixture
def database():
    with duckdb.connect(config={"threads": 1}) as db:
        db.execute("CREATE SCHEMA dw")
        db.execute(
            "CREATE TABLE dw.sales(day DATE, category VARCHAR, amount BIGINT, excluded VARCHAR)"
        )
        yield db


@pytest.mark.parametrize("count", [999, 1000, 1001, 1100])
def test_latest_selection_survives_real_runner_and_answer_cut(database, monkeypatch, count):
    start = date(2020, 1, 1)
    database.executemany(
        "INSERT INTO dw.sales VALUES (?, ?, ?, ?)",
        [(start + timedelta(days=i), "a", i + 1, "N") for i in range(count)]
        # A newer excluded row must never enter the chosen window.
        + [(date(2030, 1, 1), "a", 999999, "Y")],
    )
    got, executed = run(
        database,
        monkeypatch,
        "SELECT day AS day, SUM(amount) AS total FROM dw.sales GROUP BY day",
        time_axis="day",
    )
    assert got.status == "answered" and got.engine == "direct"
    assert got.rows == [
        [(start + timedelta(days=i)).isoformat(), str(i + 1)]
        for i in range(max(0, count - 1000), count)
    ]
    assert "__policy_row" in executed and "excluded" in executed
    assert "2030-01-01" not in str(got.rows)
    assert any(note.code == "answer.truncated_newest" for note in got.notes) is (count > 1000)
    assert got._count_rows is None
    assert got.column_schema is not None
    assert [column.role for column in got.column_schema.columns] == ["unknown", "unknown"]
    assert "result_window" not in got.model_dump(mode="json")


@pytest.mark.parametrize("limit", [1000, 2000])
def test_authored_order_offset_and_limit_keep_selection_without_inventing_a_total(
    database, monkeypatch, limit
):
    start = date(2020, 1, 1)
    database.executemany(
        "INSERT INTO dw.sales VALUES (?, ?, ?, 'N')",
        [(start + timedelta(days=i), "a", i) for i in range(1100)],
    )
    got, executed = run(
        database,
        monkeypatch,
        f"SELECT day, amount FROM dw.sales ORDER BY day ASC LIMIT {limit} OFFSET 7",
    )
    assert got.status == "answered"
    assert got.rows == [[(start + timedelta(days=i)).isoformat(), str(i)] for i in range(7, 1007)]
    assert "OFFSET 7" in executed
    assert any(note.code == "answer.truncated" for note in got.notes) is (limit > 1000)
    assert any(note.code == "answer.selection_uncounted" for note in got.notes) is (limit == 1000)
    assert got._count_rows is None


@pytest.mark.parametrize(
    ("tail", "time_axis", "whole"),
    [
        ("", None, 1100),
        (" ORDER BY day DESC", None, 1100),
        # The rows its writer or the newest-first window chose are the answer: never undone.
        (" ORDER BY day LIMIT 1050", None, None),
        ("", "day", None),
    ],
)
def test_an_evaluation_reads_a_cut_answer_whole_only_when_the_screen_cut_it(
    database, monkeypatch, tail, time_axis, whole
):
    start = date(2020, 1, 1)
    database.executemany(
        "INSERT INTO dw.sales VALUES (?, ?, ?, 'N')",
        [(start + timedelta(days=i), "a", i) for i in range(1100)],
    )
    got, _ = run(
        database,
        monkeypatch,
        f"SELECT day AS day, SUM(amount) AS total FROM dw.sales GROUP BY day{tail}",
        time_axis=time_axis,
        count_queries=whole is not None,
    )
    assert got.status == "answered" and got.engine == "direct" and len(got.rows) == 1000
    assert got.total_rows == whole
    sql = full_sql(got)
    if whole is None:
        assert sql is None
        return
    read = database.execute(sqlglot.transpile(sql, read="trino", write="duckdb")[0]).fetchall()
    shown = [[None if value is None else str(value) for value in row] for row in read]
    assert len(shown) == whole and shown[:1000] == got.rows


def copy_knowledge():
    tables = [
        TABLE.model_copy(
            update={
                "id": f"dw.events_{region}",
                "name": f"events_{region}",
                "columns": [
                    *TABLE.columns,
                    ColumnKnowledge(
                        name="customer_id", type="varchar", role="identifier", label="고객사"
                    ),
                    ColumnKnowledge(name="lookup", type="varchar", role="identifier", label="항목"),
                ],
            }
        )
        for region in ("us", "eu")
    ]
    return KNOWN.model_copy(
        update={
            "tables": tables,
            "terms": [
                TermKnowledge(
                    term="우리 회사",
                    meaning="기본 고객",
                    refers=[
                        TermRef(table=t.id, column="customer_id", values=["customer-a"])
                        for t in tables
                    ],
                    default_filter=True,
                    source="fixture",
                    added_by="fixture",
                    added_at="2026-01-01T00:00:00Z",
                )
            ],
        }
    )


def copy_tables(database):
    for region in ("us", "eu"):
        database.execute(
            f"CREATE TABLE dw.events_{region}(day DATE, category VARCHAR, amount BIGINT, "
            "excluded VARCHAR, customer_id VARCHAR, lookup VARCHAR)"
        )


def test_latest_window_survives_empty_region_lookup_and_copy_reread(database, monkeypatch):
    start = date(2020, 1, 1)
    known = copy_knowledge()
    copy_tables(database)
    database.executemany(
        "INSERT INTO dw.events_eu VALUES (?, 'a', ?, 'N', 'customer-a', 'LOOKUP-0001')",
        [(start + timedelta(days=i), i + 1) for i in range(1100)],
    )
    database.execute(
        "INSERT INTO dw.events_eu VALUES "
        "(DATE '2099-01-01', 'a', 999999, 'Y', 'customer-a', 'LOOKUP-0001')"
    )
    got, _ = run(
        database,
        monkeypatch,
        "SELECT day AS day, SUM(amount) AS total FROM dw.events_us "
        "WHERE customer_id='customer-a' AND lookup='LOOKUP-0001' GROUP BY day",
        snapshot=known,
        question="events_us의 LOOKUP-0001 날짜별 금액",
        copy_queries=True,
        time_axis="day",
    )
    assert got.status == "answered" and "events_eu" in got.sql
    assert got.rows == [
        [(start + timedelta(days=i)).isoformat(), str(i + 1)] for i in range(100, 1100)
    ]
    assert {"scope.lookup_in_copy", "answer.truncated_newest"} <= {n.code for n in got.notes}
    assert got.total_rows is None and got._count_rows is None


@pytest.mark.parametrize("kind", ["first", "latest", "authored"])
def test_outside_default_count_never_reports_a_window_as_the_full_population(database, kind):
    known = copy_knowledge()
    copy_tables(database)
    start = date(2020, 1, 1)
    database.executemany(
        "INSERT INTO dw.events_us VALUES (?, ?, ?, 'N', 'customer-b', 'LOOKUP-0001')",
        [(start + timedelta(days=i), f"C{i:04d}", i + 1) for i in range(1100)],
    )
    key = "day" if kind == "latest" else "category"
    sql = (
        f"SELECT {key} AS grouped, SUM(amount) AS total FROM dw.events_us "
        f"WHERE customer_id='customer-a' AND lookup='LOOKUP-0001' GROUP BY {key}"
    )
    planned = (
        authored_window(sql + " ORDER BY total DESC LIMIT 2000")
        if kind == "authored"
        else direct_window(sql, known, time_axis="grouped" if kind == "latest" else None)
    )
    assert planned is not None and planned.window.kind == kind
    got = PathAnswer(
        status="answered",
        sql=planned.sql,
        result_window=planned.window,
        read=answer_read(known, planned.sql, None, source_id=TABLE.source_id),
    )
    queries = []

    def query(table, statement):
        assert table == "dw.events_us"
        queries.append(statement)
        value = database.execute(
            sqlglot.transpile(statement, read="trino", write="duckdb")[0]
        ).fetchone()[0]
        return QueryResult(["row_count"], [[str(value)]], 0)

    outside = _later_outside(known, "LOOKUP-0001 조회", got, [], query)
    assert outside is not None
    assert outside.count() == (1100 if kind == "first" else None)
    assert len(queries) == (1 if kind == "first" else 0)
    changed = got.model_copy(update={"sql": "SELECT 1"})
    assert _later_outside(known, "LOOKUP-0001 조회", changed, [], query) is None


@pytest.mark.parametrize("changed_date_type", [False, True])
def test_copy_window_rejects_a_changed_used_type_but_allows_an_unused_extra_column(
    changed_date_type,
):
    from core.query.outside_default import copies_of

    known = copy_knowledge()
    # A wide family can meet the existing 95% threshold even with one type difference.
    extras = [ColumnKnowledge(name=f"unused_{i}", type="varchar") for i in range(60)]
    tables = [t.model_copy(update={"columns": [*t.columns, *extras]}) for t in known.tables]
    target = tables[1]
    tables[1] = target.model_copy(
        update={
            "columns": [
                c.model_copy(update={"type": "varchar"})
                if changed_date_type and c.name == "day"
                else c
                for c in target.columns
            ]
            + [ColumnKnowledge(name="extra_unused", type="varchar")],
        }
    )
    known = known.model_copy(update={"tables": tables})
    assert copies_of(known, tables[0].id, known.terms[0]) == [tables[1].id]
    planned = direct_window(
        "SELECT day, SUM(amount) AS total FROM dw.events_us "
        "WHERE customer_id='customer-a' AND lookup='LOOKUP-0001' GROUP BY day",
        known,
        time_axis="day",
    )
    assert planned is not None
    got = PathAnswer(
        status="answered",
        sql=planned.sql,
        result_window=planned.window,
        read=answer_read(known, planned.sql, None, source_id=TABLE.source_id),
    )
    queries = []

    def query(table, sql):
        queries.append((table, sql))
        return QueryResult(["row_count"], [["1100"]], 0)

    outside = _later_outside(known, "LOOKUP-0001 조회", got, [], query)
    assert outside is not None
    found = outside.copies()
    assert len(found) == len(queries) == (0 if changed_date_type else 1)


@pytest.mark.parametrize("axis", [None, "day"])
def test_explicit_axis_matches_queryspec_grain_for_the_same_1100_date_groups(
    database, monkeypatch, axis
):
    start = date(1980, 1, 1)
    database.executemany(
        "INSERT INTO dw.sales VALUES (?, 'a', ?, 'N')",
        [(start + timedelta(days=i), 1100 - i) for i in range(1100)],
    )
    direct, _ = run(
        database,
        monkeypatch,
        "SELECT day AS day, SUM(amount) AS total FROM dw.sales GROUP BY day",
        time_axis=axis,
        count_queries=axis is None,
    )
    spec = QuerySpec(
        answerable=True,
        dimensions=[Dimension(table=TABLE.id, column="day", label="day", time_grain=axis)],
        measures=[Measure(table=TABLE.id, column="amount", aggregation="sum", label="total")],
    )

    def query(_table, sql, *_rest, **_options):
        result = database.execute(sqlglot.transpile(sql, read="trino", write="duckdb")[0])
        return QueryResult(
            [c[0] for c in result.description],
            [[None if v is None else str(v) for v in row] for row in result.fetchall()],
            0,
        )

    compiled = answer(
        "분류별 금액",
        KNOWN,
        engine=ReplayEngine(spec),
        client=None,
        model_id="synthetic",
        run_sql=query,
        today=date(2026, 1, 1),
        check=False,
    )
    assert direct.status == compiled.status == "answered"
    assert direct.rows == compiled.rows
    first = 0 if axis is None else 100
    assert direct.rows == [
        [(start + timedelta(days=i)).isoformat(), str(1100 - i)] for i in range(first, first + 1000)
    ]


def test_sql_written_again_for_a_doubt_is_shown_as_it_ran_too(database, monkeypatch):
    database.executemany(
        "INSERT INTO dw.sales VALUES (?, ?, ?, ?)",
        [(date(2020, 1, 1), "a", amount, "N") for amount in (7, 0)],
    )
    executed = []
    # Rows with no order of their own: the cap is the runner's alone.
    sqls = [f"SELECT amount FROM dw.sales WHERE amount {of} 0" for of in (">=", ">")]

    def write(*_args, **_kwargs):
        return WrittenSql(answerable=True, sql=sqls.pop(0)), {}

    def query_factory(*_args, **_options):
        def execute(text):
            executed.append(text)
            result = database.execute(sqlglot.transpile(text, read="trino", write="duckdb")[0])
            return QueryResult(
                columns=[column[0] for column in result.description],
                rows=[[str(value) for value in row] for row in result.fetchall()],
                scanned_bytes=17,
            )

        return execute

    monkeypatch.setattr("core.query.direct.write_sql", write)
    runner = QuestionRunner(
        questions=None, knowledge=None, artifacts=None,
        sources=SimpleNamespace(get=lambda *_: SimpleNamespace(id=TABLE.source_id)),
        verified=SimpleNamespace(list=lambda *_: []), model_id="synthetic",
        model_client=lambda: None, query_factory=query_factory, direct=True, translate=None,
    )  # fmt: skip
    [path] = runner.later("p", EVERYTHING, today=date(2026, 1, 1))
    first = path.run("The amounts sold", KNOWN, ())
    again = first._again("It lists what sold for nothing.")
    assert [sorted(got.rows) for got in (first, again)] == [[["0"], ["7"]], [["7"]]]
    # Each is shown as it ran, with the cap of one row beyond those an answer shows.
    for got, ran in zip((first, again), executed, strict=True):
        assert "LIMIT 1001" in got.sql
        assert sqlglot.parse_one(got.sql, "trino").sql() == sqlglot.parse_one(ran, "trino").sql()
