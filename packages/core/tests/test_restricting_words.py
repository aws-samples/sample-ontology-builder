"""A word of the question narrowing which rows count, that nothing given defines, is asked
back, never guessed nor dropped (query/restricting_words.py). The writer records each such
word and what keeps its rows; the code holds the record to the query's conditions: a word
no condition reads, or one kept by a number nothing given writes, goes back to the writer
once, told to keep it by what is given or to ask it back; the second reading is taken as
written. A word the data plainly carries (a value its column holds, said by the question's
letters or its label) is never sent back. Synthetic catalogs; the models are fakes."""

import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_held_answer import NoModel
from test_query import SNAPSHOT, FakeModel, by_country, result_rows, told
from test_query_semantics import column, on_duck, snapshot, table
from test_sparql_loop import Model
from test_spec_edit import Edits

from core.analysis.athena import QueryResult
from core.knowledge.model import (
    DefinitionStructure,
    Filter,
    MetricKnowledge,
    TermKnowledge,
    TermRef,
    TextForm,
    ValueLabel,
)
from core.knowledge.rdf import column_property, table_class
from core.query.answer import answer
from core.query.counted_days import asked_on
from core.query.direct import WrittenSql, answer_directly
from core.query.path import Undefined
from core.query.previous_answer import PreviousAnswer, following
from core.query.restricting_words import (
    RESTRICTING_SAID,
    Restricting,
    sent_back,
    taken_out,
    term_applied,
    unkept,
)
from core.query.sparql import to_sparql
from core.query.spec import Condition, Measure, QuerySpec, RowsHaving, RowsIn
from core.query.spec_edit import SpecChange
from core.query.untold_values import (
    REST_KEPT,
    UNTOLD_SAID,
    given,
    kept_unwritten,
    sparql_conditions,
    spec_conditions,
    sql_conditions,
)

FLOWS = table(
    "dw.flows",
    [
        column("flow_id", "string", "identifier"),
        column(
            "level",
            "string",
            "code",
            values=["High", "Low"],
            value_labels={"High": ValueLabel(display="고압")},
        ),
        column("pressure", "double", "measure"),
    ],
    role="dimension",
)
KNOWN = snapshot([FLOWS])
ALL = 'SELECT flow_id AS "id" FROM dw.flows'


def _words(words: str, *by: str) -> Restricting:
    return Restricting(words=words, by=list(by))


def _term(term: str, meaning: str) -> TermKnowledge:
    return TermKnowledge(
        term=term, meaning=meaning, source="conversation:c", added_by="u",
        added_at=datetime.now(UTC),
    )  # fmt: skip


def _unkept(question, sql, *records, known=KNOWN):
    return unkept(known, given(known, question), records, sql_conditions(known, sql))


def test_a_word_no_condition_reads_is_unread_and_one_carried_by_a_column_is_kept():
    [lost] = _unkept("List the high-pressure flows", ALL, _words("high-pressure"))
    assert lost.why == "unread"
    # Recorded by a column the SQL never keeps rows by: unread too.
    assert _unkept("List the high-pressure flows", ALL, _words("high-pressure", "flows.level"))
    # The data plainly carries it: its column's value, said by the question's letters.
    high = f"{ALL} WHERE level = 'High'"
    assert _unkept("List the high level flows", high, _words("high level", "flows.level")) == []
    # A column named by its table and name, its bare name or its database's alike.
    for by in ("level", "dw.flows.level", "flows.level"):
        assert _unkept("List the high level flows", high, _words("high level", by)) == []


def test_a_cut_off_nothing_given_writes_is_guessed_and_one_a_definition_writes_is_kept():
    above = f"{ALL} WHERE pressure > 80"
    [guessed] = _unkept("List the high-pressure flows", above, _words("high-pressure", "pressure"))
    assert guessed.why == "guessed" and guessed.guessed == ("flows.pressure > 80",)
    # A person's answer (a term of the conversation) writes the number: kept.
    defined = KNOWN.model_copy(
        update={"terms": [_term("high-pressure", "a flow whose pressure is above 80")]}
    )
    record = _words("high-pressure", "pressure")
    assert _unkept("List the high-pressure flows", above, record, known=defined) == []
    # Carried by the term itself (its definition is given): kept, whatever it reads.
    by_term = _words("high-pressure", "high-pressure")
    assert _unkept("List the high-pressure flows", ALL, by_term, known=defined) == []
    # The question's own number is given.
    assert _unkept("flows above 80 in pressure", above, _words("above 80", "pressure")) == []


PEOPLE = table(
    "dw.people",
    [column("person_id", "string", "identifier"), column("joined_on", "date", "time")],
    role="dimension",
)


def _joined(words: str, *bounds: tuple[str, str | list[str]]) -> list:
    """What is told of people kept by these bounds of the day they joined, as `words` say."""
    known = snapshot([PEOPLE])
    held = [
        Condition(table="dw.people", column="joined_on", op=op, value=value) for op, value in bounds
    ]
    conditions = spec_conditions(known, QuerySpec(answerable=True, filters=held))
    assert conditions
    record = _words(words, "people.joined_on")
    return unkept(known, given(known, f"{words}: ?"), [record], conditions)


YEAR = ("2026년에 가입한", "joined in 2026", "2026年に入会した")
MONTH = ("2026년 3월에 가입한", "joined in March 2026", "2026年3月に入会した")
QUARTER = ("2026년 2분기에 가입한", "joined in Q2 2026", "2026年第2四半期に入会した")
SINCE = ("2025년 이후 가입한", "joined after 2025", "2025年より後に入会した")
FROM_DAY = ("2026년 3월 5일부터 가입한", "joined since March 5, 2026", "2026年3月5日から入会した")
FROM_SEPTEMBER = ("9월 1일부터 가입한", "joined since Sept 1", "9月1日から入会した")


@pytest.mark.parametrize("language", range(3), ids=("ko", "en", "ja"))
@pytest.mark.parametrize(
    ("said", "bounds"),
    [
        (YEAR, ((">=", "2026-01-01"), ("<", "2027-01-01"))),
        (YEAR, ((">", "2025-12-31"), ("<=", "2026-12-31"))),
        (YEAR, (("between", ["2026-01-01", "2026-12-31"]),)),
        (SINCE, ((">=", "2026-01-01"),)),
        (SINCE, ((">", "2025-12-31"),)),
        (QUARTER, ((">=", "2026-04-01"), ("<", "2026-07-01"))),
        (MONTH, ((">=", "2026-03-01"), ("<", "2026-04-01"))),
        (MONTH, ((">=", "2026-03-01"), ("<=", "2026-03-31"))),
        (FROM_DAY, ((">=", "2026-03-05"),)),
        (FROM_DAY, ((">", "2026-03-04"),)),
        (FROM_SEPTEMBER, ((">=", "2026-09-01"),)),
    ],
)
def test_a_day_the_words_say_by_the_calendar_is_no_guess(said, bounds, language):
    assert _joined(said[language], *bounds) == []


@pytest.mark.parametrize("language", range(3), ids=("ko", "en", "ja"))
@pytest.mark.parametrize(
    ("said", "bound"),
    [
        # A month of the year, a day of the month, another month, the month's own year.
        (YEAR, (">=", "2026-03-01")),
        (YEAR, ("<", "2026-07-01")),
        (MONTH, (">=", "2026-03-15")),
        (MONTH, (">=", "2026-05-01")),
        (MONTH, (">=", "2026-01-01")),
        (QUARTER, (">=", "2026-05-01")),
        # The first day of the year is no end of its rows.
        (YEAR, ("<=", "2026-01-01")),
        (("최근 가입한", "joined recently", "最近入会した"), (">=", "2026-01-01")),
    ],
)
def test_a_day_the_words_do_not_say_is_a_guess(said, bound, language):
    [guessed] = _joined(said[language], bound)
    assert guessed.why == "guessed"


FLOW_ROWS = {"dw.flows": [("f1", "High", 90.0), ("f2", "High", 70.0), ("f3", "Low", 20.0)]}
COUNTED = {"measures": [{"table": "dw.flows", "aggregation": "count", "label": "n"}]}
HIGH = {"table": "dw.flows", "column": "level", "op": "=", "value": "High"}


@pytest.mark.parametrize(
    ("question", "word"),
    [
        ("고압 조건은 빼고", "고압"),
        ("Without the condition of the High level", "High"),
        ("High の条件を外して", "High"),
    ],
)
def test_a_word_of_a_condition_taken_out_is_not_looked_for(question, word):
    record = {"words": word, "by": ["flows.level"]}
    before = QuerySpec.model_validate(
        COUNTED | {"answerable": True, "filters": [HIGH], "restricting": [record]}
    )
    after = COUNTED | {"answerable": True, "restricting": [record]}

    def followed(change: SpecChange):
        engine = Edits([(after, [change])])
        shown = PreviousAnswer(question="q", engine="queryspec", sql="SELECT 1", spec=before)
        with following(shown):
            found = answer(
                question,
                KNOWN,
                client=NoModel(),
                model_id="m",
                engine=engine,
                run_sql=on_duck(KNOWN, FLOW_ROWS),
                today=date(2026, 9, 24),
                check=False,
            )
        return found.status, found.rows, len(engine.asked)

    gone = SpecChange(part="subject", previous="level = High")
    assert followed(gone) == ("answered", [["3"]], 1)
    # Another in its place is a word to keep the rows by, and is sent back.
    assert followed(gone.model_copy(update={"now": "level = Low"}))[2] == 2


def test_only_the_words_of_what_is_taken_out_are_left_out():
    high, idle, low = _words("고압", "flows.level"), _words("쉬는"), _words("저압", "flows.level")
    records = [high, idle, low]
    # By the word itself, or by the column of a record carried from the answer before.
    assert taken_out(records, ["level = 고압"], []) == [idle, low]
    assert taken_out(records, ["level = High"], [high]) == [idle, low]
    assert taken_out(records, ["level = High"], []) == records
    assert taken_out(records, [], records) == records


def test_a_record_of_words_the_question_never_says_is_not_read():
    assert _unkept("List the flows", ALL, _words("risky")) == []


def test_sparql_words_are_held_to_its_filters_by_their_properties():
    level = column_property(KNOWN, "dw.flows", "level")
    pressure = column_property(KNOWN, "dw.flows", "pressure")
    rows = f"?r a <{table_class(KNOWN, 'dw.flows')}> ; <{level}> ?l ; <{pressure}> ?p ."
    guessed = f"SELECT ?r WHERE {{ {rows} FILTER(?p > 80) }}"
    found = unkept(
        KNOWN,
        given(KNOWN, "high-pressure flows"),
        [_words("high-pressure", f"<{pressure}>")],
        sparql_conditions(KNOWN, guessed),
    )
    assert [u.guessed for u in found] == [("flows.pressure > 80",)]
    kept = f'SELECT ?r WHERE {{ {rows} FILTER(?l = "High") }}'
    said = given(KNOWN, "high level flows")
    record = [_words("high level", str(level))]
    assert unkept(KNOWN, said, record, sparql_conditions(KNOWN, kept)) == []
    # Kept as well where only what is counted beside each row is: a FILTER of an OPTIONAL.
    of = f'?o <{pressure}> ?p ; <{level}> ?l . FILTER(?l = "High")'
    beside = f"SELECT ?p (COUNT(?o) AS ?n) WHERE {{ ?r <{pressure}> ?p OPTIONAL {{ {of} }} }}"
    beside += " GROUP BY ?p"
    assert unkept(KNOWN, said, record, sparql_conditions(KNOWN, beside)) == []


def _direct(monkeypatch, question, *written, known=KNOWN):
    writes = []

    def write(*args, **kwargs):
        writes.append(kwargs.get("failed"))
        return written[len(writes) - 1], {}

    monkeypatch.setattr("core.query.direct.write_sql", write)
    got = answer_directly(
        question,
        known,
        client=None,
        model_id="m",
        run_sql=lambda _base, _sql: QueryResult(["id"], [["f1"]], 1),
        today=date(2026, 7, 30),
    )
    return got, writes


def test_direct_sql_dropping_a_word_goes_back_once_and_asked_back_it_is_asked(monkeypatch):
    dropped = WrittenSql(answerable=True, restricting=[_words("high-pressure")], sql=ALL)
    asked = WrittenSql(
        answerable=False,
        reason="which flows are high-pressure is defined nowhere",
        undefined=[Undefined(term="high-pressure", question="Which flows are high-pressure?")],
    )
    got, writes = _direct(monkeypatch, "List the high-pressure flows", dropped, asked)
    assert got.status == "not_answerable" and got.undefined[0].term == "high-pressure"
    sent = writes[1][1]
    assert sent.startswith(RESTRICTING_SAID) and "'high-pressure'" in sent and "undefined" in sent


def test_direct_sql_guessing_a_value_goes_back_once_and_is_taken_as_written(monkeypatch):
    guessed = WrittenSql(
        answerable=True,
        restricting=[_words("intense", "flows.level")],
        sql=f"{ALL} WHERE level = 'High'",
    )
    got, writes = _direct(monkeypatch, "List the intense flows", guessed, guessed)
    assert got.status == "answered" and len(writes) == 2
    assert writes[1][1].startswith(UNTOLD_SAID) and "flows.level = 'High'" in writes[1][1]


def test_direct_sql_keeping_a_word_by_its_label_is_not_sent_back(monkeypatch):
    plain = WrittenSql(
        answerable=True,
        restricting=[_words("고압", "flows.level")],
        sql=f"{ALL} WHERE level = 'High'",
    )
    got, writes = _direct(monkeypatch, "고압 흐름 목록", plain)
    assert got.status == "answered" and writes == [None]


def test_sparql_dropping_a_word_goes_back_once_then_is_taken():
    rows = f"?r a <{table_class(KNOWN, 'dw.flows')}> ."
    every = f"SELECT ?r WHERE {{ {rows} }} LIMIT 5"
    record = [{"words": "risky", "by": []}]
    model = Model(
        {"answerable": True, "restricting": record, "sparql": every},
        {"answerable": True, "restricting": record, "sparql": every},
    )
    written, _ = to_sparql("the top risky flows", KNOWN, model, "m", date(2026, 7, 30))
    assert written.sparql == every and len(model.sent) == 2
    assert RESTRICTING_SAID in model.sent[1][-1]["content"][0]["text"]


def test_a_spec_dropping_a_word_is_sent_back_once_told_to_ask_it_with_clarify():
    dropped = by_country(restricting=[_words("고액")]).model_dump(mode="json")
    kept = by_country(
        restricting=[_words("신규", "dw.sales.user_type_cd")],
        filters=[Condition(table="dw.sales", column="user_type_cd", op="=", value="NEW")],
    ).model_dump(mode="json")
    model = FakeModel(dropped)
    result = answer(
        "고액 결제 국가별 매출",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=date(2026, 9, 24),
    )
    assert result.status == "answered" and len(model.calls) == 2
    assert "'고액'" in told(model.calls[1]) and "clarify" in told(model.calls[1])
    # It writes the whole of the query again, and is told what stays as it was.
    assert REST_KEPT in told(model.calls[1])
    # A code its dictionary names as the question does: read as written, once.
    model = FakeModel(kept)
    result = answer(
        "신규 유저 국가별 매출",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=date(2026, 9, 24),
    )
    assert result.status == "answered" and len(model.calls) == 1


def test_a_spec_sent_back_for_a_value_no_one_gave_is_told_what_stays_as_it_was():
    guessed = by_country(
        filters=[Condition(table="dw.sales", column="user_type_cd", op="=", value="NEW")]
    )
    model = FakeModel(guessed.model_dump(mode="json"))
    assert _spec_answer(model, "국가별 매출").status == "answered" and len(model.calls) == 2
    again = told(model.calls[1])
    assert UNTOLD_SAID in again and RESTRICTING_SAID not in again and REST_KEPT in again


def test_what_is_sent_back_names_each_word_and_why():
    said = sent_back(_unkept("high-pressure flows", f"{ALL} WHERE pressure > 80", _words(
        "high-pressure", "pressure"
    )))  # fmt: skip
    assert "'high-pressure'" in said and "flows.pressure > 80" in said


class _Readings:
    """A spec writer answering each reading in turn (the last again after)."""

    def __init__(self, *specs: dict):
        self.specs, self.calls = list(specs), []

    def converse(self, **request):
        self.calls.append(request)
        spec = self.specs[min(len(self.calls), len(self.specs)) - 1]
        return {
            "output": {"message": {"content": [{"toolUse": {"input": spec}}]}},
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }


def _spec_answer(model, question="고액 결제 국가별 매출"):
    return answer(
        question,
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=date(2026, 9, 24),
    )


def test_a_spec_sent_back_for_a_word_says_so_on_its_answer():
    dropped = by_country(restricting=[_words("고액")]).model_dump(mode="json")
    result = _spec_answer(_Readings(dropped))
    assert result.status == "answered"
    assert [(n.code, n.params) for n in result.notes if n.code.startswith("sent_back.")] == [
        ("sent_back.restricting_dropped", {"word": "고액"})
    ]


def test_a_spec_refusing_after_a_word_was_sent_back_asks_the_word():
    # Read again into a refusal asking nothing, no reason of its kind (BIRD-Interact s2d):
    # the word sent back is asked, not refused for.
    dropped = by_country(restricting=[_words("고액")]).model_dump(mode="json")
    refused = {"answerable": False, "reason": ""}
    result = _spec_answer(_Readings(dropped, refused))
    assert result.status == "needs_clarification", result.message
    assert result.clarification is not None and result.clarification.term == "고액"
    assert result.clarification.options == []
    assert "'고액'" in result.message
    # A refusal naming a value the catalog lacks is the answer, not a question back.
    absent = {**refused, "refused_for": "data", "lacks": ["dw.sales.premium_flag"]}
    result = _spec_answer(_Readings(dropped, absent))
    assert result.status == "not_answerable"


def test_direct_sql_sent_back_for_a_value_notes_its_column_and_value(monkeypatch):
    guessed = WrittenSql(
        answerable=True,
        restricting=[_words("intense", "flows.level")],
        sql=f"{ALL} WHERE level = 'High'",
    )
    got, _ = _direct(monkeypatch, "List the intense flows", guessed, guessed)
    sent = [n for n in got.notes if not isinstance(n, str)]
    assert [(n.code, n.params) for n in sent] == [
        ("sent_back.untold_value", {"column": "flows.level", "value": "High"})
    ]


def test_sparql_sent_back_for_a_word_carries_its_note():
    rows = f"?r a <{table_class(KNOWN, 'dw.flows')}> ."
    every = f"SELECT ?r WHERE {{ {rows} }} LIMIT 5"
    record = [{"words": "risky", "by": []}]
    model = Model(
        {"answerable": True, "restricting": record, "sparql": every},
        {"answerable": True, "restricting": record, "sparql": every},
    )
    written, _ = to_sparql("the top risky flows", KNOWN, model, "m", date(2026, 7, 30))
    assert [(n.code, n.params) for n in written._sent_back] == [
        ("sent_back.restricting_dropped", {"word": "risky"})
    ]
    assert "_sent_back" not in written.model_dump()


# ---- a word a spec says a term carries: held by what the spec keeps of the term

MEMBERS = table(
    "club.members",
    [
        column("member_id", "string", "identifier"),
        column("grade", "string", "code", values=["G1", "G2"]),
        column("seen_on", "date", "time"),
        column("spent", "double", "measure"),
    ],
    role="dimension",
)
VISITS = table(
    "club.visits",
    [
        column("member_id", "string", "identifier"),
        column("visited_on", "date", "time"),
        column("paid", "double", "measure"),
    ],
)
CLUB = snapshot([MEMBERS, VISITS])
TODAY = date(2026, 12, 23)


def _kept(column: str, op: str, value: str) -> dict:
    return {"filters": [Condition(table="club.members", column=column, op=op, value=value)]}


def _held(meaning: str, *refers: TermRef, spec: dict | None = None, **term) -> bool:
    """Whether a spec saying it used "regulars", defined so, holds anything of it."""
    known = CLUB.model_copy(
        update={
            "terms": [
                _term("regulars", meaning).model_copy(update={"refers": list(refers), **term})
            ]
        }
    )
    written = QuerySpec(answerable=True, used_terms=["regulars"], **(spec or {}))
    with asked_on(TODAY):
        return term_applied(known, written, spec_conditions(known, written), "Regulars ")


def test_a_term_named_and_nothing_of_it_kept_carries_no_word():
    week = "someone who came within the last 7 days"
    assert not _held(week)
    assert _held(week, spec=_kept("seen_on", ">=", "2026-12-16"))
    # A condition of something else is none of it, nor is a name the spec shows.
    assert not _held(week, spec=_kept("grade", "=", "G1"))
    shown = Measure(table="club.members", aggregation="count", label="came within 7 days")
    assert not _held(week, spec={"measures": [shown]})
    # Kept by the column it refers to, by a value of its own, or by what rows come to.
    seen = TermRef(table="club.members", column="seen_on")
    assert not _held("those we saw lately", seen)
    assert _held("those we saw lately", seen, spec=_kept("seen_on", ">=", "2026-12-01"))
    gold = TermRef(table="club.members", column="grade", values=["G2"])
    assert not _held("our best members", gold)
    assert _held("our best members", gold, spec=_kept("grade", "=", "G2"))
    spent = RowsHaving(aggregation="sum", column="paid", op=">=", value=500)
    paid = {"rows_in": [RowsIn(table="club.visits", having=spent)]}
    assert _held("members who paid 500 or more in all", spec=paid)
    assert not _held("members who paid 700 or more in all", spec=paid)


def test_a_term_saying_neither_a_column_nor_a_number_is_held_by_any_condition():
    assert not _held("members the club counts on")
    assert _held("members the club counts on", spec=_kept("grade", "=", "G1"))


def test_a_term_whose_rows_are_the_code_s_to_keep_carries_its_word():
    week = "someone who came within the last 7 days"
    # A table named alone, a filter kept by default, one the spec is written without.
    assert _held(week, TermRef(table="club.visits"))
    assert _held(week, default_filter=True)
    assert _held(week, spec={"excluded_terms": ["regulars"]})
    without = Measure(
        table="club.members", aggregation="count", label="Members", excluded_terms=["regulars"]
    )
    assert _held(week, spec={"measures": [without]})
    assert _held(week, structure=DefinitionStructure.model_construct())
    assert _held(week, held={"id": "h1"})
    # A metric keeps its own conditions: no term goes by its name.
    assert term_applied(CLUB, QuerySpec(answerable=True), [], "club.members.regulars")


def _asked_of(known, question: str, *specs: QuerySpec):
    model = _Readings(*(s.model_dump(mode="json") for s in specs))
    found = answer(
        question,
        known,
        client=model,
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=TODAY,
    )
    return found, model


def _members(*filters: Condition, **extra) -> QuerySpec:
    counted = Measure(table="club.members", aggregation="count", label="Members")
    return QuerySpec(answerable=True, measures=[counted], filters=list(filters), **extra)


def test_a_spec_naming_a_term_and_keeping_every_row_is_sent_back_once():
    week = _term("regulars", "someone who came within the last 7 days")
    known = CLUB.model_copy(update={"terms": [week]})
    says = {"restricting": [_words("regulars", "regulars")], "used_terms": ["regulars"]}
    since = Condition(table="club.members", column="seen_on", op=">=", value="2026-12-16")
    found, model = _asked_of(known, "How many regulars?", _members(**says), _members(since, **says))
    assert found.status == "answered" and len(model.calls) == 2
    assert "2026-12-16" in found.sql and RESTRICTING_SAID in told(model.calls[1])
    # Its rows kept, it is answered as first written.
    found, model = _asked_of(known, "How many regulars?", _members(since, **says))
    assert found.status == "answered" and len(model.calls) == 1
    # Written so again, it is taken: sent back once, and said.
    found, model = _asked_of(known, "How many regulars?", _members(**says))
    assert found.status == "answered" and len(model.calls) == 2
    assert [n.code for n in found.notes if n.code.startswith("sent_back.")] == [
        "sent_back.restricting_dropped"
    ]


def test_a_word_kept_by_what_a_subject_s_rows_come_to_is_not_sent_back():
    known = CLUB.model_copy(
        update={"terms": [_term("big spenders", "members who paid 500 or more in all")]}
    )
    spent = RowsHaving(aggregation="sum", column="paid", op=">=", value=500)
    kept = {
        "rows_in": [RowsIn(table="club.visits", having=spent, within="ever")],
        "restricting": [_words("big spenders", "club.visits.paid")],
    }
    spec = _members(**kept)
    said = given(known, "How many big spenders?")
    assert unkept(known, said, spec.restricting, spec_conditions(known, spec), []) == []
    # A sum no one said is the writer's guess, as a column's own cut-off is.
    said = given(CLUB, "How many big spenders?")
    [guess] = unkept(CLUB, said, spec.restricting, spec_conditions(CLUB, spec), [])
    assert guess.why == "guessed" and guess.guessed == ("visits.paid >= 500",)


def test_a_term_or_a_metric_a_measure_uses_carries_its_word():
    # The term one measure is narrowed by, named on the measure alone.
    known = CLUB.model_copy(
        update={"terms": [_term("regulars", "someone who came within the last 7 days")]}
    )
    since = Condition(table="club.members", column="seen_on", op=">=", value="2026-12-16")
    counted = Measure(
        table="club.members",
        aggregation="count",
        label="Regulars",
        filters=[since],
        used_terms=["regulars"],
    )
    spec = QuerySpec(
        answerable=True, measures=[counted], restricting=[_words("regulars", "regulars")]
    )
    found, model = _asked_of(known, "How many regulars?", spec)
    assert found.status == "answered" and len(model.calls) == 1
    metric = MetricKnowledge(
        id="club.members.regulars",
        name="regulars",
        label="Regulars",
        description="Members who came lately",
        table="club.members",
        aggregation="count",
        target_column=None,
        time_column=None,
    )
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric=metric.id, label="Regulars")],
        restricting=[_words("regulars", metric.id)],
    )
    found, model = _asked_of(
        CLUB.model_copy(update={"metrics": [metric]}), "How many regulars?", spec
    )
    assert found.status == "answered" and len(model.calls) == 1


MARCH = {"start": "2026-03-01", "end": "2026-03-31", "quote": "March 2026"}
MARCH_ON = {"table": "club.members", "column": "seen_on"}


def _metric(name: str = "members", time: str | None = None, *kept: Filter, **extra):
    return MetricKnowledge(
        id=f"club.members.{name}",
        name=name,
        label=extra.pop("label", name),
        table="club.members",
        aggregation="count",
        target_column=None,
        time_column=time,
        filters=list(kept),
        **extra,
    )


def _in_march(*by: str, column: str | None = "seen_on", metric=None, **fields) -> QuerySpec:
    """The members of March, whom the question says were "seen", recorded by these columns."""
    on = {} if column is None else {"column": {"table": "club.members", "column": column}}
    counted = {"table": "club.members", "aggregation": "count"}
    return QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [
                {"label": "Members"} | (counted if metric is None else {"metric": metric})
            ],
            "period": MARCH | on,
            "restricting": [_words("seen", *by)],
            **fields,
        }
    )


SEEN = "How many members were seen in March 2026?"


def test_a_word_recorded_by_the_period_s_column_alone_is_kept_by_the_period():
    """ "The members seen in March" are kept by March, on the day each was seen."""
    found, model = _asked_of(CLUB, SEEN, _in_march("club.members.seen_on"))
    assert found.status == "answered" and len(model.calls) == 1
    # The metric's own date, where the period names none.
    known = CLUB.model_copy(update={"metrics": [_metric(time="seen_on")]})
    by_metric = _in_march("club.members.seen_on", column=None, metric="club.members.members")
    found, model = _asked_of(known, SEEN, by_metric)
    assert found.status == "answered" and len(model.calls) == 1
    # Said of a month without its year.
    march = {"relative": "named", "month": 3, "column": MARCH_ON}
    in_a_month = _in_march("club.members.seen_on", period=None, period_relative=march)
    found, model = _asked_of(CLUB, "How many members were seen in March?", in_a_month)
    assert len(model.calls) == 1 and found.spec.period.column.column == "seen_on"


def test_the_period_and_the_metrics_of_an_inner_question_keep_its_rows():
    regular = _metric("regulars", None, Filter(column="grade", op="=", value="G1"))
    known = CLUB.model_copy(update={"metrics": [regular]})
    each = {"table": "club.members", "column": "member_id", "label": "Member"}
    inner = {
        "measures": [{"metric": regular.id, "label": "Regulars"}],
        "dimensions": [each],
        "period": MARCH | {"column": MARCH_ON},
    }
    counted = {"table": "over", "aggregation": "count", "label": "Members"}
    spec = QuerySpec.model_validate({"answerable": True, "over": inner, "measures": [counted]})
    kept = [(c.name, k.op, k.period) for k in kept_unwritten(known, spec) for _, c in k.columns]
    assert kept == [("seen_on", "BETWEEN", True), ("grade", "=", False)]


@pytest.mark.parametrize(
    "by, fields",
    [
        # By another column too, the word says more of the day than that it is in the period.
        (("club.members.seen_on", "club.members.grade"), {}),
        # By another column alone, or by none.
        (("club.members.grade",), {}),
        ((), {}),
        # No period: every member, seen or not.
        (("club.members.seen_on",), {"period": None}),
    ],
)
def test_a_word_the_period_does_not_say_is_sent_back(by, fields):
    _, model = _asked_of(CLUB, SEEN, _in_march(*by, **fields))
    assert len(model.calls) == 2 and RESTRICTING_SAID in told(model.calls[1])


def _by_grade(**named) -> list:
    """What is told of "how many regulars" counted by a metric that keeps the members of a grade."""
    kept = Filter(column="grade", op=named.pop("op", "="), value=named.pop("value", "G1"))
    club = named.pop("club", CLUB)
    known = club.model_copy(update={"metrics": [_metric("m", None, kept, **named)]})
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="club.members.m", label="Regulars")],
        restricting=[_words("regulars", "club.members.grade")],
    )
    kept_by = [*spec_conditions(known, spec), *kept_unwritten(known, spec)]
    asked = given(known, "How many regulars are there?")
    return [u.why for u in unkept(known, asked, spec.restricting, kept_by, [])]


def test_a_word_is_kept_by_the_condition_of_the_metric_that_goes_by_it():
    assert _by_grade(label="Number of regulars") == []
    assert _by_grade(label="Count", synonyms=["regulars"]) == []
    forms = {"ko": TextForm(label="단골 수", synonyms=["regulars 수"], origin="edited", basis="b")}
    assert _by_grade(label="Count", i18n=forms) == []
    # By its value said beside the word, and by there being one.
    assert _by_grade(label="Number of regulars (G1)") == []
    assert _by_grade(label="Number of regulars", op="is not null", value="") == []
    # That it keeps a grade says nothing of the word where it is called something else.
    assert _by_grade(label="Number of members") == ["unread"]
    # What it is called names more than what it keeps, or it keeps the others: not told which.
    assert _by_grade(label="Share of regulars, G2 to all") == ["unread"]
    guests = MEMBERS.columns[1].model_copy(
        update={"value_labels": {"G2": ValueLabel(display="guest")}}
    )
    club = snapshot(
        [MEMBERS.model_copy(update={"columns": [guests, *MEMBERS.columns[2:]]}), VISITS]
    )
    assert _by_grade(label="Number of regulars", club=club) == []
    assert _by_grade(label="Number of regulars (no guest)", club=club) == ["unread"]
    for op, value in (("!=", "G1"), ("is null", ""), ("in", ["G1", "G2"])):
        assert _by_grade(label="Number of regulars", op=op, value=value) == ["unread"]


def test_a_word_kept_by_the_metric_s_own_condition_is_not_sent_back():
    regular = _metric("regulars", None, Filter(column="grade", op="=", value="G1"))
    known = CLUB.model_copy(update={"metrics": [regular]})
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric=regular.id, label="Regulars")],
        restricting=[_words("regulars", "club.members.grade")],
    )
    found, model = _asked_of(known, "How many regulars are there?", spec)
    assert found.status == "answered" and len(model.calls) == 1


def test_a_word_of_a_score_that_is_never_under_0_is_not_kept_by_a_guess():
    """The floor of the score's own formula is compared with 0 in it: no cut-off anyone chose
    for the word its writer recorded by the column (2026-12-27). A cut-off is one still."""
    from core.query.spec import Expression

    def score(floor: float) -> QuerySpec:
        pressure = {"column": {"table": "dw.flows", "column": "pressure"}}
        left = {"op": "-", "left": {"number": 100}, "right": pressure}
        under = {"compared": {"expression": left, "op": "<", "value": floor}}
        case = {"branches": [{"when": under, "then": {"number": 0}}], "otherwise": left}
        measure = Measure(
            table="dw.flows",
            aggregation="avg",
            expression=Expression.model_validate({"case": case}),
            label="Score",
        )
        return QuerySpec(answerable=True, measures=[measure])

    question = "The average flow grade"
    for floor, found in ((0, []), (40, ["flows.pressure < 40"])):
        kept = spec_conditions(KNOWN, score(floor))
        lost = unkept(KNOWN, given(KNOWN, question), [_words("flow grade", "pressure")], kept)
        assert [g for u in lost for g in u.guessed] == found
