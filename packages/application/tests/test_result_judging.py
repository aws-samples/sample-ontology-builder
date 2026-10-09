"""Keep operator gold semantics while registered cases require complete tie evidence."""

from unittest.mock import Mock

import pytest

from application.knowledge.evaluation_checks import check_answer
from application.knowledge.evaluation_models import EvaluationCheck
from application.questions import evaluation
from core.analysis.athena import QueryResult
from core.query.answer import Answer

SQL = "SELECT item, amount FROM shop.sales ORDER BY amount DESC LIMIT 2"
GOLD = QueryResult(["item", "amount"], [["a", "30"], ["b", "20"]], 0)
TIED_ROWS = [["a", "30", "1", "0"], ["b", "20", "2", "0"], ["c", "20", "2", "0"]]


@pytest.mark.parametrize("truncated", [False, True])
@pytest.mark.parametrize(
    ("rows", "match"),
    [
        ([["a", "30"], ["b", "20"]], True),
        ([["a", "30"], ["c", "20"]], True),
        ([["b", "20"], ["a", "30"]], False),
        ([["b", "20"], ["c", "20"]], False),
        ([["a", "30"], ["d", "10"]], False),
    ],
)
def test_operator_top_n_keeps_its_existing_tie_semantics(monkeypatch, truncated, rows, match):
    reference = Mock(
        return_value=QueryResult(
            ["item", "amount", "rank", "offset"], TIED_ROWS, 0, truncated=truncated
        )
    )
    monkeypatch.setattr(evaluation, "run_gold", reference)
    judge = evaluation._judge(None, "p", None, SQL, GOLD)
    assert judge(QueryResult(["item", "amount"], rows, 0)).match is match
    reference.assert_called_once()


def test_operator_known_gold_failure_is_logged_without_customer_values(monkeypatch, caplog):
    reference = Mock(side_effect=evaluation.GoldFailed("private customer cell value"))
    monkeypatch.setattr(evaluation, "run_gold", reference)
    judge = evaluation._judge(None, "p", None, SQL, GOLD)
    assert judge(GOLD).match
    assert "evaluation.tie_query_failed" in caplog.text
    assert "GoldFailed" in caplog.text
    assert "private customer cell value" not in caplog.text


def test_operator_unexpected_judge_errors_are_not_silenced(monkeypatch):
    monkeypatch.setattr(evaluation, "run_gold", Mock(side_effect=RuntimeError("unexpected")))
    with pytest.raises(RuntimeError, match="unexpected"):
        evaluation._judge(None, "p", None, SQL, GOLD)


def test_registered_checks_do_not_grade_a_truncated_tie_set_as_complete():
    calls = []

    def reference(sql):
        calls.append(sql)
        if sql == SQL:
            return GOLD
        return QueryResult(["item", "amount", "rank", "offset"], TIED_ROWS[:2], 0, truncated=True)

    checked = check_answer(
        EvaluationCheck(kind="sql_result", value=SQL),
        "Top items?",
        Answer(
            question="Top items?",
            status="answered",
            knowledge_version=1,
            columns=["item", "amount"],
            rows=[["a", "30"], ["c", "20"]],
        ),
        100,
        reference,
    )
    assert checked.verdict == "unverified"
    assert "동점" in checked.reason and len(calls) == 2
