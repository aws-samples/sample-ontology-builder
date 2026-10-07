"""An evaluation case asked back offering its clarify_answer (the gold's table) is asked
again with it picked, as a person's pick is passed on in the conversation (chosen): the
answer after the pick is scored (answered_after_pick), beside the ask-back itself."""

from knoria_api.evaluation import CaseResult, EvalCase, EvaluationReport, _after_pick
from knoria_core.analysis.athena import QueryResult
from knoria_core.query.answer import Answer

GOLD = QueryResult(["n"], [["7"]], 0)


class Runner:
    def __init__(self, rows):
        self.rows, self.asked = rows, []

    def ask(self, project_id, question, snapshot, *, pins, chosen):
        self.asked.append(list(chosen))
        return Answer(
            question=question,
            status="answered",
            knowledge_version=1,
            columns=["n"],
            rows=self.rows,
            column_types=["bigint"],
            billed_bytes=17,
        )


class Verdict:
    def __init__(self, match):
        self.match = match


def judge(got):
    return Verdict(got.rows == GOLD.rows)


def case(answer: str = "dw.a") -> EvalCase:
    return EvalCase(id="c", question="어제 NRU", gold_sql="SELECT 7", clarify_answer=answer)


def test_the_gold_s_table_picked_is_asked_again_and_its_answer_scored():
    right = Runner([["7"]])
    assert _after_pick(right, "p", None, case(), ["dw.a", "dw.b"], None, GOLD, judge) == (
        "answered",
        True,
        17,
    )
    assert right.asked == [["dw.a"]]
    wrong = Runner([["8"]])
    assert _after_pick(wrong, "p", None, case(), ["dw.a", "dw.b"], None, GOLD, judge) == (
        "answered",
        False,
        17,
    )


def test_no_pick_where_it_was_not_offered_or_the_case_names_none():
    runner = Runner([["7"]])
    assert _after_pick(runner, "p", None, case(), ["dw.b", "dw.c"], None, GOLD, judge) == (
        "",
        False,
        0,
    )
    assert _after_pick(runner, "p", None, case(""), ["dw.a"], None, GOLD, judge) == ("", False, 0)
    assert _after_pick(runner, "p", None, case(), None, None, GOLD, judge) == ("", False, 0)
    assert runner.asked == []


def test_the_report_counts_the_answers_right_after_the_pick():
    picked = CaseResult(
        id="c",
        question="q",
        tags=[],
        gold_by="",
        status="needs_clarification",
        match=False,
        clarify_correct=True,
        after_pick_status="answered",
        after_pick_match=True,
    )
    report = EvaluationReport(
        project_id="p", knowledge_version=1, started_at="2026-10-05T00:00:00Z", cases=[picked]
    )
    assert (report.clarify_matched, report.answered_after_pick) == (1, 1)
