"""A word asked back that a document's definition may be, said in other words
(meant_definitions): one model request reads which held definition it is; one found is
offered to confirm, its document, word and meaning shown, never applied before the person
picks it or says so; none found, or the reading failing, leaves the question back as it
was. Picked, the word's term is the document's definition (a formula held as the person's).
Fake models answer by the tool asked; synthetic tables and documents only."""

import json
import logging
import time
from datetime import date

import pytest
from pydantic import ValidationError
from test_query_semantics import column, snapshot, table

from core.analysis.athena import QueryResult
from core.knowledge.definition_structure import ColumnComparison, StructuredDefinition
from core.knowledge.document_definitions import (
    DocumentDefinition,
    formulas,
    scoped,
)
from core.knowledge.edit import TermAdd, apply_changes
from core.knowledge.model import MODEL, MetricKnowledge, TermKnowledge
from core.query import meant_definitions
from core.query.answer import Answer, answer
from core.query.asked_words import _SAID, READER, asked
from core.query.computed_terms import answered_word
from core.query.definition_choice import definition_option, document_options
from core.query.document_held import document_id, minted
from core.query.held import HeldDefinition, held_id, shown
from core.query.meant_definitions import (
    TOOL,
    candidates,
    meant_asked,
    picked,
    request,
    to_confirm,
)
from core.query.path import Path, PathAnswer, Undefined
from core.query.spec import AlsoAsked, Clarification, Option
from core.query.terms import term_from_option
from core.query.told_parts import in_hand, told_with

PANELS = table(
    "plant.panels",
    [
        column("panel_id", "string", "identifier"),
        column("output_w", "double", "measure"),
        column("rated_w", "double", "measure"),
        column("site", "string", "attribute"),
    ],
)
SHOT = snapshot([PANELS])
HANDBOOK = "plant-handbook.pdf"


def _document(word, meaning, **extra):
    return DocumentDefinition(
        word=word, meaning=meaning, document_id="hb", document_name=HANDBOOK, **extra
    )


# A formula over the catalog's columns, written in its segment.
YIELD = formulas(
    SHOT,
    _document(
        "Panel Yield Index (PYI)",
        "How much of its rated power a panel delivers, as a percentage.",
        kind="metric",
        formula="Panel Yield Index (PYI) = \\frac{output_w}{rated_w} \\times 100",
    ),
)
# A rule read whole onto the catalog.
LAGGING = _document(
    "Lagging Panel",
    "A panel whose output is below 80% of its rated power.",
    usable=True,
    structure=StructuredDefinition(
        mapped=True,
        table="plant.panels",
        aggregation="count",
        comparisons=[
            ColumnComparison(
                table="plant.panels", column="output_w", op="<", factor=0.8, other="rated_w"
            )
        ],
    ).model_dump(mode="json"),
)
QUESTION = "Which panels have the best output score?"
WORD = "output score"
ASKED = {
    "answerable": False,
    "clarify": {
        "kind": "term",
        "term": WORD,
        "question": f"How is {WORD} computed?",
        "options": [],
        "reads_as": "computed",
    },
}


def _held(*definitions, shot=SHOT):
    held = shot.model_copy()
    held._document_definitions = list(definitions)
    return held


class Reader:
    """A fake model: the meant reading answered with `meant` (an id, "" or a whole tool
    input), every other request with `spec`; `fails`, the reading raises."""

    def __init__(self, spec, meant="", fails=False):
        self.spec, self.meant, self.fails = spec, meant, fails
        self.calls: list[dict] = []

    def converse(self, **request):
        self.calls.append(request)
        tool = request.get("toolConfig", {}).get("toolChoice", {}).get("tool", {}).get("name")
        if tool != TOOL:
            return {
                "output": {"message": {"content": [{"toolUse": {"input": self.spec}}]}},
                "usage": {"inputTokens": 10, "outputTokens": 5},
            }
        if self.fails:
            raise RuntimeError("model down")
        given = self.meant if isinstance(self.meant, dict) else {"definition": self.meant}
        return {
            "output": {"message": {"content": [{"toolUse": {"name": TOOL, "input": given}}]}},
            "usage": {"inputTokens": 700, "cacheReadInputTokens": 50, "outputTokens": 4},
            "stopReason": "tool_use",
        }

    def meant_calls(self):
        return [c for c in self.calls if c["toolConfig"]["toolChoice"]["tool"]["name"] == TOOL]


def _answer(shot, model, *, question=QUESTION, later=(), answered=None, **more):
    return answer(
        question, shot, client=model, model_id="m",
        run_sql=lambda *a: QueryResult(["m0"], [["1"]], 0), today=date(2026, 12, 9),
        later=later, answered=answered, **more,
    )  # fmt: skip


def test_the_candidates_are_the_held_definitions_read_as_a_term_the_question_does_not_say():
    held_against = _document("Panel Uptime", "Hours a panel produced power.", metrics=["m1"])
    codes = _document(
        "Site Code",
        "The codes of the sites.",
        usable=True,
        structure={"code_labels": [{"table": "plant.panels", "column": "site", "value": "N"}]},
    )
    empty = _document("Quiet Panel", " ")
    shot = _held(YIELD, LAGGING, held_against, codes, empty)

    assert candidates(shot, QUESTION) == [YIELD, LAGGING]
    # Said by any form of its word (its abbreviation), it is read in already: not one.
    assert candidates(shot, "Which panels have the best PYI?") == [LAGGING]
    assert candidates(shot, "How many lagging panels are there?") == [YIELD]
    # A word a person's term defines is theirs.
    taught = TermKnowledge(
        term="Lagging Panel", meaning="Mine.", source="conversation:c", added_by="u",
        added_at="2026-12-09T00:00:00Z",
    )  # fmt: skip
    mine = shot.model_copy(update={"terms": [taught]})
    mine._document_definitions = shot._document_definitions
    assert candidates(mine, QUESTION) == [YIELD]
    # Of a person's view, those of what it holds (scoped leaves them): one reading a column
    # kept from them is none of theirs.
    kilowatts = formulas(
        SHOT,
        _document(
            "Panel Kilowatts",
            "A panel's output in kilowatts.",
            formula="Panel Kilowatts = \\frac{output_w}{1000}",
        ),
    )
    unrated = [c for c in PANELS.columns if c.name != "rated_w"]
    view = SHOT.model_copy(update={"tables": [PANELS.model_copy(update={"columns": unrated})]})
    view, kept = scoped(view, [YIELD, LAGGING, kilowatts], reads=lambda _document: True)
    view._document_definitions = kept
    assert candidates(view, QUESTION) == [kilowatts]


def test_the_request_lists_each_definition_once_after_the_rule_and_forces_its_tool():
    asking = Clarification(term=WORD, question="How?", reads_as="computed")
    sent = request(QUESTION, asking, [YIELD, LAGGING], "m")
    first, rule, listed, cache = sent["system"]
    assert rule["text"].startswith("Everything you are given")  # core.untrusted
    assert cache == {"cachePoint": {"type": "default"}}
    rows = json.loads(listed["text"].removeprefix("DEFINITIONS "))
    assert rows == [
        ["D0", YIELD.word, HANDBOOK, YIELD.meaning],
        ["D1", LAGGING.word, HANDBOOK, LAGGING.meaning],
    ]
    [message] = sent["messages"]
    assert json.loads(message["content"][0]["text"]) == {
        "question": QUESTION,
        "word": WORD,
        "reads_as": "computed",
    }
    assert sent["toolConfig"]["toolChoice"] == {"tool": {"name": TOOL}}
    assert "record_meant" in first["text"]


def _reply(*blocks):
    return {"output": {"message": {"content": list(blocks)}}}


def _use(given, name=TOOL):
    return {"toolUse": {"name": name, "input": given}}


@pytest.mark.parametrize(
    ("response", "found"),
    [
        (_reply(_use({"definition": "D1"})), 1),
        (_reply(_use({"definition": "D0"})), 0),
        (_reply(_use({"definition": ""})), None),
        (_reply(_use({"definition": "D2"})), None),  # not listed
        (_reply(_use({"definition": "D01"})), None),  # no id of the list
        (_reply(_use({"definition": "1"})), None),
        (_reply(_use({"definition": 1})), None),
        (_reply(_use({"definitions": ["D0"]})), None),
        (_reply(_use("D0")), None),
        (_reply(_use({"definition": "D0"}, name="record_query")), None),
        (_reply(_use({"definition": "D0"}), _use({"definition": "D1"})), None),
        (_reply({"text": "D0"}), None),
        ({}, None),
    ],
)
def test_only_one_call_naming_a_listed_id_names_a_definition(response, found):
    assert picked(response, 2) == found


def test_a_formula_found_is_offered_to_confirm_and_never_applied():
    model = Reader(ASKED, meant="D0")
    found = _answer(_held(YIELD, LAGGING), model)

    assert found.status == "needs_clarification", found.message
    asking = found.clarification
    assert asking is not None and asking.kind == "term" and asking.term == WORD
    assert asking.reads_as == "computed"
    before = ASKED["clarify"]["question"]  # as the writer asked it
    shown_meaning = f"{YIELD.meaning} (formula: {YIELD.formula})"
    assert asking.question == (
        f"The document '{HANDBOOK}' defines '{YIELD.word}': {shown_meaning} "
        f"Is that what '{WORD}' means in your question? If not: {before}"
    )
    assert found.message == asking.question
    # The document's definition as its one option, its formula minted: offered, not applied.
    [offer] = asking.options
    assert offer.label == asked(
        "document_term_option", options="", word=YIELD.word, document=HANDBOOK, language="en"
    )
    assert offer.meaning.startswith(
        f"자료 기준(미승인), 문서 '{HANDBOOK}'의 '{YIELD.word}' 정의(식): "
    )
    assert {(r.table, r.column) for r in offer.refers} == set(YIELD.named)
    held = HeldDefinition.model_validate(offer.held)
    assert held.id == document_id("hb", YIELD.word) and held.whole
    assert found.sql == "" and found.rows == []
    # One reading, its tokens counted with the question's.
    [reading] = model.meant_calls()
    assert reading["modelId"] == "m"
    assert found.tokens["output"] == 5 + 4 and found.tokens["cached"] == 50


def test_none_found_or_the_reading_failing_leaves_the_question_back_word_for_word(caplog):
    alone = _answer(SHOT, Reader(ASKED))
    assert alone.clarification is not None and alone.clarification.options == []

    for model in (Reader(ASKED, meant=""), Reader(ASKED, meant="D7"), Reader(ASKED, fails=True)):
        with caplog.at_level(logging.WARNING, logger="core.query.meant_definitions"):
            found = _answer(_held(YIELD, LAGGING), model)
        assert found.clarification == alone.clarification
        assert found.message == alone.message
        assert len(model.meant_calls()) == 1
    assert "meant.read_failed error=RuntimeError" in caplog.text
    # The question's time to start a model call spent (start_by), nothing is read.
    late = Reader(ASKED, meant="D0")
    found = _answer(_held(YIELD, LAGGING), late, start_by=time.monotonic() - 1)
    assert found.clarification == alone.clarification and late.meant_calls() == []


def test_a_later_path_s_word_asked_back_is_offered_the_definition_too():
    class Later:
        def __call__(self, question, seen, periods):
            undefined = Undefined(term=WORD, question=f"What is {WORD}?", reads_as="computed")
            return PathAnswer(status="not_answerable", undefined=[undefined])

    refused = {"answerable": False, "reason": "A spec aggregates one column."}
    model = Reader(refused, meant="D0")
    found = _answer(_held(YIELD, LAGGING), model, later=[Path("direct", Later())])
    assert found.status == "needs_clarification", found.message
    assert found.clarification is not None
    assert found.clarification.question.endswith(f"If not: What is {WORD}?")
    assert [o.label for o in found.clarification.options] == [
        asked("document_term_option", options="", word=YIELD.word, document=HANDBOOK, language="en")
    ]
    assert [f.engine for f in found.fallthrough] == ["queryspec", "direct"]


def test_nothing_is_read_of_a_word_known_answered_or_asked_otherwise():
    shot = _held(YIELD, LAGGING)
    taught = [{"term": WORD, "meaning": "output over rating", "asked": "formula"}]

    def asking(**update):
        return Clarification(term=WORD, question="How?", reads_as="computed").model_copy(
            update=update
        )

    for given, answered in [
        (asking(kind="choice"), None),
        (asking(reads_as="mapping"), None),
        (asking(kind="value", unit="m"), None),
        (asking(term=" "), None),
        (asking(term=YIELD.word), None),  # the document's own word: the knowledge names it
        (asking(), taught),
    ]:
        model = Reader(ASKED, meant="D0")
        said, tokens = meant_asked(
            shot, QUESTION, given, client=model, model_id="m", answered=answered
        )
        assert said is given and tokens == {} and model.calls == []


def test_past_the_most_candidates_nothing_is_read(monkeypatch, caplog):
    monkeypatch.setattr(meant_definitions, "MOST_CANDIDATES", 1)
    model = Reader(ASKED, meant="D0")
    given = Clarification(term=WORD, question="How?", reads_as="computed")
    with caplog.at_level(logging.INFO, logger="core.query.meant_definitions"):
        said, tokens = meant_asked(
            _held(YIELD, LAGGING), QUESTION, given, client=model, model_id="m"
        )
    assert said is given and tokens == {} and model.calls == []
    assert "meant.over_cap candidates=2 most=1" in caplog.text


def test_picked_the_word_s_term_is_the_document_s_definition_held_as_the_person_s():
    shot = _held(YIELD, LAGGING)
    found = _answer(shot, Reader(ASKED, meant="D0"))
    # Picked on the next turn from the question back as stored (question_store: its JSON).
    asking = Answer.model_validate_json(found.model_dump_json()).clarification
    assert asking is not None and asking == found.clarification
    source = "conversation:c1"
    term = term_from_option(asking, asking.options[0], source=source, added_by="u")

    assert term.term == WORD and term.meaning == asking.options[0].meaning
    assert {(r.table, r.column) for r in term.refers} == set(YIELD.named)
    held = HeldDefinition.model_validate(term.held)
    document = minted(shot, YIELD).held
    assert document is not None
    # The person's now: this conversation's id of their word, the document's formula.
    assert held.id == held_id(source, WORD) and held.term == WORD
    assert (held.kind, held.table, held.figure, held.whole) == (
        document.kind, document.table, document.figure, True,
    )  # fmt: skip
    taught = apply_changes(shot, [TermAdd(term=term)])
    assert shown(taught)[WORD].id == held.id
    # In hand on the question asked again with it, in the document's words.
    with told_with([answered_word(term, {WORD})]):
        [told] = in_hand(taught, documents=False)
    assert (told.term, told.words) == (WORD, term.meaning)


def test_a_rule_picked_is_the_document_s_reading_as_its_options_read_it():
    option = definition_option(SHOT, LAGGING)
    assert option.held is None
    assert {r.column for r in option.refers} == {"output_w", "rated_w"}
    # The same option a question back about its words offers (document_options).
    shot = _held(LAGGING)
    assert document_options(shot, "lagging panel output") == [option]
    asking = Clarification(term="weak panels", question="Which?", options=[option])
    term = term_from_option(asking, option, source="conversation:c1", added_by="u")
    assert term.term == "weak panels" and term.held is None
    assert term.meaning.startswith(
        f"자료 기준(미승인), 문서 '{HANDBOOK}'의 '{LAGGING.word}' 정의: "
    )


def test_a_list_of_figures_picked_is_each_figure_it_names():
    total = MetricKnowledge(
        id="m.output", name="total_output", label="Total output", table="plant.panels",
        aggregation="sum", target_column="output_w", time_column=None,
    )  # fmt: skip
    shot = snapshot([PANELS], metrics=[total])
    vitals = _document(
        "Plant Vitals",
        "The figures a plant is watched by: its total output.",
        usable=True,
        members=[{"word": "total output", "metric": "m.output"}],
    )
    shot._document_definitions = [vitals]
    assert candidates(shot, "What are the key numbers of each site?") == [vitals]
    option = definition_option(shot, vitals)
    assert option.meaning == (
        f"자료 기준(미승인), 문서 '{HANDBOOK}'의 'Plant Vitals' 정의: {vitals.meaning} "
        "[이 말이 고르는 수치 1개, 각각 하나의 측정으로: "
        "total output = 지표 m.output(Total output)]"
    )
    assert [(r.table, r.column) for r in option.refers] == [("plant.panels", None)]


def test_one_word_keeps_its_other_options_after_the_definition_and_several_offer_none():
    columns = [Option(label="output_w"), Option(label="rated_w")]
    one = Clarification(term="weak panels", question="Which?", options=columns)
    offer = definition_option(SHOT, LAGGING)
    said = to_confirm(SHOT, one, LAGGING)
    assert said.options == [offer, *columns]
    # The definition offered already (document_options) is offered once.
    assert to_confirm(
        SHOT, one.model_copy(update={"options": [offer, *columns]}), LAGGING
    ).options == [
        offer,
        *columns,
    ]
    several = one.model_copy(
        update={"options": [], "also": [AlsoAsked(term="site score", reads_as="computed")]}
    )
    asked_together = to_confirm(SHOT, several, LAGGING)
    assert asked_together.options == [] and asked_together.also == several.also
    assert "나머지 질문에 답해 주세요. Which?" in asked_together.question
    assert asked_together.question.endswith("식에 함께 적어 주세요.")


def test_a_question_that_tells_of_the_definition_already_is_not_told_it_again():
    # Its writer looked at it again (second_look) and named the definition itself.
    told = f"Is a weak panel a {LAGGING.word}, one below 80% of its rated power?"
    columns = [Option(label="output_w"), Option(label="rated_w")]
    one = Clarification(term="weak panels", question=told, options=columns, documents=["another"])
    offer = definition_option(SHOT, LAGGING)
    said = to_confirm(SHOT, one, LAGGING)
    assert said.question == told
    # Picked, it is the document's definition all the same: offered first, and once.
    assert said.options == [offer, *columns]
    assert to_confirm(SHOT, said, LAGGING).options == [offer, *columns]
    # What the question shows of either document is that document's.
    assert said.documents == ["another", "hb"]
    assert to_confirm(SHOT, said, LAGGING).documents == ["another", "hb"]
    untold = one.model_copy(update={"question": "Which?"})
    assert to_confirm(SHOT, untold, LAGGING).documents == ["another", "hb"]
    several = one.model_copy(
        update={"options": [], "also": [AlsoAsked(term="site score", reads_as="computed")]}
    )
    together = to_confirm(SHOT, several, LAGGING)
    assert together == several.model_copy(update={"documents": ["another", "hb"]})
    untold = several.model_copy(update={"question": "Which?"})
    assert to_confirm(SHOT, untold, LAGGING).documents == ["another", "hb"]


@pytest.mark.parametrize(
    ("language", "said"),
    [
        (
            "ko",
            f"문서 '{HANDBOOK}'에 '{YIELD.word}'의 정의가 있습니다: {YIELD.meaning} "
            f"(식: {YIELD.formula}) 질문의 '{WORD}'이(가) 이 정의를 말하나요? 아니라면: How?",
        ),
        (
            "en",
            f"The document '{HANDBOOK}' defines '{YIELD.word}': {YIELD.meaning} "
            f"(formula: {YIELD.formula}) Is that what '{WORD}' means in your question? "
            "If not: How?",
        ),
        (
            "ja",
            f"文書「{HANDBOOK}」に「{YIELD.word}」の定義があります: {YIELD.meaning} "
            f"(式: {YIELD.formula}) 質問の「{WORD}」はこの定義のことですか? 違う場合: How?",
        ),
    ],
)
def test_the_sentence_names_the_document_and_shows_the_definition_in_each_language(language, said):
    reading = READER.set(language)
    try:
        asking = Clarification(term=WORD, question="How?", reads_as="computed")
        assert to_confirm(SHOT, asking, YIELD).question == said
        # A meaning that does not end its sentence is ended in the reader's language.
        open_ended = YIELD.model_copy(update={"meaning": "Output over rating", "formula": ""})
        stop = "。" if language == "ja" else "."
        assert f"Output over rating{stop} " in to_confirm(SHOT, asking, open_ended).question
    finally:
        READER.reset(reading)


def test_the_new_sentences_have_no_em_dash():
    for kind in ("meant", "meant_formula", "meant_otherwise"):
        assert set(_SAID[kind]) == {"ko", "en", "ja"}
        assert not any("\u2014" in said for said in _SAID[kind].values())


def test_a_model_never_writes_an_option_s_held_definition():
    held = minted(SHOT, YIELD).held
    assert held is not None
    written = {"label": "x", "held": held.model_dump(mode="json")}
    with pytest.raises(ValidationError, match="held is server-issued"):
        Option.model_validate(written, context=MODEL)
    assert Option.model_validate(written).held == written["held"]
    # Nor does the API's schema show it.
    assert "held" not in Option.model_json_schema()["properties"]
