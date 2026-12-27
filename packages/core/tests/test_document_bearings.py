"""What a document's rules bear on, read twice at once with it: every rule asked by its number,
one left out asked once more, and nothing made up of an answer."""

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import pytest

from core.documents import bearings as module
from core.documents.bearings import (
    BearingsFailed,
    DocumentBearings,
    defined,
    parts_of,
    read,
    request,
)
from core.documents.model import DocumentStatement, Evidence


def said(n: int, kind: str, text: str, term: str = "", *, segment: int = 0, **held: Any):
    at = Evidence(segment=segment, start=0, end=len(text), quote=text)
    return DocumentStatement(id=f"s{n}", kind=kind, term=term, text=text, evidence=at, **held)


STATED = [
    said(0, "rule", "The store's day is counted in UTC."),
    said(1, "definition", "A loan is completed once it is scanned.", "Completed loan", segment=1),
    said(2, "metric", "Timely returns over completed loans.", "On-time rate", segment=2),
    said(3, "fact", "The manual replaces version 2.", segment=3),
    said(4, "rule", "A lost item is never timely.", "Lost item", segment=2),
]
SECTIONS = {0: "1. General", 1: "2. Loans", 2: "3. Returns", 3: "", 4: "3. Returns"}


def answered(*rules: dict[str, Any]) -> dict[str, Any]:
    use = {"toolUse": {"name": module.TOOL, "input": {"rules": list(rules)}}}
    return {"output": {"message": {"content": [{"text": "read"}, use]}}}


class Reader:
    """A model that gives its answers in turn, and keeps what it was asked. The second reading of
    the document is given `again`, or what the first was."""

    def __init__(self, *answers: Any, again: Sequence[Any] | None = None) -> None:
        self.answers = [*answers, *(answers if again is None else again)]
        self.calls: list[dict[str, Any]] = []

    @property
    def asked(self) -> list[dict[str, Any]]:
        """What each of the two readings asked: the same."""
        half = len(self.calls) // 2
        assert self.calls[:half] == self.calls[half:] and not self.answers
        return self.calls[:half]

    def __call__(self, **asked: Any) -> dict[str, Any]:
        self.calls.append(json.loads(asked["messages"][0]["content"][0]["text"]))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_a_document_defining_nothing_or_stating_no_rule_is_asked_nothing():
    assert parts_of([STATED[0], STATED[3]]) == []
    assert parts_of([STATED[1], STATED[2]]) == []
    assert read([STATED[0]], {}, Reader(), "m") == ([], [])


def test_the_reader_is_shown_the_headings_the_things_defined_and_every_rule():
    # A rule of a word is both a thing a question may ask for and a rule of the others.
    assert defined(STATED) == [1, 2, 4]
    [part] = parts_of(STATED)
    assert part == ([1, 2, 4], [0, 3, 4])
    asked = request(STATED, SECTIONS, part, "the-model")
    assert asked["modelId"] == "the-model"
    assert asked["toolConfig"]["toolChoice"] == {"tool": {"name": module.TOOL}}
    shown = json.loads(asked["messages"][0]["content"][0]["text"])
    assert shown == {
        "sections": ["1. General", "2. Loans", "3. Returns"],
        "defines": [
            {"n": 2, "name": "Completed loan", "in": "2. Loans", "says": STATED[1].text},
            {"n": 3, "name": "On-time rate", "in": "3. Returns", "says": STATED[2].text},
            {"n": 5, "name": "Lost item", "in": "3. Returns", "says": STATED[4].text},
        ],
        "rules": [
            {"n": 1, "in": "1. General", "says": STATED[0].text},
            {"n": 4, "in": "", "says": STATED[3].text},
            {"n": 5, "in": "3. Returns", "says": STATED[4].text},
        ],
    }


def test_a_written_formula_is_shown_with_the_words_that_do_not_hold_it_and_words_are_cut():
    with_formula = [
        said(0, "metric", "The rate of returns.", "Rate", formula="a / b"),
        said(1, "metric", "It is a / b.", "Rate two", formula="a / b"),
        said(2, "rule", "x" * (module.SAID_CHARS + 5)),
    ]
    [part] = parts_of(with_formula)
    asked = request(with_formula, {}, part, "m")
    shown = json.loads(asked["messages"][0]["content"][0]["text"])
    assert [d["says"] for d in shown["defines"]] == ["The rate of returns. (a / b)", "It is a / b."]
    assert shown["rules"][0]["says"] == "x" * module.SAID_CHARS
    assert shown["sections"] == []


def test_each_rule_is_kept_with_what_it_bears_on_and_one_of_nothing_too():
    reader = Reader(
        answered(
            {"n": 1, "every": True, "role": "date"},
            {"n": 4},
            {"n": 5, "on": [3, 5, 3], "role": "counts"},
        )
    )
    bearings, unread = read(STATED, SECTIONS, reader, "m")
    assert unread == [] and len(reader.asked) == 1
    assert [b.model_dump() for b in bearings] == [
        {"statement": "s0", "on": [], "every": True, "role": "date"},
        {"statement": "s3", "on": []},
        # Never on itself, and once.
        {"statement": "s4", "on": ["s2"], "role": "counts"},
    ]


def test_a_rule_of_everything_names_nothing_beside():
    reader = Reader(answered({"n": 1, "on": [2], "every": True}, {"n": 4}, {"n": 5}))
    bearings, _ = read(STATED, SECTIONS, reader, "m")
    assert bearings[0].every and bearings[0].on == []


def test_a_number_that_is_no_rules_or_nothing_defined_is_dropped():
    reader = Reader(
        answered(
            {"n": 1, "on": [1, 2, 4, 99, 0, -1]},
            {"n": 2, "on": [3]},
            {"n": 77, "on": [3]},
            {"n": 4},
            {"n": 5},
        )
    )
    bearings, unread = read(STATED, SECTIONS, reader, "m")
    assert [(b.statement, b.on) for b in bearings] == [("s0", ["s1"]), ("s3", []), ("s4", [])]
    assert unread == []


def test_a_rule_answered_twice_bears_on_all_it_was_said_to():
    reader = Reader(
        answered(
            {"n": 1, "on": [2], "role": "date"},
            {"n": 1, "on": [3, 2]},
            {"n": 4, "every": True},
            {"n": 4, "on": [2], "role": "holds"},
            {"n": 5},
        )
    )
    bearings, _ = read(STATED, SECTIONS, reader, "m")
    assert [(b.on, b.every, b.role) for b in bearings] == [
        (["s1", "s2"], False, "date"),
        ([], True, "holds"),
        ([], False, None),
    ]


def test_the_rules_left_out_are_asked_once_more_alone_and_then_kept_as_unread():
    reader = Reader(answered({"n": 1, "on": [2]}), answered({"n": 1, "on": [3]}, {"n": 4}))
    bearings, unread = read(STATED, SECTIONS, reader, "m")
    assert [[r["n"] for r in asked["rules"]] for asked in reader.asked] == [[1, 4, 5], [4, 5]]
    # What was answered stays as it was; a fact left out is no rule to be read again.
    assert [(b.statement, b.on) for b in bearings] == [("s0", ["s1"]), ("s3", [])]
    assert unread == ["s4"]


def test_an_answer_of_another_shape_is_asked_again():
    reader = Reader(
        answered({"on": [2]}), answered({"n": 1}, {"n": 4}, {"n": 5, "on": [2], "role": "once"})
    )
    bearings, unread = read(STATED, SECTIONS, reader, "m")
    assert [b.on for b in bearings] == [[], [], ["s1"]] and unread == []


@pytest.mark.parametrize(
    "answer", [answered({"on": [2]}), {"output": {"message": {"content": []}}}]
)
def test_a_document_no_call_answered_has_all_it_was_asked_of_unread(answer):
    told: list[Exception] = []
    bearings, unread = read(STATED, SECTIONS, Reader(answer, answer), "m", failed=told.append)
    # The fact with the rules: no call said it is of nothing.
    assert bearings == [] and unread == ["s0", "s3", "s4"]
    assert [type(e) for e in told] == [BearingsFailed] * 2


def many(defines: int, rules: int) -> list[DocumentStatement]:
    held = [said(i, "metric", f"figure {i}", f"F{i}") for i in range(defines)]
    return held + [said(defines + i, "rule", f"rule {i}") for i in range(rules)]


def test_a_long_document_is_asked_in_parts_every_rule_of_everything_defined(monkeypatch):
    monkeypatch.setattr(module, "DEFINED_AT_ONCE", 2)
    monkeypatch.setattr(module, "RULES_AT_ONCE", 2)
    stated = many(3, 3)
    assert parts_of(stated) == [
        ([0, 1], [3, 4]),
        ([2], [3, 4]),
        ([0, 1], [5]),
        ([2], [5]),
    ]
    reader = Reader(
        answered({"n": 4, "on": [1], "role": "counts"}, {"n": 5}),
        answered({"n": 4, "on": [3]}, {"n": 5, "every": True, "role": "date"}),
        answered({"n": 6, "on": [2]}),
        answered({"n": 6}),
    )
    bearings, unread = read(stated, {}, reader, "m")
    assert [(b.statement, b.on, b.every, b.role) for b in bearings] == [
        ("s3", ["s0", "s2"], False, "counts"),
        ("s4", [], True, "date"),
        ("s5", ["s1"], False, None),
    ]
    assert unread == []


def test_a_rule_read_of_some_of_the_things_defined_alone_is_unread(monkeypatch):
    """What it bears on among the others is not known: kept, it would read as all it is of."""
    monkeypatch.setattr(module, "DEFINED_AT_ONCE", 2)
    told: list[Exception] = []
    reader = Reader(answered({"n": 4, "on": [1]}), RuntimeError("throttled"))
    bearings, unread = read(many(3, 1), {}, reader, "m", failed=told.append)
    assert bearings == [] and unread == ["s3"] and str(told[0]) == "throttled"


def test_a_book_past_the_most_calls_has_the_rules_of_its_first_read(monkeypatch):
    monkeypatch.setattr(module, "RULES_AT_ONCE", 1)
    monkeypatch.setattr(module, "MOST_CALLS", 2)
    reader = Reader(answered({"n": 2, "on": [1]}), answered({"n": 3}))
    bearings, unread = read(many(1, 4), {}, reader, "m")
    assert [b.statement for b in bearings] == ["s1", "s2"] and unread == ["s3", "s4"]


def test_one_defining_more_than_the_calls_hold_is_asked_nothing(monkeypatch):
    """Of some of the things defined alone no rule is read: the calls would be for nothing."""
    monkeypatch.setattr(module, "DEFINED_AT_ONCE", 1)
    monkeypatch.setattr(module, "MOST_CALLS", 3)
    assert len(parts_of(many(3, 2))) == 3
    assert parts_of(many(4, 2)) == [] and read(many(4, 2), {}, Reader(), "m") == ([], [])


def test_the_calls_are_as_many_as_hold_everything_defined_and_no_part_of_it(monkeypatch):
    monkeypatch.setattr(module, "DEFINED_AT_ONCE", 1)
    monkeypatch.setattr(module, "RULES_AT_ONCE", 1)
    monkeypatch.setattr(module, "MOST_CALLS", 3)
    # Two calls a rule: the third call would read a second rule of the first thing alone.
    assert parts_of(many(2, 3)) == [([0], [2]), ([1], [2])]


def test_what_was_read_before_is_neither_asked_of_nor_told_of_again(monkeypatch):
    monkeypatch.setattr(module, "RULES_AT_ONCE", 2)
    stated = many(1, 5)
    # The places of the rules left, in their order, whatever batch they were of.
    assert parts_of(stated, {"s1", "s2", "s4"}) == [([0], [3, 5])]
    reader = Reader(answered({"n": 4, "on": [1]}), answered({"n": 6}))
    bearings, unread = read(stated, {}, reader, "m", known={"s1", "s2", "s4"})
    assert [[r["n"] for r in a["rules"]] for a in reader.asked] == [[4, 6], [6]]
    assert [(b.statement, b.on) for b in bearings] == [("s3", ["s0"]), ("s5", [])]
    assert unread == []
    # The rules past the calls stay past them, what was read of the first ones aside.
    monkeypatch.setattr(module, "MOST_CALLS", 2)
    assert parts_of(stated, {"s1", "s2", "s3", "s4"}) == []


def test_no_call_is_begun_without_the_time_for_it(monkeypatch):
    monkeypatch.setattr(module, "RULES_AT_ONCE", 2)
    time = iter([True, False, False, False, False])
    told: list[Exception] = []
    # Of the first two rules one is left out, with no time to ask of it again; the call of the
    # third is not begun, nor any of the second reading. Neither is a call that failed.
    reader = Reader(answered({"n": 2, "on": [1]}), again=[])
    bearings, unread = read(
        many(1, 3), {}, reader, "m", begin=lambda: next(time), failed=told.append
    )
    assert [(b.statement, b.on) for b in bearings] == [("s1", ["s0"])]
    assert unread == ["s2", "s3"] and len(reader.calls) == 1 and told == []


def test_the_calls_are_run_as_the_caller_runs_them(monkeypatch):
    monkeypatch.setattr(module, "RULES_AT_ONCE", 1)
    ran = []

    def backwards(one, parts):
        parts = list(parts)
        ran.append(len(parts))
        return [one(p) for p in parts]

    reader = Reader(answered({"n": 2, "on": [1]}), answered({"n": 3}))
    read(many(1, 2), {}, reader, "m", at_once=backwards)
    # Both readings in one go, every part of the first before those of the second.
    assert ran == [4]
    assert [a["rules"][0]["n"] for a in reader.calls] == [2, 3, 2, 3]


# ---- the two readings of a document -----------------------------------------------------

# What a reading says of the first rule and of the last: one it places on everything, and one it
# places on a word alone.
WHOLE = {"n": 1, "every": True, "role": "computes"}
OF_ONE = {"n": 1, "on": [3], "role": "computes"}
REST = ({"n": 4}, {"n": 5, "on": [2], "role": "counts"})


@pytest.mark.parametrize(
    ("first", "second", "role", "parted"),
    [
        (OF_ONE, WHOLE, "computes", ["every"]),
        (WHOLE, OF_ONE, "computes", ["every"]),
        (WHOLE, WHOLE, "computes", []),
        ({"n": 1}, WHOLE, "computes", ["every", "role"]),
        # What it says of the computing is the first's, where that says it.
        ({"n": 1, "on": [2], "role": "shown"}, WHOLE, "shown", ["every", "role"]),
    ],
)
def test_what_either_reading_places_on_everything_is_of_everything(first, second, role, parted):
    """ "Amounts are kept in hundredths" is said once for every figure, and a reading placed it on
    the one it stands near: each other was told nothing of it."""
    told: list[str] = []
    reader = Reader(answered(first, *REST), again=[answered(second, *REST)])
    bearings, unread = read(STATED, SECTIONS, reader, "m", parted=told.append)
    assert (bearings[0].statement, bearings[0].on, bearings[0].every) == ("s0", [], True)
    assert bearings[0].role == role and unread == [] and told == parted
    # The others are as the two say them.
    assert [(b.statement, b.on, b.every) for b in bearings[1:]] == [
        ("s3", [], False),
        ("s4", ["s1"], False),
    ]


def test_in_all_else_the_first_reading_is_as_it_would_be_alone():
    """A rule on more words in the second is not of them: either may err, and of a word a rule
    is wrongly placed on there would be twice as many."""
    told: list[str] = []
    first = answered({"n": 1, "on": [2], "role": "date"}, {"n": 4}, {"n": 5, "on": [2, 3]})
    second = answered(
        {"n": 1, "on": [3], "role": "counts"}, {"n": 4, "on": [2]}, {"n": 5, "on": [3, 2]}
    )
    for each, kept in (
        ((first, second), [(["s1"], "date"), ([], None), (["s1", "s2"], None)]),
        ((second, first), [(["s2"], "counts"), (["s1"], None), (["s2", "s1"], None)]),
    ):
        told.clear()
        reader = Reader(each[0], again=[each[1]])
        bearings, unread = read(STATED, SECTIONS, reader, "m", parted=told.append)
        assert [(b.on, b.role) for b in bearings] == kept and unread == []
        assert not any(b.every for b in bearings) and told == ["on", "role", "on"]


def test_what_one_of_the_two_did_not_read_is_as_the_other_read_it():
    """A call that did not answer, or a rule it left out twice."""
    whole = answered({"n": 1, "on": [2]}, {"n": 4}, {"n": 5, "on": [3]})
    part = [answered({"n": 1, "on": [3]}), answered({"n": 4})]
    told: list[Any] = []
    for first, again, on in (
        ([RuntimeError("throttled")], [whole], ["s1"]),
        ([whole], [RuntimeError("throttled")], ["s1"]),
        (part, [whole], ["s2"]),
        ([whole], part, ["s1"]),
    ):
        reader = Reader(*first, again=again)
        bearings, unread = read(STATED, SECTIONS, reader, "m", failed=told.append)
        assert [(b.statement, b.on) for b in bearings] == [("s0", on), ("s3", []), ("s4", ["s2"])]
        assert unread == []
    assert [str(e) for e in told] == ["throttled"] * 2


def test_a_fact_that_a_call_answered_and_left_out_is_of_nothing_whatever_the_other_did():
    left = [answered({"n": 1}, {"n": 5}), answered({"n": 1})]
    for first, again in (
        (left, [RuntimeError("throttled")]),
        ([RuntimeError("throttled")], left),
    ):
        bearings, unread = read(STATED, SECTIONS, Reader(*first, again=again), "m")
        assert [b.statement for b in bearings] == ["s0", "s4"] and unread == []


def test_a_rule_neither_reading_read_of_everything_defined_is_unread(monkeypatch):
    """Of some of the things defined by the one, and of the others by the other: what is known of
    it is no reading of it."""
    monkeypatch.setattr(module, "DEFINED_AT_ONCE", 2)
    one, other = answered({"n": 4, "on": [1]}), answered({"n": 4, "every": True})
    lost = RuntimeError("throttled")
    bearings, unread = read(many(3, 1), {}, Reader(one, lost, again=[lost, other]), "m")
    assert bearings == [] and unread == ["s3"]
    bearings, unread = read(many(3, 1), {}, Reader(one, lost, again=[one, other]), "m")
    assert [(b.every, b.on) for b in bearings] == [(True, [])] and unread == []


def test_what_is_kept_is_read_back_and_what_is_not_so_is_not_written():
    kept = DocumentBearings(
        project_id="p",
        document_id="d",
        analysis_version=2,
        model="m",
        created_at=datetime(2026, 12, 24, tzinfo=UTC),
        bearings=[{"statement": "s0", "on": ["s1"]}],  # type: ignore[list-item]
    )
    written = kept.model_dump_json()
    assert DocumentBearings.model_validate_json(written) == kept
    assert "unread" not in written and "every" not in written and "role" not in written
    assert "basis" not in written
