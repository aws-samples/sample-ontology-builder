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

sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT, FakeModel, by_country, result_rows, told
from test_query_semantics import column, snapshot, table
from test_sparql_loop import Model

from core.analysis.athena import QueryResult
from core.knowledge.model import TermKnowledge, ValueLabel
from core.knowledge.rdf import column_property, table_class
from core.query.answer import answer
from core.query.direct import WrittenSql, answer_directly
from core.query.path import Undefined
from core.query.restricting_words import RESTRICTING_SAID, Restricting, sent_back, unkept
from core.query.sparql import to_sparql
from core.query.spec import Condition
from core.query.untold_values import UNTOLD_SAID, given, sparql_conditions, sql_conditions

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
