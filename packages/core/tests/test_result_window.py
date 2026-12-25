"""Proved SQL windows keep the intended rows and never trust stale private metadata."""

from datetime import UTC, date, datetime, timedelta

import duckdb
import pytest
import sqlglot
from pydantic import ValidationError

from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge, ValueLabel
from core.query.answer import _later_counter, _later_window, _sql_read
from core.query.direct import WrittenSql, answer_directly
from core.query.direct_order import UnprovedOrder, direct_window
from core.query.path import PathAnswer
from core.query.read import answer_read
from core.query.result_types import proven_temporal_output, same_copy_column_types
from core.query.result_window import (
    WINDOW_MISMATCH,
    ResultOrder,
    TimeAxisUnproved,
    WindowMismatch,
    WindowUnsupported,
    apply_window,
    authored_window,
    ordered_window,
    trim_window,
    unproved_cut,
)
from core.query.row_cap import at_most
from core.query.shown_values import NO_VALUE

TABLE = TableKnowledge(
    id="dw.sales",
    source_id="s",
    database="dw",
    name="sales",
    description="",
    columns=[
        ColumnKnowledge(name="day", type="date", description=""),
        ColumnKnowledge(name="other_day", type="timestamp", description=""),
        ColumnKnowledge(name="category", type="varchar", description=""),
        ColumnKnowledge(name="code", type="bigint", description=""),
        ColumnKnowledge(name="amount", type="bigint", description=""),
        ColumnKnowledge(name="text_day", type="varchar", role="time", description=""),
    ],
)
SNAPSHOT = KnowledgeSnapshot(
    project_id="p",
    version=1,
    created_at=datetime(2026, 1, 1, tzinfo=UTC),
    tables=[TABLE],
    joins=[],
    metrics=[],
    concepts=[],
    code_domains=[],
    analysis_runs=[],
)
TIME_SQL = "SELECT day AS day, SUM(amount) AS total FROM dw.sales GROUP BY day"


@pytest.fixture
def database():
    with duckdb.connect() as db:
        db.execute("SET threads = 1")
        db.execute("CREATE SCHEMA dw")
        db.execute("CREATE TABLE dw.sales(day DATE, category VARCHAR, code BIGINT, amount BIGINT)")
        yield db


def rows(db, sql):
    return db.execute(sqlglot.transpile(sql, read="trino", write="duckdb")[0]).fetchall()


@pytest.mark.parametrize("count", [999, 1000, 1001, 1100])
def test_latest_window_keeps_newest_rows_and_reports_only_real_overflow(database, count):
    start = date(2020, 1, 1)
    values = [(start + timedelta(days=i), "a", i, 1) for i in range(count)]
    database.executemany("INSERT INTO dw.sales VALUES (?, ?, ?, ?)", values)
    planned = direct_window(TIME_SQL, SNAPSHOT, time_axis="day")
    assert planned is not None
    raw = rows(database, planned.sql)
    kept, cut = trim_window(planned.sql, raw, planned.window)
    expected = [(start + timedelta(days=i), 1) for i in range(max(0, count - 1000), count)]
    assert kept == expected
    assert cut is (count > 1000)
    assert len(raw) == min(count, 1001)
    if cut:
        assert raw[0][0] == start + timedelta(days=count - 1001)


def test_latest_ties_choose_full_grain_then_show_in_time_order(database):
    start = date(2020, 1, 1)
    values = [(start + timedelta(days=i), c, 0, 1) for i in range(334) for c in ("a", "b", "c")]
    values += [(None, c, 0, 1) for c in ("a", "b", "c")]
    database.executemany("INSERT INTO dw.sales VALUES (?, ?, ?, ?)", values)
    sql = (
        "SELECT day AS day, category AS category, SUM(amount) AS total FROM dw.sales GROUP BY 1, 2"
    )
    planned = direct_window(sql, SNAPSHOT, time_axis="day")
    assert planned is not None
    kept, cut = trim_window(planned.sql, rows(database, planned.sql), planned.window)
    selected = sorted(
        [(d, c, amount) for d, c, _, amount in values],
        key=lambda row: (row[0] is None, -row[0].toordinal() if row[0] else 0, row[1]),
    )[:1000]
    expected = sorted(selected, key=lambda row: (row[0] is None, row[0] or date.max, row[1]))
    assert cut and kept == expected
    assert kept[0] == (start, "a", 1)  # The oldest included day need not be a whole bucket.


def test_null_time_is_last_when_the_result_is_complete(database):
    database.executemany(
        "INSERT INTO dw.sales VALUES (?, ?, ?, ?)",
        [(date(2026, 1, 2), "a", 0, 2), (None, "a", 0, 3), (date(2026, 1, 1), "a", 0, 1)],
    )
    planned = direct_window(TIME_SQL, SNAPSHOT, time_axis="day")
    assert planned is not None
    kept, cut = trim_window(planned.sql, rows(database, planned.sql), planned.window)
    assert not cut
    assert kept == [(date(2026, 1, 1), 1), (date(2026, 1, 2), 2), (None, 3)]


def test_negative_scaled_measure_is_ranked_by_the_projected_value_not_numeric_id(database):
    database.executemany(
        "INSERT INTO dw.sales VALUES (?, ?, ?, ?)",
        [(None, "a", 100, 3), (None, "b", 2, 30), (None, "c", 30, 6)],
    )
    sql = "SELECT code AS id, -SUM(amount) AS amount FROM dw.sales GROUP BY 1"
    planned = direct_window(sql, SNAPSHOT)
    assert planned is not None
    assert rows(database, planned.sql) == [(100, -3), (30, -6), (2, -30)]


@pytest.mark.parametrize(
    "sql",
    [
        TIME_SQL + " ORDER BY day DESC LIMIT 5 OFFSET 2",
        "SELECT category, amount FROM dw.sales ORDER BY amount, category",
        "SELECT category, ROW_NUMBER() OVER (ORDER BY amount) AS n FROM dw.sales ORDER BY n",
    ],
)
def test_authored_order_and_selection_are_not_rewritten(sql):
    assert direct_window(sql, SNAPSHOT) is None


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT category, amount FROM dw.sales",
        TIME_SQL + " LIMIT 5",
        TIME_SQL + " LIMIT ALL",
        "SELECT category AS amount, SUM(amount) AS n FROM dw.sales GROUP BY amount",
        "SELECT CAST(NULL AS DATE) AS d, category, SUM(amount) AS n FROM dw.sales GROUP BY 1, 2",
    ],
)
def test_unproved_default_never_guesses(sql):
    with pytest.raises(UnprovedOrder):
        direct_window(sql, SNAPSHOT)


def test_private_window_is_not_a_stored_or_model_visible_contract():
    planned = direct_window(TIME_SQL, SNAPSHOT, time_axis="day")
    assert planned is not None
    answer = PathAnswer(status="answered", sql=planned.sql, result_window=planned.window)
    assert "result_window" not in answer.model_dump(mode="json")
    assert "result_window" not in PathAnswer.model_json_schema()["properties"]
    with pytest.raises(ValidationError):
        PathAnswer.model_validate(
            {"status": "answered", "result_window": {"sql_sha256": "a" * 64, "kind": "latest"}}
        )


def test_changed_sql_never_falls_back_to_the_default_head_cut():
    planned = direct_window(TIME_SQL, SNAPSHOT, time_axis="day")
    assert planned is not None
    answer = PathAnswer(
        status="answered", sql=planned.sql, result_window=planned.window, rows=[["x"]] * 1001
    )
    changed = answer.model_copy(update={"sql": "SELECT 1"})
    assert changed.result_window is planned.window  # No hidden model_copy invalidation.
    got, notes = _later_window(changed)
    assert got.status == "not_answerable" and got.failure_code == WINDOW_MISMATCH
    assert got.rows == notes == []
    assert (
        _sql_read(
            SNAPSHOT,
            TABLE.id,
            "SELECT 1",
            lambda *_: pytest.fail("Stale copy metadata must be rejected before SQL"),
            planned.window,
        )
        is None
    )
    with pytest.raises(WindowMismatch):
        trim_window(planned.sql, [None] * 1002, planned.window)
    forged = answer.model_copy(update={"result_window": {"kind": "latest"}})
    got, notes = _later_window(forged)
    assert got.status == "not_answerable" and got.failure_code == WINDOW_MISMATCH
    assert got.rows == notes == []


def test_latest_window_is_not_counted_as_the_full_relation():
    planned = direct_window(TIME_SQL, SNAPSHOT, time_axis="day")
    assert planned is not None
    read = answer_read(SNAPSHOT, planned.sql, None, source_id="s")
    assert read is not None and read.tables
    answer = PathAnswer(status="answered", sql=planned.sql, read=read, result_window=planned.window)
    assert _later_counter(lambda *_: pytest.fail("No capped count query"), answer) is None
    without_window = answer.model_copy(update={"result_window": None})
    assert _later_counter(lambda *_: None, without_window) is not None


def test_ordinary_window_count_reads_the_full_grouped_relation(database):
    database.executemany(
        "INSERT INTO dw.sales VALUES (NULL, ?, ?, ?)",
        [(str(i), i, i) for i in range(1100)],
    )
    planned = direct_window(
        "SELECT code AS code, SUM(amount) AS total FROM dw.sales GROUP BY code", SNAPSHOT
    )
    assert planned is not None and planned.window.kind == "first"
    got = PathAnswer(
        status="answered",
        sql=planned.sql,
        result_window=planned.window,
        read=answer_read(SNAPSHOT, planned.sql, None, source_id="s"),
    )
    executed = []

    def query(table, sql):
        assert table == TABLE.id
        executed.append(sql)
        return QueryResult(["row_count"], [[str(rows(database, sql)[0][0])]], 7)

    count = _later_counter(query, got)
    assert count is not None and count() == 1100
    assert len(executed) == 1 and "1001" not in executed[0]


def direct_answer(database, monkeypatch, sqls, snapshot=SNAPSHOT, *, time_axis=None):
    calls, queries = [], []

    def write(*_args, **options):
        calls.append(options.get("failed"))
        return WrittenSql(answerable=True, sql=sqls[len(calls) - 1], time_axis=time_axis), {}

    def query(_table, sql):
        queries.append(sql)
        found = database.execute(
            sqlglot.transpile(at_most(sql, 1001), read="trino", write="duckdb")[0]
        )
        return QueryResult(
            [column[0] for column in found.description],
            [[None if value is None else str(value) for value in row] for row in found.fetchall()],
            0,
        )

    monkeypatch.setattr("core.query.direct.write_sql", write)
    got = answer_directly(
        "그룹별 금액",
        snapshot,
        client=None,
        model_id="synthetic",
        run_sql=query,
        today=date(2026, 1, 1),
    )
    return got, calls, queries


def test_null_only_calendar_at_1100_groups_requires_an_order_instead_of_alphabetic_latest(
    database, monkeypatch
):
    database.executemany(
        "INSERT INTO dw.sales VALUES (NULL, ?, ?, ?)",
        [(f"C{i:04d}", i, i) for i in range(1100)],
    )
    initial = (
        "SELECT CAST(NULL AS DATE) AS day, category AS code, SUM(amount) AS n "
        "FROM dw.sales GROUP BY 1, 2"
    )
    got, calls, queries = direct_answer(
        database, monkeypatch, [initial, initial + " ORDER BY n DESC, code ASC"]
    )
    kept, notes = _later_window(got)
    assert kept.status == "answered" and len(calls) == len(queries) == 2
    assert got.result_window is not None and got.result_window.kind == "first"
    assert "result.order_unproved" in calls[1][1]
    assert not any("ROW_NUMBER" in sql for sql in queries)
    assert kept.rows == [[NO_VALUE, f"C{i:04d}", str(i)] for i in range(1099, 99, -1)]
    assert [n.code for n in notes] == ["answer.truncated"]


def test_latest_wrapper_preserves_group_labels_null_display_and_unknown_roles(
    database, monkeypatch
):
    labelled = TABLE.model_copy(
        update={
            "columns": [
                c.model_copy(update={"value_labels": {"a": ValueLabel(meaning="Alpha")}})
                if c.name == "category"
                else c
                for c in TABLE.columns
            ]
        }
    )
    known = SNAPSHOT.model_copy(update={"tables": [labelled]})
    database.executemany(
        "INSERT INTO dw.sales VALUES (?, ?, 0, ?)",
        [(date(2026, 1, 1), "a", 7), (date(2026, 1, 2), None, 5), (None, "a", 3)],
    )
    got, calls, queries = direct_answer(
        database,
        monkeypatch,
        ["SELECT day, category AS code, SUM(amount) AS n FROM dw.sales GROUP BY 1, 2"],
        known,
        time_axis="day",
    )
    assert len(calls) == len(queries) == 1 and got.result_window is not None
    assert got.result_window.matches(got.sql)
    assert got.columns == ["day", "code", "code 이름", "n"]
    assert got.rows == [
        ["2026-01-01", "a", "Alpha", "7"],
        ["2026-01-02", NO_VALUE, None, "5"],
        [NO_VALUE, "a", "Alpha", "3"],
    ]
    assert got.column_schema is not None
    assert [c.role for c in got.column_schema.columns] == ["unknown"] * 4
    assert sum(NO_VALUE in text for text in got.notes) == 2


def test_canonical_hash_accepts_formatting_but_not_a_changed_calculation():
    planned = direct_window(TIME_SQL, SNAPSHOT, time_axis="day")
    assert planned is not None and planned.window.matches(planned.sql + "\n-- formatting only")
    assert not planned.window.matches(planned.sql.replace("SUM(amount)", "MAX(amount)"))


def test_apply_window_does_not_accept_authored_limit_all():
    with pytest.raises(WindowUnsupported):
        apply_window(TIME_SQL + " LIMIT ALL", ResultOrder(("day",), "total", "day"))


def test_existing_order_gets_a_countable_host_cap_without_reordering():
    sql = "SELECT code FROM dw.sales ORDER BY code DESC"
    planned = ordered_window(sql)
    assert planned.sql == sql + "\nLIMIT 1001"
    assert planned.window.kind == "first" and planned.window.matches(planned.sql)
    with pytest.raises(WindowUnsupported):
        ordered_window("SELECT code FROM dw.sales")


@pytest.mark.parametrize("limit", [3, 1000])
def test_authored_boundary_note_does_not_claim_user_intent_or_additional_rows(limit):
    planned = authored_window(f"SELECT code FROM dw.sales ORDER BY code LIMIT {limit}")
    original = PathAnswer(
        status="answered",
        sql=planned.sql,
        columns=["code"],
        rows=[[str(i)] for i in range(limit)],
        result_window=planned.window,
        read=answer_read(SNAPSHOT, planned.sql, None, source_id="s"),
    )
    got, notes = _later_window(original)
    assert got is original and got.sql == planned.sql
    assert [note.code for note in notes] == (
        ["answer.selection_uncounted"] if limit == 1000 else []
    )
    assert _later_counter(lambda *_: pytest.fail("An authored selection has no total"), got) is None
    assert not any("보다 많" in note.text or "잘렸" in note.text for note in notes)


@pytest.mark.parametrize(
    ("column", "kind", "expected"),
    [("day", "varchar", False), ("amount", "decimal", False), ("category", "bigint", True)],
)
def test_copy_type_proof_uses_the_firewalls_resolved_columns(column, kind, expected):
    copied = TABLE.model_copy(
        update={
            "id": "dw.sales_copy",
            "name": "sales_copy",
            "columns": [
                c.model_copy(update={"type": kind}) if c.name == column else c
                for c in TABLE.columns
            ]
            + [ColumnKnowledge(name="unused_added", type="varchar")],
        }
    )
    known = SNAPSHOT.model_copy(update={"tables": [TABLE, copied]})
    planned = direct_window(TIME_SQL, known, time_axis="day")
    assert planned is not None
    for sql in (TIME_SQL, planned.sql):
        assert same_copy_column_types(sql, known, TABLE.id, copied.id) is expected


@pytest.mark.parametrize("axis", ["missing", "?day", "#day", "DAY", "total", ""])
@pytest.mark.parametrize("tail", ["", " LIMIT 3"])
def test_invalid_axis_is_not_silently_ignored_even_with_authored_selection(axis, tail):
    with pytest.raises(TimeAxisUnproved):
        direct_window(TIME_SQL + tail, SNAPSHOT, time_axis=axis)


@pytest.mark.parametrize("axis", ["missing", "?day", "DAY", "total", "", "day"])
@pytest.mark.parametrize("tail", [" ORDER BY total DESC LIMIT 3", " ORDER BY day"])
def test_no_axis_puts_a_window_over_an_order_the_query_writes(axis, tail):
    assert direct_window(TIME_SQL + tail, SNAPSHOT, time_axis=axis) is None


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT category AS day, SUM(amount) AS total FROM dw.sales GROUP BY category",
        "SELECT day FROM dw.sales",
        "SELECT MAX(day) AS day FROM dw.sales",
        "SELECT CAST(NULL AS DATE) AS day, category, SUM(amount) AS total "
        "FROM dw.sales GROUP BY 1,2",
    ],
)
def test_axis_requires_a_real_native_temporal_group(sql):
    with pytest.raises(TimeAxisUnproved):
        direct_window(sql, SNAPSHOT, time_axis="day")


def test_date_columns_do_not_choose_an_axis_without_explicit_metadata():
    sql = "SELECT day AS d, other_day AS e, SUM(amount) AS n FROM dw.sales GROUP BY 1,2"
    categorical = direct_window(sql, SNAPSHOT)
    selected = direct_window(sql, SNAPSHOT, time_axis="e")
    assert categorical is not None and categorical.window.kind == "first"
    assert selected is not None and selected.window.kind == "latest"
    assert 'ORDER BY "n" DESC, "d" ASC, "e" ASC' in categorical.sql


@pytest.mark.parametrize(
    ("sql", "count", "authored", "expected"),
    [
        ("SELECT x FROM t", 999, None, False),
        ("SELECT x FROM t", 1000, None, False),
        ("SELECT x FROM t", 1001, None, True),
        ("SELECT x FROM t LIMIT 1000", 1000, None, True),
        ("SELECT x FROM (SELECT x FROM t LIMIT 1000)", 1000, "SELECT x FROM t LIMIT 1000", True),
        ("SELECT x FROM t ORDER BY x", 1001, None, False),
    ],
)
def test_unproved_cut_is_shared_across_visible_and_native_sql(sql, count, authored, expected):
    assert unproved_cut(sql, count, authored_sql=authored) is expected


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT day AS k FROM dw.sales", True),
        ("SELECT CAST(day AS TIMESTAMP) AS k FROM dw.sales", True),
        ("SELECT date_trunc('month', day) AS k FROM dw.sales", True),
        ("WITH c(k) AS (SELECT day AS d FROM dw.sales) SELECT c.k FROM c", True),
        (
            "SELECT CASE WHEN q.d IS NOT NULL THEN q.d END AS k "
            "FROM (SELECT day AS d FROM dw.sales) q",
            True,
        ),
        ("SELECT COALESCE(day, CAST(NULL AS DATE)) AS k FROM dw.sales", True),
        ("SELECT CASE WHEN code > 0 THEN day ELSE CAST(NULL AS DATE) END AS k FROM dw.sales", True),
        ("SELECT CAST(NULL AS DATE) AS k FROM dw.sales", False),
        ("SELECT CASE WHEN code > 0 THEN CAST(NULL AS DATE) END AS k FROM dw.sales", False),
        ("SELECT COALESCE(CAST(NULL AS DATE), CAST(NULL AS DATE)) AS k FROM dw.sales", False),
        ("SELECT CAST(text_day AS DATE) AS k FROM dw.sales", True),
        ("SELECT CAST(SUBSTR(text_day,1,10) AS DATE) AS k FROM dw.sales", True),
        ("SELECT date_parse(text_day, '%Y%m%d') AS k FROM dw.sales", True),
        ("SELECT CAST(date_parse(text_day, '%Y%m%d') AS DATE) AS k FROM dw.sales", True),
        ("SELECT CAST('2026-01-01' AS DATE) AS k FROM dw.sales", False),
        ("SELECT date_parse('20260101', '%Y%m%d') AS k FROM dw.sales", False),
        ("SELECT date_parse(text_day, category) AS k FROM dw.sales", False),
        ("SELECT CAST(missing AS DATE) AS k FROM dw.sales", False),
        ("SELECT date_format(day, '%Y-%m') AS k FROM dw.sales", False),
        ("SELECT CAST(day AS VARCHAR) AS k FROM dw.sales", False),
        ("SELECT day AS k, amount AS k FROM dw.sales", False),
        ("SELECT day AS k FROM dw.sales a JOIN dw.sales b ON a.code=b.code", False),
        ("SELECT * FROM dw.sales", False),
        (
            "WITH c AS (SELECT day AS k FROM dw.sales "
            "UNION ALL SELECT day AS k FROM dw.sales) SELECT k FROM c",
            False,
        ),
    ],
)
def test_temporal_output_follows_exact_scope_lineage_only(sql, expected):
    query = sqlglot.parse_one(sql, read="trino")
    before = query.sql("trino")
    assert proven_temporal_output(query, "k", SNAPSHOT) is expected
    assert query.sql("trino") == before


@pytest.mark.parametrize(
    "expression",
    [
        "CAST(text_day AS DATE)",
        "CAST(SUBSTR(text_day,1,10) AS DATE)",
        "date_parse(text_day, '%Y-%m-%d')",
        "date_trunc('day', CAST(date_parse(text_day, '%Y-%m-%d') AS TIMESTAMP))",
    ],
)
def test_explicit_axis_over_typed_text_conversion_keeps_latest_real_dates(database, expression):
    database.execute("ALTER TABLE dw.sales ADD COLUMN text_day VARCHAR")
    start = date(2020, 1, 1)
    database.executemany(
        "INSERT INTO dw.sales VALUES (NULL, 'a', 0, ?, ?)",
        [(i + 1, str(start + timedelta(days=i))) for i in range(1100)],
    )
    sql = f"SELECT {expression} AS day, SUM(amount) AS total FROM dw.sales GROUP BY 1"
    planned = direct_window(sql, SNAPSHOT, time_axis="day")
    assert planned is not None and planned.window.newest_kept
    kept, truncated = trim_window(planned.sql, rows(database, planned.sql), planned.window)
    actual = [(value.date() if isinstance(value, datetime) else value, n) for value, n in kept]
    assert truncated
    assert actual == [(start + timedelta(days=i), i + 1) for i in range(100, 1100)]
    categorical = direct_window(sql, SNAPSHOT)
    assert categorical is not None and categorical.window.kind == "first"
