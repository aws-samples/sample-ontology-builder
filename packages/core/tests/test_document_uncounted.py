"""Which rows a document says are in no figure of the business (core.query.document_uncounted):
two readings of each rule that may say so, held to its words and to the catalog. A made-up survey
some of whose answer sheets come in blank, in the three languages."""

import json
from collections.abc import Sequence
from typing import Any

import pytest
from test_document_repeats import COPIES, NOWHERE, SHEETS, SURVEY, Client, Says, stated
from test_query_semantics import column

from core.analysis.json_text import JsonField
from core.documents.bearings import Bearing
from core.knowledge.model import KnowledgeSnapshot
from core.query import document_uncounted as module
from core.query.document_uncounted import (
    CALCULATIONS,
    READINGS,
    Counted,
    Read,
    RowsOut,
    Uncounted,
    asked,
    asking,
    read,
    request_text,
    tool_spec,
)
from core.query.spec import Condition, ConditionTree

BLANK = {
    "en": "Blank sheets are kept with the others and are in none of our figures.",
    "ko": "빈 답안지는 다른 것과 함께 보관하고 어느 집계에도 넣지 않는다.",
    "ja": "白紙の用紙は他のものと一緒に保管し、どの集計にも入れない。",
}
IN_NONE = {
    "en": "are in none of our figures",
    "ko": "어느 집계에도 넣지 않는다",
    "ja": "どの集計にも入れない",
}
# One that is of one figure alone.
OF_ONE = {
    "en": "The mean number of pages leaves blank sheets out.",
    "ko": "평균 쪽수에는 빈 답안지를 넣지 않는다.",
    "ja": "平均ページ数には白紙の用紙を含めない。",
}
EACH_LANGUAGE = pytest.mark.parametrize("language", BLANK)
X = "sheets.state = 'X'"
BLANKS = Condition(table=SHEETS, column="state", op="=", value="X")
A_COPY = Condition(table=SHEETS, column="copy_of", op="is not null", value="")


def out(n: int, quote: str = IN_NONE["en"], condition: str = X) -> dict[str, Any]:
    return {"n": n, "kind": "uncounted", "quote": quote, "condition": condition}


def other(n: int) -> dict[str, Any]:
    return {"n": n, "kind": "other"}


def read_by(
    model: Says,
    *said: str,
    places: Sequence[int] | None = None,
    view: KnowledgeSnapshot = SURVEY,
    **more: Any,
) -> Read:
    of = range(len(said)) if places is None else places
    found = read(stated(*said), {0: "Sheets"}, [*of], view, model, **more)
    assert len(model.asked) <= model.most, "asked more often than there were answers"
    return found


def both(*answer: dict[str, Any]) -> Says:
    return Says(*[[*answer]] * READINGS)


# ---- what a rule says --------------------------------------------------------------------


@EACH_LANGUAGE
def test_the_rows_a_rule_leaves_out_of_every_figure_are_kept_with_its_clause(language: str):
    model = both(out(1, IN_NONE[language]), other(2))
    found = read_by(model, BLANK[language], OF_ONE[language])
    [kept] = found.kept
    assert (kept.statement, kept.quote, kept.out) == ("s0", IN_NONE[language], BLANKS)
    assert (kept.table, kept.by, kept.tables, kept.data) == (SHEETS, [], [], None)
    assert found == Read([kept], {"s0": "uncounted", "s1": "other"}, {}, {}, [])
    assert len(model.asked) == READINGS and model.told == []
    # As its reader wrote it: what a definition that waits for those rows is told.
    assert kept.said == X


@EACH_LANGUAGE
def test_rows_of_several_kinds_are_one_condition(language: str):
    said = f"{BLANK[language]} {COPIES[language]}"
    model = both(out(1, NOWHERE[language], f"{X} OR sheets.copy_of IS NOT NULL"))
    [kept] = read_by(model, said).kept
    assert kept.out == ConditionTree(any_of=[BLANKS, A_COPY]) and kept.table == SHEETS


def test_a_field_of_a_column_that_holds_objects_tells_the_rows_too():
    of = SURVEY.table(SHEETS)
    trial = JsonField(path=["trial"], kind="boolean", seen=9)
    extra = column("extra", "string", "attribute").model_copy(update={"json_fields": [trial]})
    held = of.model_copy(update={"columns": [*of.columns, extra]})
    tables = [held if t.id == SHEETS else t for t in SURVEY.tables]
    view = SURVEY.model_copy(update={"tables": tables})
    model = both(out(1, condition="sheets.\"extra.trial\" = 'true'"))
    [kept] = read_by(model, BLANK["en"], view=view).kept
    assert kept.out == Condition(table=SHEETS, column="extra.trial", op="=", value="true")


# ---- two readings -------------------------------------------------------------------------


def test_two_readings_that_write_one_thing_otherwise_are_alike():
    one, other_ = "sheets.state IN ('X', 'D')", "sheets.state = 'D' OR sheets.state = 'X'"
    alike = Says([out(1, condition=one)], [out(1, condition=other_)])
    assert len(read_by(alike, BLANK["en"]).kept) == 1


def test_a_third_reading_settles_what_the_two_part_on():
    blank, copies = out(1), out(1, condition="sheets.copy_of IS NOT NULL")
    for one, another, third, kinds, apart in (
        (blank, other(1), blank, {"s0": "uncounted"}, {}),
        (other(1), blank, blank, {"s0": "uncounted"}, {}),
        (blank, other(1), other(1), {"s0": "other"}, {}),
        (blank, copies, copies, {"s0": "uncounted"}, {}),
        (blank, copies, out(1, condition="sheets.pages = 0"), {}, {"s0": "rows_apart"}),
        (blank, other(1), copies, {}, {"s0": "kinds_apart"}),
    ):
        model = Says([one], [another], [third])
        found = read_by(model, BLANK["en"])
        assert (found.kinds, found.apart, len(model.asked)) == (kinds, apart, READINGS + 1)
        assert [x.out for x in found.kept] == (
            [A_COPY if third is copies else BLANKS] if "uncounted" in kinds.values() else []
        )
        assert found.unread == [] and found.lost == {}


def test_no_third_is_asked_where_a_call_did_not_answer():
    """What one of the two left unread is read with the next registration, whole."""
    failures: list[Exception] = []
    model = Says([out(1), other(2)], TimeoutError("slow"))
    found = read_by(model, BLANK["en"], OF_ONE["en"], failed=failures.append)
    assert found == Read([], {}, {}, {}, ["s0", "s1"]) and len(model.asked) == READINGS
    assert [type(x) for x in failures] == [TimeoutError]
    never = read_by(Says(), BLANK["en"], begin=lambda: False)
    assert never.unread == ["s0"]


def test_a_rule_one_of_the_two_did_not_answer_is_settled_with_those_that_part():
    model = Says([out(1), other(2)], [other(1)], [other(1)], [out(1), other(2)])
    found = read_by(model, BLANK["en"], OF_ONE["en"])
    assert found.kinds == {"s0": "uncounted", "s1": "other"} and found.unread == []


# ---- held to the words and to the catalog -----------------------------------------------------


@pytest.mark.parametrize(
    ("wrote", "code"),
    [
        (out(1, quote=""), "not_said"),
        (out(1, condition=" "), "not_said"),
        (out(1, quote="are in no figure"), "misquoted"),
        (out(1, condition="sheets.blank = true"), "not_read"),
        (out(1, condition="sheets.state ="), "not_read"),
        (out(1, condition="sheets.sheet_id IN (SELECT copy_of FROM sheets)"), "not_computed"),
        (out(1, condition=f"{X} OR marks.score = 0"), "of_many_tables"),
        (out(1, condition="sheets.state = 'Q'"), "value_unheld"),
        (out(1, condition="sheets.state NOT IN ('D', 'Q')"), "value_unheld"),
    ],
)
def test_what_does_not_hold_is_told_back_once_and_kept_only_where_it_then_holds(
    wrote: dict[str, Any], code: str
):
    model = Says([wrote], [out(1)], [wrote], [out(1)])
    found = read_by(model, BLANK["en"])
    assert [x.out for x in found.kept] == [BLANKS] and found.lost == {}
    assert len(model.told) == READINGS and all(x.count("\n- 1: ") == 1 for x in model.told)
    never = Says(*[[wrote]] * 6)
    assert read_by(never, BLANK["en"]).apart == {"s0": code} and never.answers == []
    # Told of it, it is read as nothing of the kind: by what it was lost is kept, for whoever asks.
    lost = read_by(Says([wrote], [other(1)], [wrote], [other(1)]), BLANK["en"])
    assert (lost.kept, lost.kinds, lost.lost) == ([], {"s0": "other"}, {"s0": code})
    for once in ([[wrote], [other(1)], [other(1)]], [[other(1)], [wrote], [other(1)]]):
        assert read_by(Says(*once), BLANK["en"]).lost == {"s0": code}  # of one reading alone


def test_only_what_does_not_hold_or_was_not_answered_is_asked_again():
    bad = out(1, condition="sheets.state = 'Q'")
    again = [out(1), out(2, OF_ONE["en"]), out(3, NOWHERE["en"], "sheets.copy_of IS NOT NULL")]
    model = Says([bad, other(2)], again, [bad, other(2)], again)
    found = read_by(model, BLANK["en"], OF_ONE["en"], COPIES["en"])
    # What held the first time is not read again, whatever the second answer says of it.
    assert found.kinds == {"s0": "uncounted", "s1": "other", "s2": "uncounted"}
    [told, _] = model.told
    assert "\n- 1: " in told and "\n- 3: it is not answered" in told and "\n- 2: " not in told


def test_it_is_told_back_only_while_there_is_time():
    bad = [out(1, condition="sheets.state = 'Q'")]
    turns = iter([True, False, True, False])
    model = Says(bad, bad)
    found = read_by(model, BLANK["en"], begin=lambda: next(turns, False))
    assert (found.apart, model.told, len(model.asked)) == ({"s0": "value_unheld"}, [], 2)


def test_an_answer_that_is_not_of_its_form_or_not_asked_for_is_none():
    unformed = {"n": 1, "kind": "uncounted", "rows": X}
    model = Says(*[[unformed, other(2), out(3), out(9), out(0)]] * 4)
    found = read_by(model, BLANK["en"], OF_ONE["en"], COPIES["en"], places=[0, 1])
    assert found.kinds == {"s1": "other"} and found.unread == ["s0"]


# ---- borne out ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "borne_out"),
    [
        (None, False),
        (RowsOut(rows=900, out=20), True),
        (RowsOut(rows=900, out=0), False),
        (RowsOut(rows=900, out=20, counted=1), False),
        (RowsOut(rows=900, out=20, unsaid=1), False),
        (RowsOut(outcome="failed", rows=900, out=20), False),
        (RowsOut(outcome="over_time", rows=900, out=20), False),
    ],
)
def test_code_carries_out_what_two_calculations_and_the_data_bear_out(
    data: RowsOut | None, borne_out: bool
):
    of = {"statement": "s0", "quote": "q", "out": BLANKS, "data": data}
    words = [f"w{n}" for n in range(CALCULATIONS)]
    assert Uncounted.model_validate({**of, "by": words}).upheld is borne_out
    assert not Uncounted.model_validate({**of, "by": words[1:]}).upheld


@pytest.mark.parametrize(
    ("data", "is_told"),
    [
        (None, False),
        (RowsOut(rows=900, out=2), True),
        # The data has no such row, or no other.
        (RowsOut(rows=900, out=0), False),
        (RowsOut(rows=900, out=900), False),
        (RowsOut(rows=0, out=0), False),
        # A calculation that carries the rule out counts one of them; that one leaves others out
        # says nothing of these.
        (RowsOut(rows=900, out=2, counted=1), False),
        (RowsOut(rows=900, out=2, unsaid=5), True),
        (RowsOut(outcome="failed", rows=900, out=2), False),
        (RowsOut(outcome="over_time", rows=900, out=2), False),
    ],
)
def test_the_rows_are_told_to_what_waits_for_them_where_the_data_has_some_and_others(
    data: RowsOut | None, is_told: bool
):
    of = {"statement": "s0", "quote": "q", "out": BLANKS, "data": data}
    kept = Uncounted.model_validate({**of, "said": X})
    # Whether or not a calculation bears the rule out.
    assert kept.told is is_told and not kept.upheld
    assert kept.model_copy(update={"by": ["a", "b"]}).told is is_told
    # What was kept before the words were is not told, and is written as it was.
    before = Uncounted.model_validate(of)
    assert not before.told and '"said"' not in before.model_dump_json()


def test_what_is_kept_reads_back_as_it_was():
    data = RowsOut(rows=900, out=20, only=["voided_on"])
    tables = [Counted(table=SHEETS), Counted(table="svy.marks", via=["svy.marks_sheets"])]
    tree = ConditionTree(any_of=[BLANKS, A_COPY])
    for kept in (
        Uncounted(statement="s0", quote="q", out=BLANKS),
        Uncounted(statement="s0", quote="q", out=BLANKS, said=X),
        Uncounted(statement="s0", quote="q", out=tree, by=["a"], tables=tables, data=data, on="x"),
    ):
        assert Uncounted.model_validate_json(kept.model_dump_json()) == kept
        assert kept.table == SHEETS


# ---- what is asked ------------------------------------------------------------------------------


def test_a_rule_of_which_rows_are_counted_everywhere_is_asked_of(monkeypatch: pytest.MonkeyPatch):
    statements = stated("a", "b", "c", "d", "e")
    of: list[dict[str, Any]] = [
        {"every": True, "role": "counts"},
        {"every": False, "role": "counts"},
        {"every": True, "role": "once"},
        {"every": True, "role": None},
        {"every": True, "role": "counts"},
    ]
    said = [
        Bearing.model_validate({"statement": s.id, **x})
        for s, x in zip(statements, of, strict=True)
    ]
    assert asked(statements, said) == [0, 4] and asked(statements, []) == []
    monkeypatch.setattr(module, "MOST_RULES", 1)
    assert asked(statements, said) == [0]


def test_a_call_is_shown_the_whole_of_each_part_a_rule_stands_in():
    statements = [
        s.model_copy(
            update={"id": f"s{i}", "evidence": s.evidence.model_copy(update={"segment": at})}
        )
        for i, (at, s) in enumerate(
            zip((2, 0, 1, 2), stated("Desks.", "Post.", "Hours.", BLANK["en"]), strict=True)
        )
    ]
    shown = json.loads(request_text(statements, {0: "Post", 2: " Sheets "}, [3]))
    beside = [{"says": "Desks."}, {"n": 4, "says": BLANK["en"]}]
    assert shown == {"sections": [{"heading": "Sheets", "statements": beside}]}
    # The parts as they stand in the document, however its statements do.
    shown = json.loads(request_text(statements, {}, [0, 1]))
    assert [x["statements"][0].get("n") for x in shown["sections"]] == [2, 1]


def test_the_model_is_shown_the_catalog_and_what_is_untrusted():
    client = Client(lambda: {"rules": [other(1)]})
    ask = asking(client, "m", "CATALOG {}")
    # The stand-in's answer is under the other reading's tool: whichever it is, it is the answer.
    assert ask([{"role": "user", "content": [{"text": "{}"}]}]) == {"rules": [other(1)]}
    [request] = client.asked
    texts = [b["text"] for b in request["system"] if "text" in b]
    assert texts[0].startswith("You read what one business document says of rows that are in none")
    assert "CATALOG {}" in texts and request["modelId"] == "m"
    assert request["toolConfig"]["toolChoice"] == {"tool": {"name": module.TOOL}}
    # Every kind the schema offers is told of, and none other.
    schema = tool_spec()["toolSpec"]["inputSchema"]["json"]
    kinds = schema["$defs"]["RuleSaid"]["properties"]["kind"]["enum"]
    assert kinds == ["uncounted", "other"]
    assert all(f"- {kind}: " in texts[0] for kind in kinds)
