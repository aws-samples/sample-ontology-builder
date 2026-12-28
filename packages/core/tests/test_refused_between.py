"""A question after one that got no answer, where an answer was shown before that. Its readers were
given that answer alone, and "by customer instead" was counted without the plant the refused one
had asked of (2026-12-28). They are given both, and which of the two the question goes on from is
theirs to say; what the refused one said is said (previous_answer, relative_days, untold_values)."""

import sys
from datetime import UTC, date, datetime
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation, for_questions
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge, TermRef
from core.query.answer import Answer, answer
from core.query.document_held import document_id
from core.query.held import HeldDefinition
from core.query.linking import link
from core.query.previous_answer import (
    _NO_RESULT,
    _NO_RESULT_SINCE,
    PreviousAnswer,
    UnansweredRequest,
    following,
    payload,
    unanswered_question,
)
from core.query.spec import QuerySpec

sys.path.append(str(Path(__file__).parent))
from test_query import told
from test_query_semantics import column, on_duck, snapshot, table

VISITS = "clinic.visits"
CLINIC = snapshot(
    [
        table(
            VISITS,
            [
                column("visit_id", "string", "identifier"),
                column("ward", "string", "code", values=["N1", "S1", "S2"]),
                column("minutes", "bigint", "measure"),
                column("seen_on", "date", "time"),
            ],
            key_columns=["visit_id"],
            key_verified=True,
        )
    ]
)
ROWS: dict[str, list[tuple]] = {
    VISITS: [
        ("v1", "N1", 20, date(2026, 11, 2)),
        ("v2", "N1", 50, date(2026, 11, 3)),
        ("v3", "S1", 40, date(2026, 11, 3)),
        ("v4", "S2", 10, date(2026, 11, 4)),
        ("v5", "N1", 30, date(2026, 10, 9)),
    ]
}
# What was asked and answered; then, refused, of one ward, of one day and of the long ones; and
# what is asked now.
ASKED = {
    "ko": (
        "2026년 11월 진료 건수를 병동별로 보여줘.",
        ("N1 병동만 보면?", "2026년 11월 3일만 보면?", "30분 넘은 것만 보면?"),
        "병동별 말고 전체 합계만.",
    ),
    "en": (
        "Show the visits of November 2026 by ward.",
        ("Only ward N1?", "Only November 3, 2026?", "Only those over 30 minutes?"),
        "Not by ward, just the total.",
    ),
    "ja": (
        "2026年11月の診療件数を病棟別に出して。",
        ("N1病棟だけだと?", "2026年11月3日だけだと?", "30分を超えた分だけだと?"),
        "病棟別ではなく合計だけ。",
    ),
}
NOVEMBER = {"start": "2026-11-01", "end": "2026-11-30"}
IN_THREE = pytest.mark.parametrize("language", ["ko", "en", "ja"])


def _spec(**more: Any) -> dict:
    counted = {"aggregation": "count", "table": VISITS, "label": "visits"}
    return {"answerable": True, "measures": [counted], "period": NOVEMBER} | more


def _of(name: str, op: str, value: str) -> list[dict]:
    return [{"table": VISITS, "column": name, "op": op, "value": value}]


def _shown(question: str) -> PreviousAnswer:
    by_ward = [{"table": VISITS, "column": "ward", "label": "ward"}]
    return PreviousAnswer(
        question=question,
        engine="queryspec",
        sql="SELECT 1",
        columns=("ward", "visits"),
        spec=QuerySpec.model_validate(_spec(dimensions=by_ward)),
    )


def _edited(*also: str, **more: Any) -> dict:
    """An edit of the answer shown: the total, and what the refused request had asked."""
    changed = [{"part": part, "previous": "it", "now": ""} for part in ("grain", *also)]
    return _spec(edits_previous=True, changed=changed, **more)


def _answered(
    language: str,
    refused: int | str | None,
    spec: dict,
    clinic: KnowledgeSnapshot = CLINIC,
) -> tuple[Answer, list[str]]:
    """The answer to the third question by a writer of `spec`, and what it was told each time,
    after the request refused (one of ASKED's, or its words)."""
    first, between, now = ASKED[language]
    calls: list[dict] = []

    class Writer:
        def converse(self, **request):
            calls.append(request)
            return {
                "output": {"message": {"content": [{"toolUse": {"input": spec}}]}},
                "usage": {"inputTokens": 10, "outputTokens": 5},
            }

    said = between[refused] if isinstance(refused, int) else refused
    since = None if said is None else UnansweredRequest(said, ())
    with following(_shown(first), unanswered=since):
        found = answer(
            now,
            clinic,
            client=Writer(),
            model_id="m",
            run_sql=on_duck(CLINIC, ROWS),
            today=date(2026, 12, 6),
        )
    return found, [told(call) for call in calls]


def _quoted(language: str) -> str:
    return {"ko": "2026년 11월 3일", "en": "November 3, 2026", "ja": "2026年11月3日"}[language]


@IN_THREE
def test_what_a_refused_request_asked_is_kept_by_the_next(language):
    """A ward, a day and a number that neither this question nor the answer before says: they are
    the person's, asked in between."""
    third = {"start": "2026-11-03", "end": "2026-11-03", "quote": _quoted(language)}
    for refused, spec, rows in (
        (0, _edited(filters=_of("ward", "=", "N1")), [["2"]]),
        (1, _edited("period", period=third), [["2"]]),
        (2, _edited(filters=_of("minutes", ">", "30")), [["2"]]),
    ):
        found, given = _answered(language, refused, spec)
        assert (found.rows, len(given)) == (rows, 1), (refused, given[1:], found.message)
        sent = [n.code for n in found.notes if n.code.startswith("sent_back.")]
        assert sent == []
        # Both are in the request, and the refused one as such.
        assert ASKED[language][0] in given[0] and ASKED[language][1][refused] in given[0]


@IN_THREE
def test_what_no_one_asked_is_still_sent_back(language):
    """The same ward and the same day, where no request between them was refused."""
    third = {"start": "2026-11-03", "end": "2026-11-03", "quote": _quoted(language)}
    for spec in (_edited(filters=_of("ward", "=", "N1")), _edited("period", period=third)):
        _, given = _answered(language, None, spec)
        assert len(given) == 2


@IN_THREE
def test_a_question_that_goes_back_to_the_answer_takes_nothing_from_the_refused_one(language):
    """Code adds nothing of it and asks nothing of the writer: whether the question goes on from it
    is the writer's to say."""
    for refused in range(3):
        found, given = _answered(language, refused, _edited())
        assert (found.rows, len(given)) == ([["4"]], 1), found.message


LAST_SIXTY = {
    "ko": ("최근 60일만 보면?", "60일"),
    "en": ("Only the last 60 days?", "60 days"),
    "ja": ("直近60日だけだと?", "60日"),
}


@IN_THREE
def test_a_length_of_days_a_refused_request_said_is_the_length_of_the_next(language):
    """It is said, as in this question's own words. It was read as a "recently" of no length, whose
    days are those of the answer before: November again, and nothing said."""
    words, length = LAST_SIXTY[language]
    sixty = {"relative": "last_n_days", "n": 60, "length": length}
    spec = _edited("period", period=None, period_relative=sixty)
    found, given = _answered(language, words, spec)
    assert (found.rows, len(given)) == ([["5"]], 1), found.message
    # Said by no one, it is no length, and the answer's days stand.
    assert _answered(language, None, spec)[0].rows == [["4"]]


WEIGHED = {
    "ko": "N1은 2, S1은 3, S2는 5를 곱하면?",
    "en": "With N1 times 2, S1 times 3 and S2 times 5?",
    "ja": "N1は2、S1は3、S2は5を掛けると?",
}


@IN_THREE
def test_the_numbers_a_refused_request_gave_its_values_are_the_person_s(language):
    """'With N1 times 2 ...', refused, then a question on: the next was refused too, as computed
    with numbers no question, reply or document gives."""
    numbers = [{"value": v, "number": n} for v, n in (("N1", 2), ("S1", 3), ("S2", 5))]
    weight = {"mapped": {"table": VISITS, "column": "ward", "numbers": numbers, "otherwise": None}}
    weighed = {"aggregation": "sum", "table": VISITS, "expression": weight, "label": "weighed"}
    spec = _edited("measures", measures=[weighed])
    found, given = _answered(language, WEIGHED[language], spec)
    assert (found.rows, len(given)) == ([["12"]], 1), found.message
    assert _answered(language, None, spec)[0].status != "answered"


# A document's word, what it means, and the word asked of with a limit of the person's own.
LONG = {
    "ko": ("긴 진료", "긴 진료는 30분을 넘은 진료이다.", "긴 진료를 40분 넘은 것으로 보면?"),
    "en": (
        "long visit",
        "A long visit is one over 30 minutes.",
        "If a long visit is over 40 minutes?",
    ),
    "ja": ("長い診療", "長い診療は30分を超えた診療である。", "長い診療を40分超とすると?"),
}


def _long_visits(language: str) -> KnowledgeSnapshot:
    """The clinic with its document's "long visit", in hand as it is for a request that says it."""
    word, meaning, _ = LONG[language]
    held = HeldDefinition(
        id=document_id("guide", word), term=word, words=meaning, whole=True, table=VISITS,
        kind="condition", condition=_of("minutes", ">", "30")[0],
    )  # fmt: skip
    read = DocumentDefinition(
        word=word, meaning=meaning, document_id="guide", document_name="guide.md",
        quotes=[meaning], read_as_words=True,
    )  # fmt: skip
    read.calculation = ReadCalculation(held=held.model_dump(mode="json"))
    clinic = CLINIC.model_copy()
    clinic._document_definitions = for_questions(clinic, [read])
    return clinic


@IN_THREE
def test_a_document_s_word_only_the_refused_request_said_is_no_part_of_another_question(language):
    """'Only the long visits?', refused, then a question that says nothing of them: its answer was
    said to lack the document's 30."""
    clinic = _long_visits(language)
    found, given = _answered(language, LONG[language][2], _edited(), clinic)
    assert (found.rows, len(given)) == ([["4"]], 1), given[1:]
    assert not [n.code for n in found.notes if n.code.startswith(("told.", "sent_back."))]


@IN_THREE
def test_a_limit_the_refused_request_set_is_kept_where_the_next_goes_on_from_it(language):
    """'If a long visit is over 40 minutes?', refused: its 40 is the person's, and no slip of the
    document's 30 that a writer is asked to put back."""
    clinic, used = _long_visits(language), [LONG[language][0]]
    spec = _edited("subject", filters=_of("minutes", ">", "40"), used_terms=used)
    found, given = _answered(language, LONG[language][2], spec, clinic)
    assert (found.rows, len(given)) == ([["1"]], 1), given[1:]


@pytest.mark.parametrize("reader", ["spec", "sql", "sparql", "review"])
def test_each_reader_is_given_the_answer_and_the_request_since(reader):
    since = UnansweredRequest("Only ward N1?", (("Which year?", "This one."),))
    with following(_shown("By ward?"), unanswered=since):
        given = payload(reader)
        assert list(given) == ["previous_answer", "previous_request"]
        assert given["previous_answer"]["question"] == "By ward?"
        assert given["previous_request"] == {
            "question": "Only ward N1?",
            "clarifications": [{"question": "Which year?", "reply": "This one."}],
            "rule": _NO_RESULT_SINCE,
        }
        # A value the question back offered is none the person said.
        assert payload(reader, for_literals=True)["previous_request"] == [
            "Only ward N1?",
            "This one.",
        ]
        # What a first request that failed is read on for, where nothing was shown.
        assert unanswered_question() == ""
    with following(_shown("By ward?")):
        assert list(payload(reader)) == ["previous_answer"]
    with following(None, unanswered=since):
        assert payload(reader)["previous_request"]["rule"] == _NO_RESULT
        assert list(payload(reader)) == ["previous_request"]
        assert unanswered_question() == "Only ward N1?"
    assert payload(reader) == {}


SUPPLIES = "clinic.supplies"
# What is asked now, what the refused request asked, and one that names nothing the clinic holds.
FOUND_BY = {
    "ko": ("진료 건수를 병동별 말고 전체로.", "산소를 쓴 것만 보면?", "내일은?"),
    "en": ("Visits in total, not by ward.", "Only the ones on oxygen?", "And tomorrow?"),
    "ja": ("診療件数を病棟別ではなく合計で。", "酸素を使った分だけだと?", "明日は?"),
}


@IN_THREE
def test_the_tables_of_a_refused_request_are_found_by_its_own_words(language):
    """No answer says which tables it reads: a model told to keep what it asked was sent none that
    holds it. They are added to the question's own, and a word that names none adds none."""
    asked, refused, nothing = FOUND_BY[language]

    def names(word: str, held: str) -> TermKnowledge:
        return TermKnowledge(
            term=word, meaning=word, refers=[TermRef(table=held)], source="approved",
            added_by="owner", added_at=datetime(2026, 11, 2, tzinfo=UTC),
        )  # fmt: skip

    letters = [column("note", "string", "attribute")]
    others = [table(f"clinic.log{i}", letters, label="log") for i in range(20)]
    clinic = snapshot(
        [
            *others,
            table(VISITS, CLINIC.tables[0].columns, label="진료 visits"),
            table(SUPPLIES, letters, label="산소 oxygen"),
        ],
        # Words of Japanese are found by the names the knowledge gives them.
        terms=[names("診療", VISITS), names("酸素", SUPPLIES)] if language == "ja" else [],
    )
    find = partial(link, asked, clinic, None, "m", most=1, pick=False)
    own = find()
    assert VISITS in own.tables and SUPPLIES not in own.tables
    both = find(since=[refused])
    assert both.tables == own.tables | {SUPPLIES}
    # What the prompt keeps of a table is chosen by the words of both.
    assert own.question == asked and both.question == f"{asked}\n{refused}"
    assert find(since=[nothing]).tables == own.tables
