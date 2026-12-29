"""An SQL answer its review would refuse goes back to the writer once, with the doubt
(PathAnswer._again): what it writes then is held to all a first writing is and reviewed again.
A writer that keeps its SQL leaves the doubt standing. Synthetic."""

import json
import time
from datetime import date

import pytest

from core.analysis.athena import QueryFailed, QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.answer import ASKED_UNSHOWN, answer
from core.query.direct import DOUBTED_SAID, answer_directly
from core.query.explore import Explore
from core.query.path import Path
from core.query.record_source import population_paths
from core.query.spec import ColumnRef, Measure, Period, QuerySpec

SALES = TableKnowledge(
    id="dw.sales",
    source_id="source",
    database="dw",
    name="sales",
    role="event",
    columns=[
        ColumnKnowledge(name="day", type="date", role="time"),
        ColumnKnowledge(name="category", type="varchar"),
        ColumnKnowledge(name="amount", type="bigint"),
        # Its rows of 'Y' are left out of whatever is asked: the host adds that to the SQL.
        ColumnKnowledge(name="excluded", type="varchar", excludes_rows_when="Y"),
    ],
)
KNOWN = KnowledgeSnapshot(
    project_id="p", version=1, created_at="2026-01-01T00:00:00Z", tables=[SALES], joins=[],
    metrics=[], concepts=[], code_domains=[], analysis_runs=[],
)  # fmt: skip
QUESTION = "What did each category starting with a sell?"
COUNTED = "SELECT category, COUNT(*) AS sold FROM dw.sales WHERE category LIKE 'a%' GROUP BY 1"
SUMMED = "SELECT category, SUM(amount) AS sold FROM dw.sales WHERE category LIKE 'a%' GROUP BY 1"
DOUBT = {
    "answers": False,
    "kind": "figure",
    "problem": "It counts the rows of a category, not what they sold for.",
}
YES = {"answers": True}


class Model:
    """Reads the question into `spec`, none unless given, then writes each SQL and gives each
    review in turn."""

    def __init__(self, sqls, verdicts, spec=None):
        self.sqls, self.verdicts = list(sqls), list(verdicts)
        self.spec = spec or {"answerable": False, "unsupported": "other", "reason": "not said"}
        self.told, self.reviewed = [], []

    def converse(self, **request):
        tools = {t["toolSpec"]["name"] for t in request["toolConfig"]["tools"]}
        name = next(iter(tools & {"record_review", "record_sql", "record_query"}))
        if name == "record_review":
            self.reviewed.append(json.loads(request["messages"][0]["content"][0]["text"]))
            given = self.verdicts.pop(0)
        elif name == "record_sql":
            self.told.append([*request["messages"]])
            sql = self.sqls.pop(0)
            given = sql if isinstance(sql, dict) else {"answerable": True, "sql": sql}
        else:
            given = self.spec
        call = {"toolUseId": f"t{len(self.told)}", "name": name, "input": given}
        return {
            "stopReason": "tool_use",
            "output": {"message": {"role": "assistant", "content": [{"toolUse": call}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


def directly(model, ran, run=None, explore=None):
    """The SQL path as the runner asks it: what runs is kept in `ran`."""

    def run_sql(table, sql, *_):
        ran.append(" ".join(sql.split()))
        return run() if run else QueryResult(["category", "sold"], [["ab", str(len(ran))]], 5)

    return Path(
        "direct",
        lambda question, snapshot, periods: answer_directly(
            question, snapshot, client=model, model_id="m", run_sql=run_sql,
            today=date(2026, 1, 1), periods=periods, explore=explore,
        ),
    )  # fmt: skip


def asked(model, ran, before=(), run=None, explore=None, **options):
    return answer(
        QUESTION, KNOWN, client=model, model_id="m",
        run_sql=lambda *_: pytest.fail("the spec path runs nothing here"),
        today=date(2026, 1, 1), later=[*before, directly(model, ran, run, explore)], check=True,
        **options,
    )  # fmt: skip


def said_back(messages) -> tuple[str, str]:
    """The SQL the writer is shown as its own, and what it is told of it."""
    return messages[-2]["content"][0]["text"], messages[-1]["content"][0]["text"]


def test_an_answer_the_review_would_refuse_is_written_again_with_the_doubt():
    model, ran, steps, paths = Model([COUNTED, SUMMED], [DOUBT, YES]), [], [], []
    found = asked(model, ran, on_step=steps.append, on_path=paths.append)
    assert (found.status, found.engine, found.rows) == ("answered", "direct", [["ab", "2"]])
    assert "SUM(" in found.sql and "COUNT(" not in found.sql
    # Its writer is shown the SQL as it wrote it, told the doubt in the review's own words.
    first, again = model.told
    assert len(first) == 1 and again[:1] == first
    sql, told = said_back(again)
    assert sql == COUNTED and told.startswith(f"{DOUBTED_SAID} {DOUBT['problem']}")
    # What ran before and was doubted is said, as is that this one was read again.
    assert [(f.engine, f.kind) for f in found.fallthrough] == [
        ("queryspec", "shape"), ("direct", "doubted"),
    ]  # fmt: skip
    assert [n.code for n in found.notes].count("answer.retried_doubted") == 1
    # The second is reviewed as the first was: another SQL, the same question.
    one, two = model.reviewed
    assert one["question"] == two["question"] and one["sql"] != two["sql"]
    # One path the person watches, read again within it; both writings and reviews billed.
    assert paths == ["queryspec", "direct"]
    attempt = ["direct_write", "direct_run", "review"]
    assert steps == ["interpret", *attempt, "retry", *attempt]
    assert found.tokens == {"input": 5, "output": 5, "cached": 0, "written": 0}


def test_a_writer_that_may_look_is_told_in_the_conversation_it_wrote_in():
    model, ran = Model([COUNTED, SUMMED], [DOUBT, YES]), []
    found = asked(model, ran, explore=Explore())
    assert (found.status, found.engine, len(ran)) == ("answered", "direct", 2)
    # Its own turn as it came, and the doubt as what came of the SQL it recorded.
    first, again = model.told
    wrote, told = again[len(first) :]
    assert wrote["content"][0]["toolUse"]["input"]["sql"] == COUNTED
    [heard] = told["content"]
    assert heard["toolResult"]["toolUseId"] == wrote["content"][0]["toolUse"]["toolUseId"]
    [said] = heard["toolResult"]["content"]
    assert said["text"].startswith(f"{DOUBTED_SAID} {DOUBT['problem']}")


def test_the_rules_the_host_adds_to_what_runs_are_never_told_back():
    model, ran = Model([COUNTED, SUMMED], [DOUBT, YES]), []
    asked(model, ran)
    assert len(ran) == 2 and all("excluded" in sql for sql in ran)
    assert "excluded" not in " ".join(said_back(model.told[1]))


@pytest.mark.parametrize("kept", [COUNTED, f"-- as it was\n{COUNTED.replace(' FROM', '  FROM')};"])
def test_a_writer_that_keeps_its_sql_leaves_the_doubt_standing(kept):
    model, ran = Model([COUNTED, kept], [DOUBT]), []
    found = asked(model, ran)
    # Nothing new to run or to review: refused with the doubt, as it was before.
    assert (found.status, found.rows, len(ran)) == ("not_answerable", [], 1)
    assert found.refusal.code == "review.figure" and DOUBT["problem"] in found.message
    assert [(f.engine, f.kind) for f in found.fallthrough][1:] == [("direct", "doubted")]
    assert found.tokens["input"] == 4


def test_an_answer_doubted_twice_is_refused_and_asked_no_third_time():
    other = {**DOUBT, "problem": "It leaves out the days before March."}
    model, ran = Model([COUNTED, SUMMED], [DOUBT, other]), []
    found = asked(model, ran)
    assert (found.status, found.refusal.code, len(ran)) == ("not_answerable", "review.figure", 2)
    assert DOUBT["problem"] in found.message and "COUNT(" in found.sql
    assert [f.reason for f in found.fallthrough[1:]] == [DOUBT["problem"], other["problem"]]


def test_a_second_writing_that_gives_no_answer_leaves_the_doubt_standing():
    model, ran = Model([COUNTED, {"answerable": False, "reason": "No amounts."}], [DOUBT]), []
    found = asked(model, ran)
    assert (found.status, found.refusal.code) == ("not_answerable", "review.figure")
    assert [f.kind for f in found.fallthrough[1:]] == ["doubted", "not_answerable"]


@pytest.mark.parametrize("kind", ["ranks", "other", None])
def test_an_answer_served_with_its_doubt_is_not_written_again(kind):
    model, ran = Model([COUNTED], [{**DOUBT, "kind": kind}]), []
    found = asked(model, ran)
    assert (found.status, found.engine, len(ran)) == ("answered", "direct", 1)
    assert [f.kind for f in found.fallthrough[1:]] == ["doubted"]


def test_none_is_begun_once_the_question_s_time_is_spent(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr("core.query.answer.time.monotonic", lambda: clock[0])
    model, ran = Model([COUNTED], [DOUBT]), []
    path = directly(model, ran)

    def late(*asked_of):
        got = path.run(*asked_of)
        clock[0] = 11.0
        return got

    found = answer(
        QUESTION, KNOWN, client=model, model_id="m", run_sql=lambda *_: None,
        today=date(2026, 1, 1), later=[Path("direct", late)], check=True, start_by=10.0,
    )  # fmt: skip
    assert (found.status, found.refusal.code) == ("not_answerable", "review.figure")
    assert len(model.told) == 1 and [f.kind for f in found.fallthrough[1:]] == ["doubted"]


def test_the_second_writing_is_held_to_what_a_first_one_is():
    shown = [{"asked": "what each sold", "form": "value", "column": "sold"}]
    left_out = "SELECT category FROM dw.sales WHERE category LIKE 'a%' GROUP BY 1"
    model = Model(
        [COUNTED, *({"answerable": True, "sql": s, "outputs": shown} for s in (left_out, SUMMED))],
        [DOUBT, YES],
    )
    ran = []
    found = asked(model, ran)
    # The one leaving out what was asked never ran: sent back, as a first writing's is.
    assert (found.status, len(ran), len(model.told)) == ("answered", 2, 3)
    assert "SUM(" in found.sql
    assert "answer.retried_doubted" in [n.code for n in found.notes]


def test_what_the_last_asked_leaves_unshown_is_said_on_it():
    # Nothing is asked after the one written again: served with what it lacks, as the last is.
    lacking = [
        {"asked": "what each sold", "form": "value", "column": "sold"},
        {"asked": "the best seller", "form": "value", "column": ""},
    ]
    again = {"answerable": True, "sql": SUMMED, "outputs": lacking}
    model, ran = Model([COUNTED, again, again], [DOUBT, YES]), []
    found = asked(model, ran)
    assert (found.status, len(ran), len(model.told)) == ("answered", 2, 3)
    [unshown] = [n for n in found.notes if n.code == ASKED_UNSHOWN]
    assert unshown.params["outputs"] == "the best seller"
    assert [f.kind for f in found.fallthrough[1:]] == ["doubted"]


def test_the_column_the_last_asked_holds_the_period_to_is_said_on_it():
    days = "2025-04-01 to 2025-06-30"
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=SALES.id, aggregation="sum", column="amount", label="sold")],
        period=Period(
            start=date(2025, 4, 1), end=date(2025, 6, 30), quote=days,
            column=ColumnRef(table=SALES.id, column="day"),
        ),
    )  # fmt: skip
    held = " AND {} BETWEEN DATE '2025-04-01' AND DATE '2025-06-30' GROUP BY 1"
    by_day = COUNTED.replace(" GROUP BY 1", held.format("day"))
    by_paid = SUMMED.replace(" GROUP BY 1", held.format("paid"))
    model, ran = Model([by_day, by_paid], [DOUBT, YES], spec.model_dump(mode="json")), []
    known = KNOWN.model_copy(deep=True)
    known.tables[0].columns.append(ColumnKnowledge(name="paid", type="date", role="time"))

    def fails(*_):
        raise QueryFailed("the engine is away")

    found = answer(
        f"What did each category sell from {days}?", known, client=model, model_id="m",
        run_sql=fails, today=date(2026, 1, 1), later=[directly(model, ran)], check=True,
    )  # fmt: skip
    # Nothing is asked after it either: said on the answer, as it is on the last path's.
    assert (found.status, found.engine, len(ran)) == ("answered", "direct", 2)
    [on] = [n for n in found.notes if n.code == "period.on"]
    assert "SUM(" in found.sql and on.params["column"] == "sales.paid"
    assert [f.kind for f in found.fallthrough] == ["run", "doubted"]


def test_the_time_both_writings_took_is_the_path_s():
    def slowly(*_):
        time.sleep(0.05)
        return QueryResult(["category", "sold"], [["ab", "1"]], 5)

    model, ran = Model([COUNTED, SUMMED], [DOUBT, YES]), []
    found = asked(model, ran, run=slowly)
    assert found.elapsed_ms["direct"] >= 100


def test_a_doubted_answer_before_it_is_passed_over_for_the_one_written_again():
    # A path whose writer cannot be asked again (Ontop) passes on, as it did.
    before = answer_directly(
        QUESTION, KNOWN, client=Model([COUNTED], []), model_id="m",
        run_sql=lambda *_: QueryResult(["category", "sold"], [["ab", "9"]], 5),
        today=date(2026, 1, 1),
    )  # fmt: skip
    before._again = None
    model, ran = Model([COUNTED, SUMMED], [DOUBT, DOUBT, YES]), []
    found = asked(model, ran, before=[Path("ontop", lambda *_: before)])
    assert (found.status, found.engine, len(ran)) == ("answered", "direct", 2)
    assert "SUM(" in found.sql
    assert [(f.engine, f.kind) for f in found.fallthrough[1:]] == [
        ("ontop", "doubted"), ("direct", "doubted"),
    ]  # fmt: skip


def test_only_an_answer_can_be_asked_again():
    model = Model([{"answerable": False, "reason": "No amounts."}], [])
    got = directly(model, []).run(QUESTION, KNOWN, ())
    assert got.status == "not_answerable" and got._again is None


def test_the_records_a_question_has_to_keep_are_told_the_second_time_too():
    listed = "SELECT day, category, amount FROM dw.sales WHERE category LIKE 'a%'"
    model, ran = Model([listed, f"{listed} AND amount > 0"], []), []
    [path] = population_paths([directly(model, ran)], "p", SALES.id)
    got = path.run(QUESTION, KNOWN, ())
    again = got._again("It lists the sales of nothing.")
    assert (got.status, again.status, len(ran)) == ("answered", "answered", 2)
    # Asked outside the records' own contract, it is held to them all the same.
    payloads = [json.loads(messages[0]["content"][0]["text"]) for messages in model.told]
    assert [p["records_from"]["table"] for p in payloads] == ["dw.sales", "dw.sales"]
    # And no third time.
    assert again._again is None
