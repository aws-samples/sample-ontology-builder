"""A clipped unproved result gets one order-only repair, with its population fixed."""

from datetime import date

import pytest

from core.analysis.athena import QueryFailed, QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.direct import DirectError, WrittenSql, answer_directly
from core.query.result_window import ORDER_UNPROVED, ORDER_UNPROVED_MESSAGE, TIME_AXIS_UNPROVED

RAW = "SELECT category, amount FROM dw.sales"
TIME_SQL = "SELECT day AS day, SUM(amount) AS total FROM dw.sales GROUP BY day"
TABLE = TableKnowledge(
    id="dw.sales",
    source_id="source",
    database="dw",
    name="sales",
    columns=[
        ColumnKnowledge(name="day", type="date"),
        ColumnKnowledge(name="category", type="varchar"),
        ColumnKnowledge(name="amount", type="bigint"),
    ],
)
SNAPSHOT = KnowledgeSnapshot(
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


def ask(monkeypatch, sqls, sizes, *, snapshot=SNAPSHOT, axes=None):
    written, executed = [], []

    def write(*_args, **options):
        written.append(options.get("failed"))
        sql = sqls[len(written) - 1]
        if isinstance(sql, Exception):
            raise sql
        axis = axes[len(written) - 1] if axes is not None else None
        return WrittenSql(answerable=True, sql=sql, time_axis=axis), {"input": 11, "output": 3}

    def query(base, sql):
        assert base == TABLE.id
        executed.append(sql)
        count = sizes[len(executed) - 1]
        if isinstance(count, Exception):
            raise count
        return QueryResult(
            ["category", "amount"], [["a", "7"]] * count, 13, types=("varchar", "bigint")
        )

    monkeypatch.setattr("core.query.direct.write_sql", write)
    got = answer_directly(
        "집계 결과",
        snapshot,
        client=None,
        model_id="synthetic",
        run_sql=query,
        today=date(2026, 1, 1),
    )
    return got, written, executed


@pytest.mark.parametrize("count", [0, 1, 999, 1000])
def test_complete_unordered_list_adds_no_model_or_query_call(monkeypatch, count):
    got, written, executed = ask(monkeypatch, [RAW], [count])
    assert got.status == "answered" and len(got.rows) == count
    assert len(written) == len(executed) == 1 and got.result_window is None
    assert got.column_schema is not None
    assert all(column.role == "unknown" for column in got.column_schema.columns)


def test_unordered_overflow_retries_only_order_and_accounts_for_both_queries(monkeypatch):
    ordered = RAW + " ORDER BY amount DESC, category ASC"
    got, written, executed = ask(monkeypatch, [RAW, ordered], [1001, 1001])
    assert got.status == "answered" and len(written) == len(executed) == 2
    assert got.scanned_bytes == 26 and got.tokens == {"input": 22, "output": 6}
    assert written[1][0] == RAW and ORDER_UNPROVED in written[1][1]
    assert "ORDER BY amount DESC, category ASC" in " ".join(got.sql.split())


@pytest.mark.parametrize(
    "replacement",
    [
        RAW + " WHERE amount > 0 ORDER BY amount",
        RAW + " ORDER BY amount LIMIT 10",
        "SELECT category, -amount AS amount FROM dw.sales ORDER BY amount",
        "SELECT category, SUM(amount) AS amount FROM dw.sales GROUP BY category ORDER BY amount",
    ],
)
def test_order_repair_cannot_change_the_original_calculation(monkeypatch, replacement):
    got, written, executed = ask(monkeypatch, [RAW, replacement], [1001])
    assert got.status == "not_answerable" and got.failure_code == ORDER_UNPROVED
    assert got.message == ORDER_UNPROVED_MESSAGE and got.rows == []
    assert len(written) == 2 and len(executed) == 1 and got.scanned_bytes == 13
    assert written[1][0] == RAW  # The only retry is always against the original body.


def test_second_unordered_result_is_never_returned_as_an_arbitrary_answer(monkeypatch):
    got, written, executed = ask(monkeypatch, [RAW, RAW], [1001, 1001])
    assert got.status == "not_answerable" and got.failure_code == ORDER_UNPROVED
    assert got.rows == [] and len(written) == 2 and len(executed) == 1


def test_exact_1000_authored_unordered_rows_also_need_a_proved_order(monkeypatch):
    first = RAW + " LIMIT 1000"
    got, written, executed = ask(
        monkeypatch, [first, RAW + " ORDER BY amount, category LIMIT 1000"], [1000, 1000]
    )
    assert got.status == "answered" and len(written) == len(executed) == 2
    assert written[1][0] == first


def test_small_authored_selection_is_preserved(monkeypatch):
    original = RAW + " LIMIT 5 OFFSET 2"
    got, written, executed = ask(monkeypatch, [original], [5])
    assert got.status == "answered" and len(written) == len(executed) == 1
    assert got.result_window is not None and got.result_window.kind == "authored"
    assert "LIMIT 5" in got.sql and "OFFSET 2" in got.sql


def test_general_sql_failure_does_not_freeze_an_ordering_repair_body(monkeypatch):
    got, written, executed = ask(
        monkeypatch, [RAW, RAW + " WHERE amount > 0"], [QueryFailed("synthetic"), 1]
    )
    assert got.status == "answered" and len(written) == len(executed) == 2
    assert ORDER_UNPROVED not in written[1][1]


def test_unknown_column_uses_general_retry_without_running_the_invalid_sql(monkeypatch):
    got, written, executed = ask(monkeypatch, ["SELECT missing FROM dw.sales", RAW], [1])
    assert got.status == "answered" and len(written) == 2 and len(executed) == 1
    assert ORDER_UNPROVED not in written[1][1]


def test_failed_second_author_retains_the_first_queries_scan_cost(monkeypatch):
    got, written, executed = ask(monkeypatch, [RAW, DirectError("synthetic failure")], [1001])
    assert got.status == "failed" and got.scanned_bytes == 13 and got.rows == []
    assert len(written) == 2 and len(executed) == 1


def with_rule():
    table = TABLE.model_copy(
        update={
            "columns": [
                *TABLE.columns,
                ColumnKnowledge(
                    name="excluded", type="varchar", description="", excludes_rows_when="Y"
                ),
            ]
        }
    )
    return SNAPSHOT.model_copy(update={"tables": [table]})


def test_rule_injection_does_not_change_order_repair_identity_or_reach_retry_payload(monkeypatch):
    got, written, executed = ask(
        monkeypatch,
        [RAW, RAW + " ORDER BY amount, category"],
        [1001, 1001],
        snapshot=with_rule(),
    )
    assert got.status == "answered" and len(written) == len(executed) == 2
    assert all("__policy_row" in sql and "excluded" in sql for sql in executed)
    assert written[1][0] == RAW
    assert "__policy_row" not in str(written[1]) and "excluded" not in str(written[1])


def test_group_order_is_proved_before_rule_injection_and_hashes_the_protected_sql(monkeypatch):
    got, written, executed = ask(monkeypatch, [TIME_SQL], [1], snapshot=with_rule(), axes=["day"])
    assert got.status == "answered" and len(written) == len(executed) == 1
    assert got.result_window is not None and got.result_window.newest_kept
    assert "__policy_row" in got.sql and got.result_window.matches(got.sql)


def test_axis_only_repair_is_progress_even_when_sql_is_unchanged(monkeypatch):
    got, written, executed = ask(monkeypatch, [TIME_SQL, TIME_SQL], [1], axes=["missing", "day"])
    assert got.status == "answered" and len(written) == 2 and len(executed) == 1
    assert TIME_AXIS_UNPROVED in written[1][1]
    assert got.result_window is not None and got.result_window.newest_kept


def test_repeated_invalid_axis_never_runs_even_a_small_result(monkeypatch):
    got, written, executed = ask(monkeypatch, [TIME_SQL, TIME_SQL], [], axes=["missing", "missing"])
    assert got.status == "not_answerable" and got.failure_code == TIME_AXIS_UNPROVED
    assert got.rows == [] and len(written) == 2 and executed == []


BY_DAY_OF_STEPS = (
    "WITH each_row AS (SELECT day AS d, amount, AVG(amount) OVER () AS usual FROM dw.sales) "
    'SELECT d AS "Day", COUNT_IF(amount > usual) AS above, COUNT(*) AS n '
    "FROM each_row GROUP BY d ORDER BY d"
)


@pytest.mark.parametrize(
    ("sql", "kind"),
    [
        (BY_DAY_OF_STEPS, "first"),
        (TIME_SQL + " ORDER BY day", "first"),
        (TIME_SQL + " ORDER BY total DESC LIMIT 3", "authored"),
    ],
)
@pytest.mark.parametrize("axis", ["Day", "missing", "day"])
def test_a_query_that_orders_itself_runs_whatever_axis_it_names(monkeypatch, sql, kind, axis):
    """No window of the host's is put over it, so an axis no one can prove refuses nothing."""
    got, written, executed = ask(monkeypatch, [sql], [3], axes=[axis])
    unclaimed, _, plain = ask(monkeypatch, [sql], [3])
    assert got.status == "answered" and len(got.rows) == 3
    assert len(written) == 1 and executed == plain and got.sql == unclaimed.sql
    assert got.result_window is not None and got.result_window.kind == kind


def test_axis_can_be_corrected_to_categorical_without_changing_sql(monkeypatch):
    got, written, executed = ask(monkeypatch, [TIME_SQL, TIME_SQL], [1], axes=["missing", None])
    assert got.status == "answered" and len(written) == 2 and len(executed) == 1
    assert got.result_window is not None and got.result_window.kind == "first"


@pytest.mark.parametrize("axis", [None, "day", "missing"])
def test_sql_sent_back_for_its_axis_may_order_its_own_rows(monkeypatch, axis):
    """The order is no part of the calculation: what the first SQL counted is what runs."""
    ordered = TIME_SQL + " ORDER BY day"
    got, written, executed = ask(monkeypatch, [TIME_SQL, ordered], [3], axes=["missing", axis])
    plain, _, once = ask(monkeypatch, [ordered], [3])
    assert got.status == "answered" and len(got.rows) == 3 and len(written) == 2
    assert executed == once and got.sql == plain.sql
    assert got.result_window is not None and got.result_window.kind == "first"
    assert "top-level ORDER BY" in written[1][1]


@pytest.mark.parametrize(
    "changed",
    [
        TIME_SQL.replace("SUM(", "AVG(") + " ORDER BY day",
        TIME_SQL.replace("GROUP BY", "WHERE amount > 0 GROUP BY") + " ORDER BY day",
        TIME_SQL + " ORDER BY day LIMIT 3",
        "SELECT * FROM (" + TIME_SQL + ") AS t ORDER BY day",
    ],
)
def test_sql_sent_back_for_its_axis_may_change_nothing_but_the_order(monkeypatch, changed):
    got, written, executed = ask(monkeypatch, [TIME_SQL, changed], [], axes=["missing", None])
    assert got.status == "not_answerable" and got.failure_code == TIME_AXIS_UNPROVED
    assert len(written) == 2 and executed == []


def test_axis_metadata_repair_cannot_change_the_sql_calculation_or_selection(monkeypatch):
    changed = TIME_SQL + " ORDER BY total DESC LIMIT 3"
    got, written, executed = ask(monkeypatch, [TIME_SQL, changed], [], axes=["missing", "day"])
    assert got.status == "not_answerable" and got.failure_code == TIME_AXIS_UNPROVED
    assert len(written) == 2 and executed == []


def test_unavailable_axis_window_does_not_fall_back_to_an_unordered_small_result(monkeypatch):
    sql = TIME_SQL.replace("day AS day", "day AS kept_at")
    got, written, executed = ask(monkeypatch, [sql, sql], [], axes=["kept_at", "kept_at"])
    assert got.status == "not_answerable" and got.failure_code == TIME_AXIS_UNPROVED
    assert len(written) == 2 and executed == []
