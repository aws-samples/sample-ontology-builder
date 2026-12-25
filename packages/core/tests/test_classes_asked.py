"""A question of the classes a document puts rows in, from its sentence to the answer: read
once at analysis (core.query.document_calculation), given to a question saying the word by
an id for the whole of them and one for each, and computed by the code wherever the spec
writes one, in the project's languages. Synthetic tables and wording."""

import json

import pytest
from test_calculation_reading import Writes as Reads
from test_held_answer import NoModel, Writes
from test_held_classes import ROWS, SHOT, SITE, VISIT, of
from test_meant_definitions import Reader
from test_query_semantics import TODAY, on_duck

from core.knowledge.document_definitions import DocumentDefinition, for_questions, formulas
from core.knowledge.edit import TermAdd, apply_changes
from core.knowledge.model import KnowledgeSnapshot
from core.query import intent, told_parts
from core.query.answer import answer
from core.query.assumed_words import known_words
from core.query.definition_choice import (
    class_named,
    document_terms,
    uncomputed_formulas,
    used_definition_notes,
    with_document_held,
)
from core.query.document_calculation import read
from core.query.document_held import document_id, document_ids
from core.query.held import class_id, held_in
from core.query.spec import QuerySpec
from core.query.terms import term_from_option

# The word, its document's sentence, its three classes and the words of the last one, and a
# question by it and of one of them.
SAID = {
    "en": (
        "Risk level",
        "The risk level of a site is read from its score: below 3 is High risk, below 6 is "
        "Watch, and all the others are Stable.",
        ("High risk", "Watch", "Stable"),
        "all the others are Stable",
        "How many sites are there by risk level?",
        "How many sites are at the risk level Watch?",
    ),
    "ko": (
        "위험 등급",
        "지점의 위험 등급은 score로 정한다. 3 미만은 고위험, 6 미만은 주의, 나머지는 모두 "
        "안정이다.",
        ("고위험", "주의", "안정"),
        "나머지는 모두 안정",
        "위험 등급별 지점 수는?",
        "위험 등급이 주의인 지점은 몇 곳?",
    ),
    "ja": (
        "危険度",
        "拠点の危険度はscoreで決まる。3未満は高危険、6未満は要注意、それ以外はすべて安定とする。",
        ("高危険", "要注意", "安定"),
        "それ以外はすべて安定",
        "危険度別の拠点数は?",
        "危険度が要注意の拠点は何か所?",
    ),
}
LANGUAGES = pytest.mark.parametrize("language", sorted(SAID))


def defined(language: str) -> DocumentDefinition:
    """The document's definition as its analysis stores it, its sentence read by a model."""
    word, sentence, (high, watch, stable), rest, *_ = SAID[language]
    d = formulas(
        SHOT,
        DocumentDefinition(
            word=word,
            meaning=sentence,
            document_id="guide",
            document_name="guide",
            quotes=[sentence],
        ),
    )
    record = {
        "kind": "classes",
        "classes": [
            (high, of("score", "<", "3")),
            (watch, of("score", "<", "6")),
            (stable, None, rest),
        ],
    }
    d.calculation = read(Reads(record, record), "m", SHOT, d, [d], "the catalog")
    assert d.calculation.held is not None, d.calculation
    # Stored and read back with the document, as every analysis's is.
    return DocumentDefinition.model_validate_json(d.model_dump_json())


def asked_of(d: DocumentDefinition, question: str, *more: DocumentDefinition) -> KnowledgeSnapshot:
    """The knowledge a question is answered on: the document's word (and `more`'s) a term of
    it where it says it, with what the code computes for it."""
    shot = SHOT.model_copy()
    shot._document_definitions = for_questions(shot, [d, *more])
    kept = apply_changes(shot, [TermAdd(term=t) for t in document_terms(shot, question)])
    kept._document_definitions = shot._document_definitions
    return with_document_held(kept, question)


def answered(view: KnowledgeSnapshot, question: str, spec: QuerySpec):
    engine = Writes([spec.model_dump()])
    result = answer(
        question,
        view,
        client=NoModel(),
        model_id="m",
        engine=engine,
        run_sql=on_duck(view, ROWS),
        today=TODAY,
        answered=[],
        later=(),
        check=False,
    )
    assert result.status == "answered", result.message
    return result, engine


def spec_of(*filters: dict, **extra) -> QuerySpec:
    count = {"aggregation": "count", "table": SITE, "label": "n"}
    return QuerySpec.model_validate(
        {"answerable": True, "measures": [count], "filters": list(filters), **extra}
    )


def schema(view: KnowledgeSnapshot) -> dict:
    return intent.tool_spec(snapshot=view)["toolSpec"]["inputSchema"]["json"]["$defs"]


def by(id_: str, table: str = SITE) -> list[dict]:
    return [{"table": table, "label": "level", "definition": id_}]


@LANGUAGES
def test_a_question_saying_the_word_is_given_the_classes_by_id_and_one_that_does_not_is_as_before(
    language,
):
    d = defined(language)
    word, sentence, names, _, question, _ = SAID[language]
    view, whole = asked_of(d, question), document_id("guide", word)
    assert set(held_in(view)) == {whole, *(class_id(whole, n) for n in names)}
    [said] = [t for t in intent.catalog(view)["terms"] if t["term"] == word]
    assert (said["definition"], said["reads"], said["table"]) == (whole, "classes", SITE)
    assert said["classes"] == [{"class": n, "definition": class_id(whole, n)} for n in names]
    assert sentence in said["meaning"]
    rule = "classes a document names"
    assert rule in intent.system_for(view) and rule not in intent.system()
    shown = schema(view)
    assert "definition" in shown["Dimension"]["properties"]
    # Of another question nothing of it is sent: not the id, the rule or the schema.
    other = asked_of(d, "how many sites?")
    assert held_in(other) == {} and rule not in intent.system_for(other)
    plain = schema(other)
    assert "definition" not in plain["Dimension"]["properties"]


@LANGUAGES
def test_the_answer_is_by_the_documents_classes_and_says_whose_they_are_once(language):
    d = defined(language)
    word, _, (high, watch, stable), _, by_level, of_watch = SAID[language]
    whole = document_id("guide", word)
    # Below 3 is one site, from 3 to 6 two, the others three: one of them of no score.
    view = asked_of(d, by_level)
    result, engine = answered(view, by_level, spec_of(dimensions=by(whole)))
    assert len(engine.asked) == 1 and result.engine == "queryspec"
    assert [(r[0], int(r[1])) for r in result.rows] == [(high, 1), (watch, 2), (stable, 3)]
    said = [n for n in result.notes if n.code == "figure.document_definition_used"]
    assert [n.params["word"] for n in said] == [word]
    # The rows of one of them, as a condition of the question.
    view = asked_of(d, of_watch)
    kept = spec_of({"definition": class_id(whole, watch)})
    assert document_ids(kept) == {whole}
    result, engine = answered(view, of_watch, kept)
    assert len(engine.asked) == 1 and [int(r[0]) for r in result.rows] == [2]
    said = [n for n in result.notes if n.code == "figure.document_definition_used"]
    assert [n.params["word"] for n in said] == [word]


@LANGUAGES
def test_an_answer_of_one_class_is_not_said_to_lack_the_limit_of_another(language):
    """The code keeps the rows of the class by its own limits: "below 6", of another one, was
    told as a number of the definition the query left out."""
    d = defined(language)
    word, _, names, _, _, question = SAID[language]
    for name, sites in zip(names, (1, 2, 3), strict=True):
        view = asked_of(d, question.replace(names[1], name))
        kept = spec_of({"definition": class_id(document_id("guide", word), name)})
        result, _ = answered(view, question.replace(names[1], name), kept)
        assert [int(r[0]) for r in result.rows] == [sites]
        assert not [n.code for n in result.notes if n.code.startswith("told.")]


def test_another_definition_of_the_question_is_still_said_to_be_left_out():
    d, (word, *_, question) = defined("en"), SAID["en"]
    sentence = "A late site has a late count above 4."
    late = formulas(
        SHOT,
        DocumentDefinition(
            word="Late site", meaning=sentence, document_id="guide", quotes=[sentence]
        ),
    )
    record = {"kind": "condition", "condition": of("late", ">", "4")}
    late.calculation = read(Reads(record, record), "m", SHOT, late, [late], "the catalog")
    view = asked_of(d, f"{question} And how many of them are a late site?", late)
    assert {x.term for x in held_in(view).values() if x.kind != "condition"} == {word}
    assert document_id("guide", "Late site") in held_in(view)
    kept = spec_of({"definition": class_id(document_id("guide", word), "Watch")})
    sql = f"SELECT count(*) FROM {SITE} WHERE score >= 3 AND score < 6"
    left_out = told_parts.said(view, sql, spec=kept)
    assert {n.params["term"] for n in left_out} == {"Late site"}
    assert [n.params["number"] for n in left_out if n.code == "told.number_unheld"] == ["4"]


@LANGUAGES
def test_the_word_said_is_computed_by_either_id_and_never_by_neither(language):
    """The gate that sends a spec back for a definition it does not compute reads both as
    the definition's; a spec of neither, counting every site, is still sent back."""
    d = defined(language)
    word, _, names, _, by_level, _ = SAID[language]
    view, whole = asked_of(d, by_level), document_id("guide", word)
    for spec in (
        spec_of(dimensions=by(whole)),
        *(spec_of({"definition": class_id(whole, n)}) for n in names),
        spec_of({"any_of": [{"definition": class_id(whole, n)} for n in names[:2]]}),
    ):
        assert uncomputed_formulas(view, by_level, spec) == []
    bare = spec_of()
    assert [u.definition.word for u in uncomputed_formulas(view, by_level, bare)] == [word]


@LANGUAGES
@pytest.mark.parametrize(
    "recorded", ["word", "id", "class id", "class", "word: class", "column", "nothing"]
)
def test_the_word_of_a_class_kept_by_its_id_is_never_told_as_left_out(language, recorded):
    """However the writer records what it kept the word's rows by (`restricting`): the spec
    keeps those very rows. Told that it left the word out, it was asked once more and the
    answer said so."""
    d = defined(language)
    word, _, (_, watch, _), *_, question = SAID[language]
    whole = document_id("guide", word)
    by_ = {
        "word": [word],
        "id": [whole],
        "class id": [class_id(whole, watch)],
        "class": [watch],
        "word: class": [f"{word}: {watch}"],
        "column": [f"{SITE}.score"],
        "nothing": [],
    }[recorded]
    spec = spec_of(
        {"definition": class_id(whole, watch)}, restricting=[{"words": watch, "by": by_}]
    )
    result, engine = answered(asked_of(d, question), question, spec)
    assert len(engine.asked) == 1 and [int(r[0]) for r in result.rows] == [2]
    assert [n.code for n in result.notes] == ["figure.document_definition_used"]


def test_a_word_the_rows_are_not_kept_by_is_still_told():
    d = defined("en")
    word, _, (_, watch, _), *_ = SAID["en"]
    whole = document_id("guide", word)
    question = "How many busy sites are at the risk level Watch?"
    # Another word beside it, and the class itself where the answer is only divided by all.
    for spec in (
        spec_of(
            {"definition": class_id(whole, watch)},
            restricting=[{"words": "busy", "by": []}, {"words": watch, "by": [word]}],
        ),
        spec_of(dimensions=by(whole), restricting=[{"words": watch, "by": []}]),
    ):
        result, engine = answered(asked_of(d, question), question, spec)
        assert len(engine.asked) == 2
        told = [n for n in result.notes if n.code == "sent_back.restricting_dropped"]
        assert [n.params["word"] for n in told] == [spec.restricting[0].words]


@LANGUAGES
def test_a_class_its_document_names_is_no_guess_of_the_writers(language):
    """Listed as a word it tied to the data by its own reading, it is asked back of no one:
    the document says what it is."""
    d = defined(language)
    word, _, (_, watch, _), *_, question = SAID[language]
    guessed = [{"term": watch, "meaning": "score", "refers": [{"table": SITE, "column": "score"}]}]
    kept = {"definition": class_id(document_id("guide", word), watch)}
    result, engine = answered(asked_of(d, question), question, spec_of(kept, assumed_terms=guessed))
    assert len(engine.asked) == 1 and [int(r[0]) for r in result.rows] == [2]
    # Of a question the definition is not given with, its class names are no one's.
    view = asked_of(d, "how many sites?")
    assert watch.casefold() not in known_words(view) and word.casefold() in known_words(view)


def test_a_later_question_changing_the_answer_still_says_whose_the_classes_are():
    """Of a question that says no word of it, the classes the spec refers to are said once,
    by the definition that names them."""
    d = defined("en")
    word, _, names, *_ = SAID["en"]
    whole = document_id("guide", word)
    view = asked_of(d, SAID["en"][4])
    spec = spec_of({"definition": class_id(whole, names[0])}, dimensions=by(whole))
    notes = used_definition_notes(view, "only the late ones", spec)
    assert [(n.code, n.params["word"]) for n in notes] == [
        ("figure.document_definition_used", word)
    ]


def test_the_rows_of_another_table_are_divided_by_the_class_of_the_row_they_are_of():
    d = defined("en")
    word, _, (high, watch, stable), *_ = SAID["en"]
    whole, question = document_id("guide", word), "How many visits by risk level?"
    count = {"aggregation": "count", "table": VISIT, "label": "n"}
    spec = QuerySpec.model_validate(
        {"answerable": True, "measures": [count], "dimensions": by(whole, VISIT)}
    )
    result, engine = answered(asked_of(d, question), question, spec)
    assert len(engine.asked) == 1
    assert [(r[0], int(r[1])) for r in result.rows] == [(high, 1), (watch, 2), (stable, 2)]


def test_an_id_of_no_class_is_sent_back_once_and_never_counted():
    d = defined("en")
    word, _, (_, watch, _), *_, question = SAID["en"]
    whole = document_id("guide", word)
    wrong, right = class_id(whole, "Severe"), class_id(whole, watch)
    view = asked_of(d, question)
    engine = Writes(
        [spec_of({"definition": wrong}).model_dump(), spec_of({"definition": right}).model_dump()]
    )
    result = answer(
        question,
        view,
        client=NoModel(),
        model_id="m",
        engine=engine,
        run_sql=on_duck(view, ROWS),
        today=TODAY,
        answered=[],
        later=(),
        check=False,
    )
    assert result.status == "answered" and [int(r[0]) for r in result.rows] == [2]
    assert len(engine.asked) == 2


ALONE = {
    "en": ("How many Watch sites are there?", "Watch", "Watch sites", "High risk or Watch"),
    "ko": ("주의 지점은 몇 곳이야?", "주의", "주의 지점", "고위험이나 주의"),
    "ja": ("要注意の拠点は何か所?", "要注意", "要注意の拠点", "高危険か要注意"),
}


def _asks(word: str) -> dict:
    asking = {"kind": "term", "term": word, "question": f"{word}?", "reads_as": "condition"}
    return {"answerable": False, "clarify": {**asking, "options": []}}


@LANGUAGES
def test_a_class_asked_back_by_its_name_alone_is_offered_and_picked_is_its_rows(language):
    """A question naming a class and not the word it is a class of is read with nothing of
    it, and asked back what it means. Offered the whole of the classes and picked, the word
    was all of them, for the writer to choose among once more."""
    d = defined(language)
    word, sentence, (_, watch, _), *_ = SAID[language]
    question, name, *_ = ALONE[language]
    view = asked_of(d, question)
    assert held_in(view) == {} and name == watch
    model = Reader(_asks(name), meant="D0")
    asked = answer(
        question, view, client=model, model_id="m", run_sql=on_duck(view, ROWS), today=TODAY
    )
    [reading] = model.meant_calls()
    [_, _, listed, _] = [b.get("text", "") for b in reading["system"]]
    assert json.loads(listed.removeprefix("DEFINITIONS ")) == [
        ["D0", f"{word}: {watch}", "guide", sentence]
    ]
    asking = asked.clarification
    assert asking is not None and f"{word}: {watch}" in asking.question
    [offer] = asking.options
    assert f"{word}: {watch}" in offer.label and offer.held["kind"] == "condition"
    # Picked: the person's word is the rows of that class, and the question asked again of it.
    term = term_from_option(asking, offer, source="conversation:c1", added_by="u")
    kept = apply_changes(view, [TermAdd(term=term)])
    kept._document_definitions = view._document_definitions
    [(id_, held)] = held_in(kept).items()
    assert (held.kind, held.term) == ("condition", name)
    result, engine = answered(kept, question, spec_of({"definition": id_}))
    assert len(engine.asked) == 1 and [int(r[0]) for r in result.rows] == [2]


@LANGUAGES
def test_a_word_of_one_class_is_that_class_and_one_of_two_or_of_none_the_whole(language):
    d = defined(language)
    word, _, (_, watch, _), *_ = SAID[language]
    _, name, more, either = ALONE[language]
    for by_ in (name, more, name.upper()):
        rows = class_named(SHOT, d, by_)
        assert rows is not None and rows.id == class_id(document_id("guide", word), watch)
    for by_ in (either, "score", word, " "):
        assert class_named(SHOT, d, by_) is None


def test_a_definition_of_no_classes_names_none():
    d = DocumentDefinition(word="Risk", meaning="Watch.", document_id="guide", document_name="g")
    assert class_named(SHOT, d, "Watch") is None
