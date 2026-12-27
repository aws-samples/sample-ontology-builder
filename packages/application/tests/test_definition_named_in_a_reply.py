"""A reply to what a question asked back may answer with a name the documents or the knowledge
define ("by the Order Book Imbalance Ratio"): it is read with that definition as a question
saying the name is (definition_choice.said_in_replies, linking.link `replies`), though the
question it answers says none of it. The person's own words are what names it, never a
model's reading of them. Synthetic catalog and conversation only."""

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from application.questions.conversation_state import with_documents
from application.questions.question_runner import _own_words
from application.questions.question_store import TermAnswer, update
from core.analysis.athena import QueryResult
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.knowledge.model import MetricKnowledge, TermKnowledge, TextForm
from core.query.answer import Answer, answer
from core.query.definition_choice import used_definition_notes
from core.query.document_held import document_id
from core.query.held import held_in
from core.query.spec import Clarification, QuerySpec
from core.query.told_parts import beside

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
sys.path.insert(0, str(Path(__file__).parent))
from test_follow_up_document_definition import CATALOG, ID, RATIO, WORD, by_market, known
from test_held_answer import NoModel, Writes
from test_query_semantics import TODAY, on_duck
from test_spend_on_any_exit import world

ASKED = "Which market is the most lopsided?"
REPLY = f"by the {WORD}"
SPEC = QuerySpec.model_validate(by_market())
# A spec that reads none of it: the figure is the bid depth.
PLAIN = by_market()
PLAIN["measures"] = [
    {
        "table": "c.books",
        "aggregation": "avg",
        "expression": {"column": {"table": "c.books", "column": "biddepth"}},
        "label": "depth",
    }
]


def _defined(word: str, meaning: str) -> TermKnowledge:
    return TermKnowledge(
        term=word,
        meaning=meaning,
        source="conversation",
        added_by="reader",
        added_at=datetime(2026, 12, 27, tzinfo=UTC),
    )


def test_a_definition_the_reply_names_is_the_question_s_and_none_it_does_not():
    assert ID not in held_in(with_documents(known(), ASKED))
    assert with_documents(known(), ASKED, replies=["by bid depth"]).terms == []
    read = with_documents(known(), ASKED, replies=["the largest one", REPLY])
    [term] = read.terms
    assert term.term == WORD and "bid depth less the ask depth" in term.meaning
    # Computed by id, as one the question says is.
    assert list(held_in(read)) == [ID]
    assert held_in(read) == held_in(with_documents(known(), f"Average {WORD} by market?"))


def test_one_the_question_says_too_is_read_once():
    asked = f"Average {WORD} by market?"
    alone = with_documents(known(), asked)
    both = with_documents(known(), asked, replies=[REPLY, REPLY])
    assert [t.term for t in both.terms] == [WORD]
    assert [t.meaning for t in both.terms] == [t.meaning for t in alone.terms]


def test_a_word_the_person_defined_themselves_stays_theirs():
    mine = _defined(WORD, "the bid depth alone")
    view = known().model_copy(update={"terms": [mine]})
    view._document_definitions = known()._document_definitions
    read = with_documents(view, ASKED, replies=[REPLY])
    assert read.terms == [mine] and not held_in(read)


def test_a_word_two_documents_define_otherwise_is_read_with_neither():
    other = RATIO.model_copy(
        update={
            "document_id": "kb-2",
            "candidate_id": "c9",
            "meaning": f"{WORD} is the ask depth over the bid depth.",
            "formula": f"{WORD} = askdepth / biddepth",
        }
    )
    read = with_documents(known(RATIO, other), ASKED, replies=[REPLY])
    assert read.terms == [] and not held_in(read)


def test_a_condition_the_reply_names_is_read_onto_the_catalog():
    deep = DocumentDefinition(
        word="Deep Book",
        meaning="A book whose bid depth is over 100.",
        document_id="kb",
        document_name="crypto.txt",
        candidate_id="c6",
        usable=True,
        structure={
            "mapped": True,
            "table": "c.books",
            "conditions": [{"table": "c.books", "column": "biddepth", "op": ">", "value": "100"}],
        },
    )
    view = CATALOG.model_copy()
    view._document_definitions = [deep]
    [term] = with_documents(view, ASKED, replies=["deep books only"]).terms
    assert term.term == "Deep Book" and term.refers[0].column == "biddepth"
    assert term.meaning == with_documents(view, "How many deep books?").terms[0].meaning


def test_a_list_of_figures_the_reply_names_is_each_figure_it_lists():
    listing = DocumentDefinition(
        word="Core Figures",
        meaning="The figures the desk reports.",
        document_id="kb",
        document_name="crypto.txt",
        candidate_id="c5",
        usable=True,
        members=[{"word": "Depth", "metric": "c.books.depth"}],
    )
    depth = MetricKnowledge(
        id="c.books.depth",
        table="c.books",
        name="depth",
        label="Bid depth",
        synonyms=[],
        aggregation="sum",
        target_column="biddepth",
        time_column=None,
    )
    view = CATALOG.model_copy(update={"metrics": [depth]})
    view._document_definitions = [listing]
    [term] = with_documents(view, ASKED, replies=["the core figures, please"]).terms
    assert term.term == "Core Figures" and "Depth = 지표 c.books.depth" in term.meaning
    assert term.meaning == with_documents(view, "Show the core figures").terms[0].meaning


@pytest.mark.parametrize(
    ("spec", "told"),
    [
        (SPEC, True),  # computed with by id
        (QuerySpec.model_validate(PLAIN | {"used_terms": [WORD.lower()]}), True),
        (QuerySpec.model_validate(PLAIN), False),  # a name said in passing
        (None, False),
    ],
)
def test_the_answer_says_whose_definition_it_read_and_only_what_it_read(spec, told):
    read = with_documents(known(), ASKED, replies=[REPLY])
    notes = used_definition_notes(read, ASKED, spec)
    assert [n.params["word"] for n in notes if n.code.endswith("definition_used")] == [WORD] * told
    # One the question says is told of once, whatever the reply says of it.
    asked = f"Average {WORD} by market?"
    twice = with_documents(known(), asked, replies=[REPLY])
    said = [n.params.get("word") for n in used_definition_notes(twice, asked, spec)]
    assert said.count(WORD) == 1


def test_a_person_s_own_words_are_what_a_reply_says():
    read = beside(f"what the {WORD} is of", "the lopsided ones")
    assert _own_words([read]) == ["the lopsided ones"]
    twice = f"{beside('90 days', '90 days please')} · {beside('by date', 'by payment date')}"
    assert _own_words([twice, "by payment date", ""]) == ["90 days please", "by payment date"]


class _Reads:
    """A model reading a reply (record_term) and writing the calculation (record_query)."""

    def __init__(self, meaning: str, spec: dict) -> None:
        self.given = {"record_term": {"meaning": meaning, "refers": []}, "record_query": spec}
        self.sent: dict[str, list[str]] = {}

    def converse(self, **request):
        name = request["toolConfig"]["tools"][0]["toolSpec"]["name"]
        self.sent.setdefault(name, []).append(json.dumps(request, ensure_ascii=False))
        content = [{"toolUse": {"name": name, "toolUseId": "t", "input": self.given[name]}}]
        return {
            "output": {"message": {"role": "assistant", "content": content}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


def _answered(reply: str, meaning: str, spec: dict, **runs):
    """A question asked back what a word of it means, answered in the person's words: the
    answer, what each model call was sent, and the runner it was answered by."""

    def factory(source, consume, max_scanned_bytes=None, *, stop=None, **options):
        return lambda sql: QueryResult(["market", "x"], [["A", "0.5"]], 0, ("varchar", "double"))

    runner, questions, first = world(factory)
    runner.snapshot = lambda *_: known()
    model = _Reads(meaning, spec)
    runner.model_client = lambda: model
    for name, value in runs.items():
        setattr(runner, name, value)
    back = Answer(
        question=ASKED,
        status="needs_clarification",
        clarification=Clarification(term="lopsided", question="What makes a market lopsided?"),
        knowledge_version=1,
    )
    asked = {"question": ASKED, "status": "clarified", "answer": back}
    update(questions, "p", first.id, lambda q: q.model_copy(update=asked))
    replied = {
        "id": "q-2",
        "question": ASKED,
        "asked_at": first.asked_at + timedelta(minutes=1),
        "term_answer": TermAnswer(question_id=first.id, text=reply),
    }
    questions.put(first.model_copy(update=replied))
    runner.run({"project_id": "p", "question_id": "q-2"})
    return questions.get("p", "q-2"), model


def test_a_question_whose_reply_names_a_definition_is_answered_with_it():
    said, model = _answered(REPLY, "how far the two depths are apart", by_market())
    assert said.answer is not None and said.answer.status == "answered", said
    [sent] = model.sent["record_query"]
    assert ID in sent and "bid depth less the ask depth" in sent
    assert '"biddepth" - ' in said.answer.sql
    used = [n.params["word"] for n in said.answer.notes if n.code.endswith("definition_used")]
    assert used == [WORD]


def test_a_name_only_the_model_s_reading_says_is_not_the_person_s():
    said, model = _answered("the ones out of balance", f"by the {WORD}", PLAIN)
    assert said.answer is not None and said.answer.status == "answered", said
    [sent] = model.sent["record_query"]
    assert ID not in sent and "bid depth less the ask depth" not in sent


def test_a_document_the_reply_names_and_what_the_documents_say_of_it_are_read_for_it():
    named, about = [], []

    def rules(_project, _view, _tables, texts):
        about.append(list(texts))
        return []

    _answered(
        REPLY,
        "how far the two depths are apart",
        by_market(),
        named_rules=lambda _project, _view, text: named.append(text) or [],
        graph_rules=rules,
        select_always=True,
    )
    assert named == [f"{ASKED}\n{REPLY}"]
    assert about and all(texts == [ASKED, REPLY] for texts in about)


def test_a_wider_look_for_its_tables_hears_the_reply_too(monkeypatch):
    from core.query import linking

    heard, link = [], linking.link

    def hearing(*args, **options):
        heard.append((options.get("most"), options["replies"]))
        return link(*args, **options)

    monkeypatch.setattr(linking, "link", hearing)
    unanswerable = {"answerable": False, "reason": "no table holds it"}
    _answered(REPLY, "how far the two depths are apart", unanswerable, select_always=True)
    assert heard == [(None, [REPLY]), (2 * linking.MOST, [REPLY])]


# A document's figure and its rows of a class ("deep": a bid depth over 100), and a question
# whose word the person tells by setting each aside: its other way round, and its other side.
BOOKS = "c.books"
BOOK_ROWS = {BOOKS: [("A", 150.0, 50.0), ("A", 100.0, 100.0), ("B", 40.0, 160.0)]}
SET_ASIDE = {
    "en": (
        "Imbalance Ratio",
        "Deep Book",
        "What is the sell pressure of each market?",
        "Not the Imbalance Ratio: the ask depth less the bid depth, over both.",
        "How many books are light?",
        "Any that is not a Deep Book, so a bid depth of 100 or less.",
    ),
    "ko": (
        "호가 불균형",
        "두꺼운 호가",
        "시장마다 매도 압력은 얼마야?",
        "호가 불균형 말고, 매도 잔량에서 매수 잔량을 뺀 값을 둘의 합으로 나눠.",
        "얇은 호가는 몇 개야?",
        "두꺼운 호가가 아닌 것, 그러니까 매수 잔량 100 이하야.",
    ),
    "ja": (
        "板の偏り",
        "厚い板",
        "市場ごとの売り圧力は?",
        "板の偏りではなく、売り数量から買い数量を引いて合計で割った値です。",
        "薄い板はいくつ?",
        "厚い板ではないもの、つまり買い数量が100以下です。",
    ),
}


@pytest.mark.parametrize("language", sorted(SET_ASIDE))
def test_a_definition_a_reply_names_to_set_it_aside_takes_the_place_of_nothing(language):
    """2026-12-27: "not the free rate but the used rate" was answered with the free rate, and
    "anything but a big order" with the big orders: a document's definition only the reply
    names was put in the place of what was rightly written."""
    figure, deep, pressure, turned, light, rest = SET_ASIDE[language]
    ratio = RATIO.model_copy(
        update={
            "word": figure,
            "formula": RATIO.formula.replace(WORD, figure),
            "i18n": {"x": TextForm(label="Lean", origin="edited", basis="b")},
        }
    )
    condition = {"table": BOOKS, "column": "biddepth", "op": ">", "value": "100"}
    kept = {
        "id": document_id("kb", deep), "term": deep, "kind": "condition", "table": BOOKS,
        "condition": condition, "words": deep, "whole": True,
    }  # fmt: skip
    book = DocumentDefinition(
        word=deep,
        meaning=f"{deep}: bid depth over 100.",
        document_id="kb",
        document_name="crypto.txt",
        candidate_id="c7",
        calculation=ReadCalculation(held=kept),
        i18n={"x": TextForm(label="Thick", origin="edited", basis="b")},
    )
    bid, ask = ({"column": {"table": BOOKS, "column": c}} for c in ("biddepth", "askdepth"))
    over_both = {
        "op": "/",
        "left": {"op": "-", "left": ask, "right": bid},
        "right": {"op": "+", "left": ask, "right": bid},
    }
    by_hand = by_market()
    by_hand["measures"][0]["expression"] = over_both
    count = {"table": BOOKS, "aggregation": "count", "label": "n"}
    under = {
        "answerable": True, "measures": [count], "filters": [{**condition, "op": "<="}]
    }  # fmt: skip
    for asked, word, said, spec, found in (
        (pressure, "sell pressure", turned, by_hand, [["A", "-0.25"], ["B", "0.6"]]),
        (light, "light", rest, under, [["2"]]),
    ):
        named = document_id("kb", figure if spec is by_hand else deep)
        read = with_documents(known(ratio, book), asked, replies=[said])
        assert named in held_in(read), said
        engine = Writes([spec])
        result = answer(
            asked,
            read,
            client=NoModel(),
            model_id="m",
            engine=engine,
            run_sql=on_duck(read, BOOK_ROWS),
            today=TODAY,
            answered=[{"term": word, "meaning": said}],
            later=(),
            check=False,
        )
        assert result.status == "answered", result.message
        assert sorted(result.rows) == found and len(engine.asked) == 1
        assert not [n for n in result.notes if n.code.startswith("held.")]
        # Of a question that says it, what is written otherwise is held to it still: by its
        # document's word, or by the one of another of the project's languages.
        for names in (f"{figure} {deep}", "Lean Thick"):
            whole = f"{asked} {names}"
            read = with_documents(known(ratio, book), whole, replies=[said])
            engine = Writes([spec])
            answer(
                whole,
                read,
                client=NoModel(),
                model_id="m",
                engine=engine,
                run_sql=on_duck(read, BOOK_ROWS),
                today=TODAY,
                later=(),
                check=False,
            )
            assert "[held.hand_written]" in str(engine.asked[1].failed[1]), whole
