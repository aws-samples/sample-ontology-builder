"""Later paths asked for less (query/lean.py): a path with no value of the form asked is not
asked; a refusal is read by the kind its writer recorded, so only a missing table has every
path asked again; and SQL that did not run is written a third time while the engine says
something new. Off, every request is what it was."""

import json
import sys
import threading
import time
from datetime import date
from pathlib import Path as File
from types import SimpleNamespace

import pytest

from core.query import direct, sparql
from core.query.answer import answer
from core.query.asked_outputs import UNWRITTEN_FORM, AskedOutput
from core.query.catalog_lacks import holding
from core.query.chosen_call import told_to_call
from core.query.engines import ReplayEngine
from core.query.explore import Explore
from core.query.lean import Lean, askable, fresh
from core.query.path import Fallthrough, Path, PathAnswer
from core.query.replanning import repair_for
from core.query.spec import QuerySpec
from core.stopping import answered_after, heeding

sys.path.insert(0, str(File(__file__).parent))
from test_explore import QUESTION, SNAPSHOT, TODAY, TOTAL, Engine, Writer, called, record
from test_linking import KNOWLEDGE

LIST = AskedOutput(asked="amounts of each day", form="list")
VALUE = AskedOutput(asked="day")
BAD = "SELECT nosuch FROM shop.orders"
WORSE = "SELECT amount + missing FROM shop.orders"


def written(sql):
    return [record(sql)]


def answered(writer, lean=None, explore=None, engine=None):
    return direct.answer_directly(
        QUESTION,
        SNAPSHOT,
        client=writer,
        model_id="m",
        run_sql=engine or Engine(),
        today=TODAY,
        lean=lean,
        explore=explore,
    )


# What a writer records of its refusal.


def refusing(refused_for, lacks=()):
    said = {"answerable": False, "reason": "답할 수 없음", "refused_for": refused_for}
    return [called("record_sql", **said, lacks=list(lacks))]


def fields_of(request, tool):
    [spec] = [
        t["toolSpec"] for t in request["toolConfig"]["tools"] if t["toolSpec"]["name"] == tool
    ]
    return set(spec["inputSchema"]["json"]["properties"])


@pytest.mark.parametrize("explore", [None, Explore()])
def test_the_sql_writer_records_why_it_refuses_only_when_asked_lean(explore):
    told, lean = Writer(written(TOTAL)), Writer(refusing("data", ["payments.method"]))
    answered(told, explore=explore)
    got = answered(lean, Lean(), explore)

    assert not {"refused_for", "lacks"} & fields_of(told.sent[0], "record_sql")
    assert {"refused_for", "lacks"} <= fields_of(lean.sent[0], "record_sql")
    assert (got.status, got.refused_for, got.lacks) == (
        "not_answerable",
        "data",
        ["payments.method"],
    )
    # The rest of the request is the same to the byte, but that a writer that could be
    # forced to call its tool is told to (chosen_call); one that may look never was.
    for request in (told.sent[0], lean.sent[0]):
        for tool in request["toolConfig"]["tools"]:
            schema = tool["toolSpec"]["inputSchema"]["json"]
            for name in ("refused_for", "lacks"):
                schema["properties"].pop(name, None)
    before = told.sent[0] if explore else told_to_call(told.sent[0], "record_sql")
    assert json.dumps(before) == json.dumps(lean.sent[0])


def test_the_sparql_writer_records_why_it_refuses_only_when_asked_lean():
    seen = []

    class Model:
        def converse(self, **request):
            seen.append(request)
            said = {"answerable": False, "reason": "순서대로 고를 수 없음", "refused_for": "shape"}
            block = {"toolUse": {"name": "record_sparql", "input": said}}
            return {"output": {"message": {"content": [block]}}, "usage": {}}

    asked = ("q", SNAPSHOT, Model(), "m", TODAY)
    sparql.to_sparql(*asked)
    got, _ = sparql.to_sparql(*asked, lean=True)

    assert not {"refused_for", "lacks"} & fields_of(seen[0], "record_sparql")
    assert {"refused_for", "lacks"} <= fields_of(seen[1], "record_sparql")
    assert got.refused_for == "shape"


# A form a path has no value of.


def test_ontop_is_not_asked_for_a_form_sparql_has_no_value_of():
    later = [Path("ontop", lambda *_: None), Path("direct", lambda *_: None)]
    asked, unasked = askable(later, [VALUE, LIST])
    assert [p.engine for p in asked] == ["direct"]
    assert [(f.engine, f.code) for f in unasked] == [("ontop", UNWRITTEN_FORM)]
    assert "amounts of each day (list)" in unasked[0].reason
    # A value a row, as any question asks: every path is asked.
    asked, unasked = askable(later, [VALUE])
    assert [p.engine for p in asked] == ["ontop", "direct"] and unasked == []


@pytest.mark.parametrize(("lean", "ran"), [(False, ["ontop", "direct"]), (True, ["direct"])])
def test_the_question_goes_on_without_it_and_says_why(lean, ran):
    begun = []

    def path(engine, **got):
        def run(*_):
            begun.append(engine)
            return PathAnswer(**got)

        return Path(engine, run)

    spec = QuerySpec(answerable=False, refused_for="shape", unsupported="목록", outputs=[LIST])
    got = answer(
        QUESTION,
        SNAPSHOT,
        client=None,
        model_id="m",
        run_sql=lambda *_: None,
        today=date(2026, 1, 1),
        engine=ReplayEngine(spec),
        later=[
            path("ontop", status="not_answerable", message="못 함"),
            path("direct", status="answered", sql=TOTAL, columns=["total"], rows=[["150"]]),
        ],
        lean=lean,
    )
    assert (got.status, got.engine) == ("answered", "direct") and sorted(begun) == sorted(ran)
    # Either way the answer says why each path before it did not give it.
    assert [f.engine for f in got.fallthrough] == ["queryspec", "ontop"]
    assert got.fallthrough[1].code == (UNWRITTEN_FORM if lean else "")


# A path read first, while one read after it holds an answer.


@pytest.mark.parametrize(
    ("lean", "beside", "told"),
    [(True, "answered", True), (False, "answered", False), (True, "failed", False)],
)
def test_the_first_path_is_told_when_one_after_it_has_answered(lean, beside, told):
    ended = threading.Event()
    heard = []

    def ontop(*_):
        assert ended.wait(timeout=5)
        for _ in range(200):  # the other path's end is said just after it
            if answered_after():
                break
            time.sleep(0.005)
        heard.append(answered_after())
        return PathAnswer(status="answered", sql=TOTAL, columns=["total"], rows=[["7"]])

    def sql_path(*_):
        ended.set()
        return PathAnswer(status=beside, sql=TOTAL, columns=["total"], rows=[["150"]])

    got = answer(
        QUESTION,
        SNAPSHOT,
        client=None,
        model_id="m",
        run_sql=lambda *_: None,
        today=date(2026, 1, 1),
        engine=ReplayEngine(QuerySpec(answerable=False, refused_for="shape", unsupported="목록")),
        later=[Path("ontop", ontop), Path("direct", sql_path)],
        lean=lean,
    )
    assert heard == [told]
    # Told or not, what it answers is read first.
    assert (got.engine, got.rows) == ("ontop", [["7"]])
    assert not answered_after()


@pytest.mark.parametrize("in_hand", [False, True])
def test_sparql_sent_back_is_not_written_again_while_an_answer_is_in_hand(in_hand):
    class Model:
        asked = 0

        def converse(self, **request):
            self.asked += 1
            said = {"answerable": True, "sparql": "SELECT ?id WHERE {" + " }" * (self.asked - 1)}
            block = {"toolUse": {"name": "record_sparql", "input": said}}
            return {"output": {"message": {"content": [block]}}, "usage": {"inputTokens": 5}}

    model, answered = Model(), threading.Event()
    with heeding(answered):
        if in_hand:
            answered.set()
        got, spent = sparql.to_sparql("q", SNAPSHOT, model, "m", TODAY)
    assert model.asked == (1 if in_hand else 2)
    assert got._failure == (sparql.ANSWERED_AFTER if in_hand else "")
    assert spent["input"] == 5 * model.asked  # what it did write is billed


# SQL that did not run.


def test_words_of_the_same_failure_elsewhere_in_the_sql_are_no_news():
    heard = []
    assert fresh(heard, "COLUMN_NOT_FOUND: line 3:8: Column 'x' cannot be resolved")
    assert not fresh(heard, "COLUMN_NOT_FOUND: line 12:1: Column 'x'  cannot be resolved")
    assert fresh(heard, "COLUMN_NOT_FOUND: line 12:1: Column 'y' cannot be resolved")


def test_sql_failing_for_a_new_reason_is_written_once_more_told_both():
    writer = Writer(written(BAD), written(WORSE), written(TOTAL))
    got = answered(writer, Lean())
    assert got.status == "answered" and got.rows == [["150"]]
    said = writer.sent[2]["messages"][-1]["content"][0]["text"]
    assert "missing" in said and "nosuch" in said


@pytest.mark.parametrize(
    ("lean", "second"),
    [
        (None, WORSE),  # not lean: two writings, as before
        (Lean(), BAD + " AS o"),  # the engine says what it said: nothing new to mend it by
        (Lean(until=0.0), WORSE),  # past the time a later path may begin
    ],
)
def test_it_is_not_written_a_third_time_for_nothing(lean, second):
    writer = Writer(written(BAD), written(second), written(TOTAL))
    got = answered(writer, lean)
    assert (got.status, got.failure_code) == ("failed", direct.RUN_FAILED)
    assert len(writer.sent) == 2


def test_it_is_never_written_a_fourth_time():
    third = "SELECT other_name FROM shop.orders"
    writer = Writer(written(BAD), written(WORSE), written(third), written(TOTAL))
    got = answered(writer, Lean())
    assert got.status == "failed" and len(writer.sent) == 3
    # The reason kept is the last SQL's alone.
    assert "other_name" in got.message and "missing" not in got.message


# Whether every path is asked again.


def failing(*failures, spec=None, refusal=None):
    return SimpleNamespace(
        fallthrough=[Fallthrough(reason="", **f) for f in failures],
        refusal=refusal,
        spec=spec,
        message="",
    )


SHAPE = {"engine": "queryspec", "kind": "shape"}
NOT_SPARQL = {"engine": "ontop", "kind": "not_answerable", "refused_for": "shape"}
DID_NOT_RUN = {"engine": "direct", "kind": "failed", "code": "direct.run_failed"}


def lacking(engine="direct", *lacks):
    return {
        "engine": engine,
        "kind": "not_answerable",
        "refused_for": "data",
        "lacks": list(lacks),
    }


def test_a_computation_no_path_could_say_has_the_queryspec_alone_asked_again():
    repair = repair_for(KNOWLEDGE, failing(SHAPE, NOT_SPARQL, DID_NOT_RUN), lean=True)
    assert repair.simpler and not (repair.widen or repair.kept or repair.terminal)
    # Its query written and refused by the code is no missing table either.
    coded = {"engine": "ontop", "kind": "not_answerable", "code": "sparql.ungrouped"}
    assert repair_for(KNOWLEDGE, failing(SHAPE, coded, DID_NOT_RUN), lean=True).simpler
    # Not lean, as before: any path not answering has every path asked again.
    before = repair_for(KNOWLEDGE, failing(SHAPE, NOT_SPARQL, DID_NOT_RUN))
    assert before.widen and not before.simpler


@pytest.mark.parametrize(
    "missed",
    [
        lacking("direct", "dw.sales.amt"),
        lacking("ontop"),
        # Nothing recorded of why: taken as a miss, as before.
        {"engine": "direct", "kind": "not_answerable"},
        {"engine": "queryspec", "kind": "not_answerable", "code": "spec.narrow_view"},
    ],
)
def test_a_table_missing_has_every_path_asked_again(missed):
    repair = repair_for(KNOWLEDGE, failing(SHAPE, NOT_SPARQL, missed), lean=True)
    assert repair.widen and not repair.simpler and not repair.kept


def test_what_is_named_missing_is_linked_with_the_table_that_holds_it():
    repair = repair_for(KNOWLEDGE, failing(SHAPE, lacking("direct", "dw.sales.x")), lean=True)
    assert "dw.sales" in repair.tables
    spec = QuerySpec(answerable=False, refused_for="data", lacks=["dw.users.nothing"])
    by_spec = {"engine": "queryspec", "kind": "not_answerable"}
    repair = repair_for(KNOWLEDGE, failing(by_spec, spec=spec), lean=True)
    assert "dw.users" in repair.tables


def test_a_writer_that_could_open_every_table_is_not_shown_more_of_them():
    answer_ = failing(SHAPE, NOT_SPARQL, lacking("direct", "nowhere"))
    assert repair_for(KNOWLEDGE, answer_, lean=True, opened=True).kept == "looked"
    # Named as something the knowledge does hold, it is shown it.
    held = failing(SHAPE, NOT_SPARQL, lacking("direct", "dw.sales"))
    assert repair_for(KNOWLEDGE, held, lean=True, opened=True).widen
    # Its SQL not written at all says nothing of the tables: another path's miss stands.
    failed = failing(lacking("ontop"), {"engine": "direct", "kind": "failed"})
    assert repair_for(KNOWLEDGE, failed, lean=True, opened=True).widen


def test_a_run_and_a_failure_stand_as_before():
    empty = {"engine": "direct", "kind": "empty"}
    assert repair_for(KNOWLEDGE, failing(SHAPE, NOT_SPARQL, empty), lean=True).kept == "expressed"
    failed = {"engine": "ontop", "kind": "failed"}
    assert repair_for(KNOWLEDGE, failing(failed, DID_NOT_RUN), lean=True).kept == "failed"
    unknown = failing(SHAPE, refusal=SimpleNamespace(code="column.unknown", params={}))
    assert repair_for(KNOWLEDGE, unknown, lean=True).missing


def test_a_name_is_held_by_the_tables_that_have_it():
    # A table by its id or name; a column under its table, however deep the path into it.
    assert holding(KNOWLEDGE, ["dw.sales"]) == {"dw.sales"} == holding(KNOWLEDGE, ["SALES"])
    [column] = [c.name for c in KNOWLEDGE.table("dw.sales").columns][:1]
    assert "dw.sales" in holding(KNOWLEDGE, [f"sales.{column}.inner"])
    assert holding(KNOWLEDGE, ["nowhere.at_all", ""]) == frozenset()
