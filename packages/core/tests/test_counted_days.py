"""A length of time someone said ("logged in within the last 7 days") is held by the day a query
keeps rows from, counted from the day asked (query/counted_days.py): the first right reading is
answered as it is, and nothing is said of a number left out. A day no definition says is still
the writer's own. Synthetic catalogs; the models are fakes."""

import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel, result_rows, told
from test_query_semantics import column, snapshot, table

from core.knowledge.model import MetricKnowledge, TermKnowledge, TextForm
from core.query.answer import answer
from core.query.condition_coverage import dropped
from core.query.counted_days import asked_on, counted, day_written, days_kept_by, ends_now
from core.query.restricting_words import RESTRICTING_SAID
from core.query.spec import Condition, Dimension, Measure, QuerySpec, Stated
from core.query.told_parts import Told, ToldPart, said, spec_unheld, told_with, unheld

TODAY = date(2026, 12, 23)
MEMBERS = table(
    "club.members",
    [
        column("member_id", "string", "identifier"),
        column("city", "string", "dimension"),
        column("seen_on", "date", "time"),
        column("joined_on", "date", "time"),
        column("visits", "bigint", "measure"),
    ],
    role="dimension",
    rows=900,
)
CLUB = snapshot([MEMBERS])
WITHIN_7 = "Someone who came within the last 7 days"


def _seen(op: str, value: str | list[str]) -> Condition:
    return Condition(table="club.members", column="seen_on", op=op, value=value)


def _count(*filters: Condition, **extra) -> QuerySpec:
    return QuerySpec(
        answerable=True,
        measures=[Measure(table="club.members", aggregation="count", label="Members")],
        dimensions=[Dimension(table="club.members", column="city", label="City")],
        filters=list(filters),
        **extra,
    )


def _asked(question: str, spec: QuerySpec, known=CLUB, **options):
    model = FakeModel(spec.model_dump(mode="json"))
    found = answer(
        question,
        known,
        client=model,
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=TODAY,
        **options,
    )
    assert found.status == "answered", found.message
    return found, model


def _codes(found) -> list[str]:
    return [n.code for n in found.notes if n.code.startswith(("sent_back.", "told.", "answer.re"))]


@pytest.mark.parametrize(
    ("day", "n"),
    [
        (date(2026, 12, 16), 7),
        (date(2026, 12, 17), 7),  # the day asked counted in
        (date(2026, 12, 15), 7),  # left out: later than it
        (date(2026, 12, 9), 2),  # weeks
        (date(2026, 9, 23), 3),  # months
        (date(2026, 9, 24), 90),
        (date(2024, 12, 23), 2),  # years
        (date(2026, 12, 21), 48),  # hours
        (date(2027, 1, 22), 30),  # ahead: a contract ending within 30 days
        (date(2027, 3, 23), 3),
    ],
)
def test_a_day_is_counted_by_the_length_it_is_as_far_as(day, n):
    assert counted(day, TODAY, n)


@pytest.mark.parametrize(
    ("day", "n"),
    [
        (date(2026, 12, 13), 7),
        (date(2026, 11, 23), 7),
        (date(2026, 9, 24), 60),
        (date(2026, 12, 16), 0.5),
        (date(2026, 12, 23), 0),
        (date(2026, 12, 16), 20261216),
    ],
)
def test_a_day_no_unit_of_time_puts_that_far_is_not(day, n):
    assert not counted(day, TODAY, n)


def test_a_month_s_last_day_is_counted_to_a_month_s_last_and_to_its_own_day():
    asked = date(2026, 2, 28)
    assert counted(date(2026, 1, 31), asked, 1) and counted(date(2026, 1, 28), asked, 1)
    assert not counted(date(2026, 1, 24), asked, 1)
    # A length no calendar reaches is no day's, and says so rather than failing.
    assert not counted(date(2026, 1, 1), asked, 3660)


def test_a_value_is_a_day_however_a_column_keeps_it():
    assert day_written("2026-12-16") == day_written("20261216") == date(2026, 12, 16)
    assert day_written("2026-12-16 09:00:00") == date(2026, 12, 16)
    assert day_written("2026121") is day_written("7") is day_written("Seoul") is None


def test_the_day_asked_ends_the_rows_and_never_starts_them():
    with asked_on(TODAY):
        assert ends_now("<=", TODAY) and ends_now("<", date(2026, 12, 24))
        assert not ends_now(">=", TODAY) and not ends_now("<", date(2026, 12, 22))
    assert not ends_now("<=", TODAY)  # no one said which day it is asked on


def test_a_reply_s_length_written_as_its_day_is_answered_as_read():
    replied = [{"term": "regulars", "meaning": WITHIN_7}]
    from_day = _count(
        _seen(">=", "2026-12-16"),
        restricting=[{"words": "regulars", "by": ["club.members.seen_on"]}],
    )
    found, model = _asked("How many regulars by city?", from_day, answered=replied)
    assert len(model.calls) == 1 and _codes(found) == []
    # As a range to the day asked, or to the day after it left out, alike.
    for op, value in (("between", ["2026-12-16", "2026-12-23"]), (">=", "2026-12-17")):
        ranged = from_day.model_copy(
            update={"filters": [_seen(op, value), _seen("<", "2026-12-24")]}
        )
        found, model = _asked("How many regulars by city?", ranged, answered=replied)
        assert len(model.calls) == 1 and _codes(found) == []


def test_a_reply_s_length_no_day_of_the_query_holds_is_sent_back_still():
    replied = [{"term": "regulars", "meaning": WITHIN_7}]
    other = _count(
        _seen(">=", "2026-11-19"),
        restricting=[{"words": "regulars", "by": ["club.members.seen_on"]}],
    )
    found, model = _asked("How many regulars by city?", other, answered=replied)
    assert len(model.calls) == 2
    assert "7" in told(model.calls[1]) and RESTRICTING_SAID in told(model.calls[1])
    assert "told.number_unheld" in _codes(found)


def _term(name: str, meaning: str, **extra) -> TermKnowledge:
    return TermKnowledge(
        term=name, meaning=meaning, source="term", added_by="u", added_at=datetime.now(UTC), **extra
    )


@pytest.mark.parametrize(
    ("known", "question", "words"),
    [
        # A term people approved, by its own name, a synonym, or its name in another language
        # than the question's.
        (
            {"terms": [_term("regular member", WITHIN_7)]},
            "How many regular members by city?",
            "regular",
        ),
        (
            {"terms": [_term("frequent visitor", WITHIN_7, synonyms=["regulars"])]},
            "How many regulars by city?",
            "regulars",
        ),
        (
            {
                "terms": [
                    _term(
                        "단골",
                        "최근 7일 안에 방문한 회원",
                        i18n={"en": TextForm(label="regulars", origin="generated", basis="b")},
                    )
                ]
            },
            "도시별 regulars 회원 수는?",
            "regulars",
        ),
        # A metric whose description defines the word.
        (
            {
                "metrics": [
                    MetricKnowledge(
                        id="club.members.regulars",
                        name="regular_members",
                        label="Regular members",
                        description="Members who came within the last 7 days",
                        table="club.members",
                        aggregation="count",
                        target_column=None,
                        time_column=None,
                    )
                ]
            },
            "How many regular members by city?",
            "regular",
        ),
        # The question's own words, recorded with their number.
        ({}, "Members who came within the last 7 days, by city", "came within the last 7 days"),
    ],
)
def test_a_day_a_known_definition_counts_is_no_guess_of_the_writer_s(known, question, words):
    # 2026-12-17: neither the 16 nor the 17 is written anywhere the writer was given.
    spec = _count(
        _seen(">=", "2026-12-17"),
        restricting=[{"words": words, "by": ["club.members.seen_on"]}],
    )
    found, model = _asked(question, spec, CLUB.model_copy(update=known))
    assert len(model.calls) == 1 and _codes(found) == []


def test_a_day_no_definition_of_the_word_says_is_the_writer_s_own():
    # Another word's definition is none of this one's.
    known = CLUB.model_copy(update={"terms": [_term("newcomer", WITHIN_7)]})
    spec = _count(
        _seen(">=", "2026-12-17"),
        restricting=[{"words": "regulars", "by": ["club.members.seen_on"]}],
    )
    for catalog in (CLUB, known):
        found, model = _asked("How many regulars by city?", spec, catalog)
        assert len(model.calls) == 2 and RESTRICTING_SAID in told(model.calls[1])
        assert _codes(found) == ["answer.retried_sent_back", "sent_back.restricting_guessed"]


def test_when_a_term_was_added_says_no_day_of_a_query():
    # The minute, or the day itself, a term nothing asks for was added is no number given.
    spec = _count(
        _seen(">=", "2026-12-17"),
        restricting=[{"words": "regulars", "by": ["club.members.seen_on"]}],
    )
    for at in (datetime(2026, 12, 23, 5, 17, tzinfo=UTC), datetime(2026, 12, 17, tzinfo=UTC)):
        term = _term("newcomer", WITHIN_7).model_copy(
            update={"added_at": at, "source": "conversation:2026-12-17", "added_by": "u17"}
        )
        found, model = _asked(
            "How many regulars by city?", spec, CLUB.model_copy(update={"terms": [term]})
        )
        assert len(model.calls) == 2 and RESTRICTING_SAID in told(model.calls[1])
        assert _codes(found) == ["answer.retried_sent_back", "sent_back.restricting_guessed"]


def _since(value: float | None = 90, quote: str = "absent for 90 days or more") -> Stated:
    return Stated(kind="number", quote=quote, value=value)


def test_a_length_the_question_states_is_held_by_the_day_it_is_counted_to():
    question = "How many members were absent for 90 days or more, by city?"
    spec = _count(_seen("<", "2026-09-24"), stated=[_since()])
    found, model = _asked(question, spec)
    assert len(model.calls) == 1 and _codes(found) == []
    with asked_on(TODAY):
        assert dropped(question, spec) == []
        # A condition of another day, or none at all, holds it no more than it did.
        for filters in ([_seen("<", "2026-10-24")], []):
            assert dropped(question, spec.model_copy(update={"filters": filters})) == [
                "absent for 90 days or more"
            ]
    # Not told the day it is asked on, a day says no length.
    assert dropped(question, spec) == ["absent for 90 days or more"]


def test_a_number_said_of_two_things_is_not_held_by_a_day_alone():
    question = "Members absent for 90 days or more with 90 visits or more, by city"
    both = [_since(), _since(quote="90 visits or more")]
    spec = _count(_seen("<", "2026-09-24"), stated=both)
    with asked_on(TODAY):
        assert dropped(question, spec) == [s.quote for s in both]
        visits = Condition(table="club.members", column="visits", op=">=", value="90")
        assert dropped(question, _count(*spec.filters, visits, stated=both)) == []
        words = "Came within the last 90 days, 90 times or more"
        with told_with([{"term": "regulars", "meaning": words}], ["Regulars by city"]):
            assert [u.missing for u in spec_unheld(CLUB, _count(_seen(">=", "2026-09-24")))] == [
                "90"
            ]
            assert spec_unheld(CLUB, _count(_seen(">=", "2026-09-24"), visits)) == []


def test_a_number_the_person_s_question_says_too_is_not_held_by_a_day():
    # The day may be the question's own period's, the definition's condition left out.
    with (
        asked_on(TODAY),
        told_with([{"term": "regulars", "meaning": WITHIN_7}], ["Regulars of the last 7 days"]),
    ):
        assert [u.missing for u in spec_unheld(CLUB, _count(_seen(">=", "2026-12-16")))] == ["7"]


REGULARS = Told("regulars", WITHIN_7)
FROM = (
    "SELECT city, MAX(seen_on) AS seen, SUM(visits) AS n FROM club.members "
    "WHERE {} >= {} GROUP BY city"
)
SEEN_7 = FROM.format("seen_on", "DATE '2026-12-16'")


def _part(quote: str = "came within the last 7 days", **extra) -> ToldPart:
    return ToldPart(quote=quote, applied=True, **{"columns": ["club.members.seen_on"], **extra})


def _left_out(sql: str, *parts: ToldPart, told: Told = REGULARS, **extra) -> list[str]:
    return [u.missing for u in unheld([told], parts, sql, CLUB, **extra)]


@pytest.mark.parametrize(
    "bound",
    [
        "DATE '2026-12-16'",
        "TIMESTAMP '2026-12-16 00:00:00'",
        "CAST('2026-12-16' AS DATE)",
        "CAST(date_parse('20261216', '%Y%m%d') AS DATE)",
        "20261216",
        "date_add('day', -7, DATE '2026-12-23')",
    ],
)
def test_a_part_s_length_is_held_by_the_day_its_column_is_compared_with(bound):
    sql = FROM.format("seen_on", bound)
    with asked_on(TODAY):
        assert _left_out(sql, _part()) == _left_out(sql, _part(values=["7"])) == []
        assert _left_out(sql, _part(columns=[])) == []
        # Of a spec's SQL, whose writer lists no parts: by the days of its conditions.
        assert _left_out(sql, days={date(2026, 12, 16)}) == []


def test_a_day_of_another_column_leaves_a_definition_s_length_out():
    # The question's own period may begin as many days back as the definition says ("sales of
    # the past week to regulars"): its day is none of the part's column's.
    period = FROM.format("joined_on", "DATE '2026-12-16'")
    with asked_on(TODAY):
        assert _left_out(period, _part(values=["7"])) == ["7"]
        assert _left_out(period) == _left_out(SEEN_7) == ["7"]  # no part of it listed
        assert _left_out(FROM.format("seen_on", "DATE '2026-11-19'"), _part()) == ["7"]
        # A day another query inside a comparison reads is that query's.
        inner = "(SELECT MAX(seen_on) FROM club.members WHERE joined_on > DATE '2026-12-16')"
        assert _left_out(FROM.format("seen_on", inner), _part()) == ["7"]
    assert _left_out(SEEN_7, _part()) == ["7"]  # no one said which day it is asked on


def test_a_part_s_own_column_tells_a_length_from_a_count_of_the_same_number():
    words = "Came within the last 90 days, 90 times or more"
    told, sql = Told("regulars", words), FROM.format("seen_on", "DATE '2026-09-24'")
    parts = [
        _part("within the last 90 days"),
        _part("90 times or more", columns=["club.members.visits"]),
    ]
    with asked_on(TODAY):
        assert _left_out(sql, *parts, told=told) == ["90"]
        assert _left_out(f"{sql} HAVING SUM(visits) >= 90", *parts, told=told) == []
        # A part naming no column cannot tell which of the two its day is.
        assert _left_out(sql, _part("within the last 90 days", columns=[]), told=told) == ["90"]


def test_an_assumption_agreed_to_is_said_of_the_day_it_is_counted_to():
    agreed = {
        "term": "regulars",
        "meaning": "Yes",
        "assumption": "Members who came within the last 7 days",
    }
    spec, later = _count(_seen(">=", "2026-12-16")), _count(_seen(">=", "2026-11-19"))
    with asked_on(TODAY), told_with([agreed], ["Regulars by city"]):
        assert [n.code for n in said(CLUB, SEEN_7, [_part()])] == ["told.assumed"]
        assert [n.code for n in said(CLUB, SEEN_7, spec=spec)] == ["told.assumed"]
        assert "told.assumed" not in [n.code for n in said(CLUB, SEEN_7, spec=later)]


def test_the_days_of_a_spec_are_its_conditions_and_not_its_period_s():
    spec = _count(
        _seen("between", ["2026-12-01", "20261216"]),
        Condition(table="club.members", column="visits", op=">=", value="7"),
        period={"start": "2026-01-01", "end": "2026-01-31", "quote": "January 2026"},
    )
    assert days_kept_by(spec) == {date(2026, 12, 1), date(2026, 12, 16)}
    assert json.dumps(spec.model_dump(mode="json"))
