import sys
from datetime import date
from pathlib import Path

import pytest

from application.questions.scoped_sql import ScopedSql
from core.query import direct
from core.query.firewall import Refused
from core.query.row_policy import protect_row_policies, require_row_policies
from packages.application.tests.test_query_policy_boundaries import policy_knowledge
from packages.application.tests.test_review_execution_boundaries import runner_for, sales_knowledge

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_query_semantics import loaded


@pytest.mark.parametrize("count", ["COUNT(*)", "COUNT(1)", "COUNT(DISTINCT 1)"])
@pytest.mark.parametrize("wrapped", [False, True])
def test_a_row_count_is_not_erased_by_a_column_aggregate(count, wrapped, monkeypatch):
    known = policy_knowledge()
    known.table("d.users").columns[1].exclusion_scope = "row"
    sql = (
        f"SELECT {count} AS users, SUM(s.amount) AS sales "
        "FROM d.users u LEFT JOIN d.sales s ON s.uid=u.uid"
    )
    if wrapped:
        sql = (
            "WITH inputs AS (SELECT u.uid, s.amount FROM d.users u "
            "LEFT JOIN d.sales s ON s.uid=u.uid) "
            f"SELECT {count} AS users, SUM(amount) AS sales FROM inputs"
        )
    with loaded(
        known,
        {
            "d.users": [("normal", "N"), ("test", "Y")],
            "d.sales": [("a", "normal", 10), ("b", "test", 1000)],
        },
    ) as db:
        db.execute(sql).fetchall()  # valid SQL, but its aggregates need different row policies
        calls = []
        run = ScopedSql.sql_runner(runner_for({"s": db}, calls), "p", known)
        with pytest.raises(Refused):
            run("d.users", sql)
        monkeypatch.setattr(
            direct,
            "write_sql",
            lambda *a, **k: (
                direct.WrittenSql(answerable=True, sql=sql),
                {},
            ),
        )
        result = direct.answer_directly(
            "사용자 수와 매출",
            known,
            client=None,
            model_id="fake",
            run_sql=run,
            today=date(2026, 9, 1),
        )
        assert result.status != "answered" and not calls


@pytest.mark.parametrize("reverse", [False, True])
def test_every_use_of_a_reused_cte_keeps_its_row_role(reverse):
    known = sales_knowledge()
    uses = [
        "SELECT amount AS value FROM pooled",
        "SELECT COUNT(u.uid) AS value FROM d.users u LEFT JOIN pooled s ON s.uid=u.uid",
    ]
    if reverse:
        uses.reverse()
    sql = "WITH pooled AS (SELECT uid, amount FROM d.sales) " + " UNION ALL ".join(uses)
    with loaded(
        known,
        {
            "d.users": [("a",), ("b",)],
            "d.sales": [("a", 10, "N"), ("b", 1000, "Y")],
        },
    ) as db:
        assert any(row[0] == 1000 for row in db.execute(sql).fetchall())
        with pytest.raises(Refused):
            require_row_policies(known, sql)
        with pytest.raises(Refused):
            protect_row_policies(known, sql)


@pytest.mark.parametrize(
    "window", ["MAX(u.uid) OVER()", "COUNT(*) OVER()", "ROW_NUMBER() OVER(ORDER BY u.uid)"]
)
def test_a_window_does_not_hide_the_lineage_of_an_unaggregated_projection(window, monkeypatch):
    known = sales_knowledge()
    sql = (
        f"WITH inputs AS (SELECT s.amount, {window} AS window_value "
        "FROM d.users u LEFT JOIN d.sales s ON s.uid=u.uid) "
        "SELECT SUM(amount) AS total FROM inputs"
    )
    with loaded(
        known,
        {
            "d.users": [("a",), ("b",)],
            "d.sales": [("a", 10, "N"), ("b", 1000, "Y")],
        },
    ) as db:
        assert db.execute(sql).fetchone()[0] == 1010
        calls = []
        run = ScopedSql.sql_runner(runner_for({"s": db}, calls), "p", known)
        with pytest.raises(Refused):
            run("d.sales", sql)
        monkeypatch.setattr(
            direct,
            "write_sql",
            lambda *a, **k: (
                direct.WrittenSql(answerable=True, sql=sql),
                {},
            ),
        )
        result = direct.answer_directly(
            "매출",
            known,
            client=None,
            model_id="fake",
            run_sql=run,
            today=date(2026, 9, 1),
        )
        assert result.status == "answered" and float(result.rows[0][0]) == 10
        assert len(calls) == 1


def test_a_reducing_aggregate_inside_a_window_keeps_its_own_population():
    known = sales_knowledge()
    sql = (
        "WITH grouped AS (SELECT uid, SUM(amount) AS subtotal, "
        "SUM(SUM(amount)) OVER() AS total FROM d.sales GROUP BY uid) "
        "SELECT SUM(subtotal) FROM grouped"
    )
    protected = protect_row_policies(known, sql)
    with loaded(
        known,
        {
            "d.users": [("a",), ("b",)],
            "d.sales": [("a", 10, "N"), ("b", 1000, "Y")],
        },
    ) as db:
        assert db.execute(protected).fetchone()[0] == 10


@pytest.mark.parametrize("wrapped", [False, True])
def test_final_window_sum_applies_the_measured_tables_exclusions(wrapped, monkeypatch):
    known = sales_knowledge()
    sql = "SELECT SUM(s.amount) OVER() AS total FROM d.users u LEFT JOIN d.sales s ON s.uid=u.uid"
    if wrapped:
        sql = f"WITH totals AS ({sql}) SELECT total FROM totals"
    with loaded(
        known,
        {"d.users": [("a",), ("b",)], "d.sales": [("a", 10, "N"), ("b", 1000, "Y")]},
    ) as db:
        assert {r[0] for r in db.execute(sql).fetchall()} == {1010}
        calls = []
        run = ScopedSql.sql_runner(runner_for({"s": db}, calls), "p", known)
        with pytest.raises(Refused):
            run("d.sales", sql)
        monkeypatch.setattr(
            direct,
            "write_sql",
            lambda *a, **k: (direct.WrittenSql(answerable=True, sql=sql), {}),
        )
        result = direct.answer_directly(
            "매출 합계",
            known,
            client=None,
            model_id="fake",
            run_sql=run,
            today=date(2026, 9, 1),
        )
        assert result.status == "answered"
        assert {float(r[0]) for r in result.rows} == {10}


@pytest.mark.parametrize("count", ["COUNT(*)", "COUNT(1)"])
def test_a_single_count_with_proved_exclusions_passes_direct_and_sparql(count, monkeypatch):
    from application.questions.paths import sparql_path

    known = sales_knowledge()
    sql = (
        f"SELECT {count} AS total FROM d.users u JOIN d.sales s ON s.uid=u.uid "
        "WHERE s.cancel <> 'Y' OR s.cancel IS NULL"
    )

    class Model:
        def converse(self, **kwargs):
            return {
                "output": {
                    "message": {
                        "content": [
                            {
                                "toolUse": {
                                    "input": {
                                        "answerable": True,
                                        "sparql": "SELECT (COUNT(*) AS ?total) WHERE { ?s ?p ?o }",
                                    }
                                }
                            }
                        ]
                    }
                },
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }

    with loaded(
        known,
        {"d.users": [("a",), ("b",)], "d.sales": [("a", 10, "N"), ("b", 1000, "Y")]},
    ) as db:
        calls = []
        run = ScopedSql.sql_runner(runner_for({"s": db}, calls), "p", known)
        assert protect_row_policies(known, sql) == sql
        require_row_policies(known, sql)
        monkeypatch.setattr(
            direct,
            "write_sql",
            lambda *a, **k: (direct.WrittenSql(answerable=True, sql=sql), {}),
        )
        result = direct.answer_directly(
            "매출 건수",
            known,
            client=None,
            model_id="fake",
            run_sql=run,
            today=date(2026, 9, 1),
        )
        assert result.status == "answered" and float(result.rows[0][0]) == 1
        path = sparql_path(
            project_id="p",
            client=Model(),
            model_id="fake",
            today=date(2026, 9, 1),
            translate=lambda *a: {"sql": sql},
            run_sql=lambda _: run,
        )
        result = path("매출 건수", known)
        assert result.status == "answered" and float(result.rows[0][0]) == 1


def test_window_and_reducing_aggregates_cannot_hide_conflicting_populations():
    known = sales_knowledge()
    sql = (
        "SELECT s.amount, SUM(s.amount) OVER() AS total, COUNT(u.uid) AS users "
        "FROM d.users u LEFT JOIN d.sales s ON s.uid=u.uid GROUP BY s.amount"
    )
    with pytest.raises(Refused, match=r"rows\.policy_context"):
        protect_row_policies(known, sql)


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("position", [0, 1])
def test_union_window_outputs_are_consumed_by_position(nested, position, monkeypatch):
    def branch(name):
        columns = [f"SUM(s.amount) OVER() AS {name}", "'unused' AS label"]
        if position:
            columns.reverse()
        return f"SELECT {', '.join(columns)} FROM d.users u JOIN d.sales s ON s.uid=u.uid"

    branches = [branch("total"), branch("other")]
    if nested:
        branches[1] = f"({branches[1]} UNION ALL {branch('third')})"
    sql = f"WITH totals AS ({' UNION ALL '.join(branches)}) SELECT total FROM totals"
    _assert_window_answer(sql, [["10.0"]] * (3 if nested else 2), monkeypatch)


@pytest.mark.parametrize("ordering", ["total DESC", "2 DESC", "total + 1 DESC"])
@pytest.mark.parametrize("projection", ["uid", "MAX(uid) AS uid"])
def test_window_sort_definition_is_used_when_only_the_identifier_is_projected(
    ordering, projection, monkeypatch
):
    sql = (
        "WITH totals AS (SELECT u.uid, SUM(s.amount) OVER(PARTITION BY u.uid) AS total "
        "FROM d.users u JOIN d.sales s ON s.uid=u.uid "
        f"ORDER BY {ordering} LIMIT 1) SELECT {projection} FROM totals"
    )
    # Until stage-specific predicates can be proved, an outer aggregate whose
    # population differs from the window must fail closed in either direction.
    _assert_window_answer(sql, None if projection.startswith("MAX") else [["a"]], monkeypatch)


@pytest.mark.parametrize("ordering", ["total DESC", "2 DESC"])
@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("sorted_level", ["outer", "inner"])
@pytest.mark.parametrize("projection", ["uid", "MAX(uid) AS uid"])
def test_union_sort_consumes_window_outputs_before_mapping_branch_names(
    ordering, nested, sorted_level, projection, monkeypatch
):
    def branch(name):
        return (
            f"SELECT u.uid, SUM(s.amount) OVER(PARTITION BY u.uid) AS {name} "
            "FROM d.users u JOIN d.sales s ON s.uid=u.uid"
        )

    branches = [branch("total"), branch("other")]
    if nested:
        branches[1] = f"SELECT * FROM ({branches[1]} UNION ALL {branch('third')}) AS more"
    union = " UNION ALL ".join(branches) + f" ORDER BY {ordering} LIMIT 1"
    if sorted_level == "inner":
        # The enclosing UNION passes only uid to this independently sorted set.
        # Its sort still consumes total, under different branch aliases.
        union = f"({union}) UNION ALL SELECT 'z' AS id, 0 AS unused"
    sql = f"WITH totals AS ({union}) SELECT {projection} FROM totals"
    expected = [["a"]]
    if sorted_level == "inner":
        expected = [["z"]] if projection.startswith("MAX") else [["a"], ["z"]]
    _assert_window_answer(sql, None if projection.startswith("MAX") else expected, monkeypatch)


@pytest.mark.parametrize("threshold", [0, 500])
@pytest.mark.parametrize("aggregate", ["MAX(uid)", "COUNT(uid)"])
@pytest.mark.parametrize("prefiltered", ["none", "where", "derived"])
def test_outer_row_exclusions_cannot_be_pushed_before_the_inner_window(
    threshold, aggregate, prefiltered, monkeypatch
):
    from test_query_semantics import column

    known = sales_knowledge()
    known.table("d.users").columns.append(
        column("test", "string", "code", excludes_rows_when="Y", exclusion_scope="row")
    )
    users, sales = "d.users", "d.sales"
    if prefiltered == "derived":
        # Also reject previously rewritten SQL containing protected scan views.
        users = "(SELECT * FROM d.users WHERE test IS NULL OR test <> 'Y')"
        sales = "(SELECT * FROM d.sales WHERE cancel IS NULL OR cancel <> 'Y')"
    inputs = (
        "WITH totals AS (SELECT u.uid, SUM(s.amount) OVER() AS total "
        f"FROM {users} u JOIN {sales} s ON s.uid=u.uid"
    )
    if prefiltered == "where":
        # Finding both predicates in the scan does not prove correct staging.
        inputs += (
            " WHERE (u.test IS NULL OR u.test <> 'Y') AND (s.cancel IS NULL OR s.cancel <> 'Y')"
        )
    sql = f"{inputs}) SELECT {aggregate} FROM totals WHERE total > {threshold}"
    staged = (
        "WITH totals AS (SELECT u.uid, u.test, SUM(s.amount) OVER() AS total "
        "FROM d.users u JOIN (SELECT * FROM d.sales "
        "WHERE cancel IS NULL OR cancel <> 'Y') s ON s.uid=u.uid) "
        f"SELECT {aggregate}, MAX(total) FROM totals WHERE total > {threshold} "
        "AND (test IS NULL OR test <> 'Y')"
    )
    with loaded(
        known,
        {
            "d.users": [("a", "N"), ("b", "Y"), ("c", "N")],
            "d.sales": [("a", 10, "N"), ("b", 1000, "N"), ("c", 1000, "Y")],
        },
    ) as db:
        assert db.execute(staged).fetchall() == [("a" if aggregate.startswith("MAX") else 1, 1010)]
        calls = []
        run = ScopedSql.sql_runner(runner_for({"s": db}, calls), "p", known)
        with pytest.raises(Refused, match=r"rows\.policy_context"):
            run("d.sales", sql)
        with pytest.raises(Refused, match=r"rows\.policy_context"):
            protect_row_policies(known, sql)
        monkeypatch.setattr(
            direct,
            "write_sql",
            lambda *a, **k: (direct.WrittenSql(answerable=True, sql=sql), {}),
        )
        result = direct.answer_directly(
            "매출 합계 조건을 충족하는 사용자",
            known,
            client=None,
            model_id="fake",
            run_sql=run,
            today=date(2026, 9, 1),
        )
        assert result.status != "answered" and not calls


@pytest.mark.parametrize("prefiltered", ["none", "where", "derived"])
@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("aggregate", ["SUM", "AVG"])
def test_window_user_exclusions_cannot_reduce_outer_sales_population(
    prefiltered, wrapped, aggregate, monkeypatch
):
    known = policy_knowledge()
    known.table("d.users").columns[1].exclusion_scope = "row"
    users = "d.users"
    if prefiltered == "derived":
        users = "(SELECT * FROM d.users WHERE test IS NULL OR test <> 'Y')"
    body = (
        "SELECT s.amount, COUNT(u.uid) OVER() AS people "
        f"FROM {users} u JOIN d.sales s ON s.uid=u.uid"
    )
    if prefiltered == "where":
        body += " WHERE u.test IS NULL OR u.test <> 'Y'"
    ctes = f"totals AS ({body})"
    source = "totals"
    if wrapped:
        ctes += ", renamed AS (SELECT amount, people FROM totals)"
        source = "renamed"
    sql = f"WITH {ctes} SELECT {aggregate}(amount) AS revenue FROM {source} WHERE people > 0"
    reference = (
        "WITH totals AS (SELECT s.amount, COUNT(u.uid) "
        "FILTER(WHERE u.test IS NULL OR u.test <> 'Y') OVER() AS people "
        "FROM d.users u JOIN d.sales s ON s.uid=u.uid) "
        f"SELECT {aggregate}(amount) FROM totals WHERE people > 0"
    )
    with loaded(
        known,
        {
            "d.users": [("a", "N"), ("b", "Y")],
            "d.sales": [("s1", "a", 10), ("s2", "b", 1000)],
        },
    ) as db:
        assert db.execute(reference).fetchall() == [(1010 if aggregate == "SUM" else 505,)]
        calls = []
        run = ScopedSql.sql_runner(runner_for({"s": db}, calls), "p", known)
        _assert_stage_refused(known, sql, run, calls, monkeypatch)


def _assert_stage_refused(known, sql, run, calls, monkeypatch):
    with pytest.raises(Refused, match=r"rows\.policy_context"):
        require_row_policies(known, sql)
    with pytest.raises(Refused, match=r"rows\.policy_context"):
        protect_row_policies(known, sql)
    with pytest.raises(Refused, match=r"rows\.policy_context"):
        run("d.sales", sql)
    monkeypatch.setattr(
        direct,
        "write_sql",
        lambda *a, **k: (direct.WrittenSql(answerable=True, sql=sql), {}),
    )
    result = direct.answer_directly(
        "매출",
        known,
        client=None,
        model_id="fake",
        run_sql=run,
        today=date(2026, 9, 1),
    )
    assert result.status != "answered" and not calls


def _assert_window_answer(sql, expected, monkeypatch):
    known = sales_knowledge()
    with loaded(
        known,
        {"d.users": [("a",), ("b",)], "d.sales": [("a", 10, "N"), ("b", 1000, "Y")]},
    ) as db:
        calls = []
        run = ScopedSql.sql_runner(runner_for({"s": db}, calls), "p", known)
        if expected is None:
            _assert_stage_refused(known, sql, run, calls, monkeypatch)
            return
        with pytest.raises(Refused):
            run("d.sales", sql)
        assert not calls
        protected = protect_row_policies(known, sql)
        assert run("d.sales", protected).rows == expected
        monkeypatch.setattr(
            direct,
            "write_sql",
            lambda *a, **k: (direct.WrittenSql(answerable=True, sql=sql), {}),
        )
        result = direct.answer_directly(
            "매출",
            known,
            client=None,
            model_id="fake",
            run_sql=run,
            today=date(2026, 9, 1),
        )
        assert result.status == "answered" and result.rows == expected
