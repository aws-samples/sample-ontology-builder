"""An evaluation case asked back offering its clarify_answer (the gold's table) is asked
again with it picked, as a person's pick is passed on in the conversation (chosen): the
answer after the pick is scored (answered_after_pick), beside the ask-back itself; and an
answer after the pick that is none keeps what it said (its message and refusal)."""

from datetime import UTC, date, datetime

from application.questions.evaluation import (
    AfterPick,
    CaseResult,
    EvalCase,
    EvalPart,
    EvaluationReport,
    _after_pick,
    _compound,
    gold_key,
)
from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.answer import Answer, Refusal
from core.query.spec import Clarification, Option, TermRef

GOLD = QueryResult(["n"], [["7"]], 0)


class Runner:
    def __init__(self, rows, status="answered"):
        self.rows, self.status, self.asked = rows, status, []

    def ask(self, project_id, question, snapshot, *, pins, chosen):
        self.asked.append(list(chosen))
        if self.status == "boom":
            raise RuntimeError("throttled")
        if self.status != "answered":
            return Answer(
                question=question,
                status=self.status,
                knowledge_version=1,
                message="그날 상태 지표는 없습니다",
                refusal=Refusal(code="reading.state_over_period", params={"table": "dw.a"}),
                billed_bytes=5,
            )
        return Answer(
            question=question,
            status="answered",
            knowledge_version=1,
            sql="SELECT 7",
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


def snapshot() -> KnowledgeSnapshot:
    def table(id):
        return TableKnowledge(
            id=id,
            source_id="s",
            database="dw",
            name=id.split(".")[1],
            columns=[ColumnKnowledge(name="n", type="bigint", role="measure")],
        )

    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 10, 5, tzinfo=UTC),
        analysis_runs=[],
        tables=[table("dw.a"), table("dw.b"), table("dw.c")],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )


def pick(runner, asked, picked_case=None):
    answer = (
        asked_back("어제 NRU", asked)
        if asked is not None
        else Answer(question="어제 NRU", status="answered", knowledge_version=1)
    )
    return _after_pick(runner, "p", snapshot(), picked_case or case(), answer, None, GOLD, judge)


def test_the_gold_s_table_picked_is_asked_again_and_its_answer_scored():
    right = Runner([["7"]])
    assert pick(right, ["dw.a", "dw.b"]) == AfterPick(
        status="answered", match=True, billed_bytes=17, sql="SELECT 7"
    )
    assert right.asked == [["dw.a"]]
    found = pick(Runner([["8"]]), ["dw.a", "dw.b"])
    assert (found.status, found.match, found.billed_bytes) == ("answered", False, 17)


def test_an_answer_after_the_pick_that_is_none_keeps_its_message_and_refusal():
    found = pick(Runner([], status="not_answerable"), ["dw.a", "dw.b"])
    assert (found.status, found.match, found.billed_bytes) == ("not_answerable", False, 5)
    assert found.message == "그날 상태 지표는 없습니다"
    assert found.refusal == Refusal(code="reading.state_over_period", params={"table": "dw.a"})
    lost = pick(Runner([], status="boom"), ["dw.a"])
    assert (lost.status, lost.billed_bytes, lost.message) == (
        "failed",
        None,
        "RuntimeError: throttled",
    )


def test_no_pick_where_it_was_not_offered_or_the_case_names_none():
    runner = Runner([["7"]])
    assert pick(runner, ["dw.b", "dw.c"]) == AfterPick()
    assert pick(runner, ["dw.a"], case("")) == AfterPick()
    assert pick(runner, None) == AfterPick()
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


# A compound case whose parts ask back (each part asks which game):
# a part's ask-back is read as a whole question's is.
DAY = date(2026, 7, 29)


def gold_part(sql: str, value: str) -> EvalPart:
    return EvalPart(
        gold_sql=sql,
        gold_result={"columns": ["n"], "types": ["bigint"], "rows": [[value]]},
        gold_result_for=gold_key(sql, DAY),
    )


def two_parts(allowed=("dw.a", "dw.b")) -> EvalCase:
    return EvalCase(
        id="both",
        question="전후 3일 NRU와 국가별 NRU",
        as_of=DAY,
        parts=[gold_part("SELECT 1", "1"), gold_part("SELECT 2", "2")],
        clarify_acceptable=list(allowed),
        clarify_answer="dw.a",
    )


def asked_back(text: str, tables=("dw.a", "dw.b")) -> Answer:
    options = [Option(label=t, refers=[TermRef(table=t)]) for t in tables]
    return Answer(
        question=text,
        status="needs_clarification",
        knowledge_version=1,
        message="어느 범위로 볼까요?",
        clarification=Clarification(term="NRU", question="어느 범위로 볼까요?", options=options),
        billed_bytes=3,
    )


def answered(text: str, value: str, billed: int = 10) -> Answer:
    return Answer(
        question=text,
        status="answered",
        knowledge_version=1,
        sql=f"SELECT {value} -- {text}",
        columns=["n"],
        rows=[[value]],
        column_types=["bigint"],
        scanned_bytes=1,
        billed_bytes=billed,
    )


class PartsRunner:
    """The question split in two; part 1 asks back, part 2 answers; part 1 with the pick
    gives `after`."""

    split_questions = True

    def __init__(self, after: Answer, offered=("dw.a", "dw.b")):
        self.after, self.offered, self.asked = after, offered, []

    def pin(self, project_id, snapshot, day):
        return None

    def ask(self, project_id, text, snapshot, *, pins, split=True, part=False, chosen=()):
        self.asked.append((text, part, list(chosen)))
        if text == "전후 3일 NRU와 국가별 NRU":
            return Answer(
                question=text,
                status="split",
                parts=["전후 3일 NRU", "국가별 NRU"],
                knowledge_version=1,
                billed_bytes=100,
            )
        if text == "전후 3일 NRU":
            return self.after if chosen else asked_back(text, self.offered)
        return answered(text, "2")


def compound(runner: PartsRunner, case: EvalCase) -> CaseResult:
    start = CaseResult(id=case.id, question=case.question, tags=[], status="failed", match=False)
    return _compound(runner, "p", snapshot(), case, start, DAY)


def test_a_part_asked_back_right_and_answered_right_after_the_pick_is_the_ask_back_s_hit():
    runner = PartsRunner(answered("전후 3일 NRU", "1"))
    found = compound(runner, two_parts())
    assert runner.asked[-1] == ("전후 3일 NRU", True, ["dw.a"])
    assert (found.status, found.match_v2, found.parts_matched) == ("split", False, 1)
    assert (found.clarify_correct, found.after_pick_status, found.after_pick_match) == (
        True,
        "answered",
        True,
    )
    assert found.clarify_tables == ["dw.a", "dw.b"]
    first, second = found.parts
    assert (first.status, first.clarify_correct, first.after_pick_status) == (
        "needs_clarification",
        True,
        "answered",
    )
    assert (first.sql, first.matched_part, second.matched_part) == (
        "SELECT 1 -- 전후 3일 NRU",
        0,
        1,
    )
    assert found.billed_bytes == 100 + 3 + 10 + 10
    report = EvaluationReport(
        project_id="p", knowledge_version=1, started_at="2026-10-08T00:00:00Z", cases=[found]
    )
    assert (report.matched_v2, report.clarify_matched, report.answered_after_pick) == (0, 1, 1)


def test_a_part_asked_back_between_tables_the_case_does_not_allow_is_no_hit():
    runner = PartsRunner(answered("전후 3일 NRU", "1"), offered=("dw.a", "dw.z"))
    found = compound(runner, two_parts())
    assert (found.clarify_correct, found.after_pick_match) == (False, False)
    assert found.parts[0].clarify_correct is False


def test_a_wrong_or_refused_answer_after_a_part_s_pick_is_no_hit_and_keeps_what_it_said():
    wrong = compound(PartsRunner(answered("전후 3일 NRU", "9")), two_parts())
    assert (wrong.clarify_correct, wrong.after_pick_status, wrong.after_pick_match) == (
        True,
        "answered",
        False,
    )
    refused = Answer(
        question="전후 3일 NRU",
        status="not_answerable",
        knowledge_version=1,
        message="그날 상태 지표는 없습니다",
        refusal=Refusal(code="reading.state_over_period"),
        billed_bytes=4,
    )
    found = compound(PartsRunner(refused), two_parts())
    assert (found.after_pick_status, found.after_pick_match) == ("not_answerable", False)
    first = found.parts[0]
    assert (first.after_pick_message, first.after_pick_refusal) == (
        "그날 상태 지표는 없습니다",
        Refusal(code="reading.state_over_period"),
    )
    assert first.answer_rows == 0 and first.matched_part is None


def test_parts_answered_without_asking_back_are_scored_as_before():
    class Direct(PartsRunner):
        def ask(self, project_id, text, snapshot, *, pins, split=True, part=False, chosen=()):
            if text == "전후 3일 NRU":
                return answered(text, "1")
            return super().ask(project_id, text, snapshot, pins=pins, split=split, part=part)

    found = compound(Direct(answered("x", "1")), two_parts())
    assert (found.match_v2, found.clarify_correct, found.after_pick_status) == (True, False, "")
    assert found.clarify_tables is None and found.billed_bytes == 120


def test_the_option_picked_is_taught_as_the_conversation_s_term_as_a_reply_is():
    # A metric asked back (two figures of one name): its option names the gold's table and
    # its column. A person's pick teaches the option as a term and passes it on; the
    # evaluation's pick does the same, so the figure is not asked again.
    seen = []

    class Taught(Runner):
        def ask(self, project_id, question, snapshot, *, pins, chosen):
            seen.append(([t.term for t in snapshot.terms], list(chosen)))
            return super().ask(project_id, question, snapshot, pins=pins, chosen=chosen)

    options = [
        Option(
            label="결제 유저 수 (a)",
            meaning="a의 결제 유저 수",
            refers=[TermRef(table="dw.a", column="n")],
        ),
        Option(
            label="결제 유저 수 (b)",
            meaning="b의 결제 유저 수",
            refers=[TermRef(table="dw.b", column="n")],
        ),
    ]
    metric = Answer(
        question="어제 NRU",
        status="needs_clarification",
        knowledge_version=1,
        clarification=Clarification(
            kind="choice", term="결제 유저 수", question="어느 지표로 볼까요?", options=options
        ),
    )
    found = _after_pick(Taught([["7"]]), "p", snapshot(), case(), metric, None, GOLD, judge)
    assert (found.status, found.match) == ("answered", True)
    assert seen == [(["결제 유저 수"], ["dw.a"])]
