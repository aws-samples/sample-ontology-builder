import duckdb
import pytest

from core.query.filtered_ranking import rerank_filtered_report
from core.query.previous_answer import PreviousAnswer

BEFORE = PreviousAnswer(
    question="Show the two largest balances.",
    engine="direct",
    sql="SELECT id, balance FROM accounts WHERE balance > 0 ORDER BY balance DESC, id LIMIT 2",
)
FILTERED = (
    "WITH ranked AS (SELECT id, balance, active FROM accounts WHERE balance > 0 "
    "ORDER BY balance DESC, id LIMIT 2) SELECT id, balance FROM ranked WHERE active "
    "ORDER BY balance DESC, id"
)
QUESTION = "Restrict the list to active accounts, keeping the same output and sorting."


def test_filter_qualifies_rows_before_the_report_limit():
    sql = rerank_filtered_report(FILTERED, BEFORE, QUESTION)
    with duckdb.connect() as db:
        db.execute("CREATE TABLE accounts(id INTEGER, balance INTEGER, active BOOLEAN)")
        db.execute("INSERT INTO accounts VALUES (1, 90, false), (2, 80, true), (3, 70, true)")
        assert db.execute(FILTERED).fetchall() == [(2, 80)]
        assert db.execute(sql).fetchall() == [(2, 80), (3, 70)]


@pytest.mark.parametrize(
    ("sql", "question"),
    [
        (FILTERED, QUESTION.replace("active accounts", "those previously shown accounts")),
        (FILTERED, "Which of those two accounts is active?"),
        (
            FILTERED,
            QUESTION.replace("active accounts", "active accounts in the current result set"),
        ),
        (FILTERED, QUESTION.replace("active accounts", "active accounts on this page")),
        (FILTERED, QUESTION.replace("active accounts", "active accounts from this list")),
        (FILTERED.replace("ranked AS", "ranked(balance, id, active) AS"), QUESTION),
        (FILTERED.replace("id LIMIT 2", "id LIMIT 1"), QUESTION),
        (FILTERED + " LIMIT 1", QUESTION),
        (
            FILTERED.replace(
                "SELECT id, balance FROM ranked", "SELECT DISTINCT id, balance FROM ranked"
            ),
            QUESTION,
        ),
        (
            FILTERED.replace(
                "SELECT id, balance, active", "SELECT id, balance * 2 AS balance, active"
            ),
            QUESTION,
        ),
        (
            FILTERED.replace("WHERE active", "WHERE active AND id IN (SELECT id FROM ranked)"),
            QUESTION,
        ),
        (FILTERED.replace("FROM ranked WHERE", "FROM ranked JOIN flags USING(id) WHERE"), QUESTION),
        (FILTERED.replace("balance DESC, id LIMIT", "balance ASC, id LIMIT"), QUESTION),
    ],
)
def test_changes_to_the_selection_or_rank_are_preserved(sql, question):
    assert rerank_filtered_report(sql, BEFORE, question) == sql
