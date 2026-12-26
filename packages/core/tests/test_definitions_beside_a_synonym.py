"""A document's definition of a word that is a metric's synonym alone, one the analysis wrote and no
person touched (core.knowledge.metric_names.by_synonym_alone): a question saying the word is given
what the document says, and one computing the metric is asked which is meant. Before, no question
was told of it. Synthetic tables and wording."""

import pytest
from test_metrics_told import (
    BAD,
    CRATE,
    EITHER,
    LINE,
    MANY,
    SAID,
    answered,
    defined,
    figure_of,
    known,
    metric,
    of,
    rows_of,
    structure_of,
    wrote,
)

from core.knowledge.document_definitions import DocumentDefinition, for_questions, held_in_view
from core.knowledge.edit import TermAdd, apply_changes
from core.knowledge.metric_names import MetricNames, metrics_decided
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TextForm
from core.query.definition_choice import document_definition_notes, document_terms
from core.query.definition_choice import with_document_held as with_held
from core.query.firewall import EVERYTHING, DataScope, visible
from core.query.held import held_in
from core.query.like_named import spec_misread
from core.query.spec import QuerySpec

WORD, MEANING, _, QUESTION, _ = SAID["en"]
ALIKE = BAD.model_copy(update={"label": "Crates of the yard", "synonyms": [WORD.lower()]})
IN_PART = structure_of(of("mark", "=", "bad"), of("seal", "=", "broken")) | {"mapped": False}
# May read the yard's crates, and the document the definition is said in, or not.
GUIDE = DataScope(tables=frozenset({CRATE}), documents=frozenset({"document:guide"}))
NO_GUIDE = DataScope(tables=frozenset({CRATE}))


def held_back(*metrics: MetricKnowledge, form: dict | None = None, **more) -> DocumentDefinition:
    """As its document registered it beside the metrics its word names: read in part, none of it
    a question's."""
    of_it = {"structure": IN_PART} | more
    return defined(rows_of(EITHER) if form is None else form or None, *metrics, **of_it)


def seen(
    data: KnowledgeSnapshot, *held: DocumentDefinition, by: DataScope = EVERYTHING
) -> KnowledgeSnapshot:
    """The knowledge as a person's question is read with it (question_runner.snapshot)."""
    view, found = held_in_view(
        visible(data, by), held, whole=by == EVERYTHING, reads=by.reads_document
    )
    view = view.model_copy()
    view._document_definitions = found
    return view


def left_as_it_was(data: KnowledgeSnapshot, *held: DocumentDefinition) -> bool:
    as_it_was = for_questions(visible(data, EVERYTHING), held)
    return seen(data, *held)._document_definitions == as_it_was


def asked(view: KnowledgeSnapshot, question: str = QUESTION) -> KnowledgeSnapshot:
    """`view` with the words of its documents a question says."""
    kept = apply_changes(view, [TermAdd(term=t) for t in document_terms(view, question)])
    kept._document_definitions = view._document_definitions
    return with_held(kept, question)


def by_the_metric(view: KnowledgeSnapshot, question: str = QUESTION) -> str:
    result, _, _ = answered(asked(view, question), question, wrote({"metric": ALIKE.id}))
    return result.status


@pytest.mark.parametrize("language", SAID)
def test_what_a_document_says_is_given_and_the_metric_asked_about(language):
    word, meaning, _, question, offered = SAID[language]
    named = ALIKE.model_copy(update={"synonyms": [word]})
    data = known(named)
    whole = seen(data, held_back(named, word=word, meaning=meaning))
    # In its words, where it was read remembered (within_view asks of it).
    [d] = whole._document_definitions
    assert d.read_as_words and d.read_to["conditions"][1]["column"] == "seal"
    view = asked(whole, question)
    [mine] = held_in(view)
    [told] = [t for t in view.terms if t.term == word]
    assert meaning in told.meaning
    # By the document's words, as it says.
    counted = wrote({"aggregation": "count", "table": CRATE}, {"definition": mine})
    result, _, _ = answered(view, question, counted)
    assert (result.status, result.rows) == ("answered", [["3"]]), result.message
    # By the metric: asked which, as it was before.
    from core.query.asked_words import READER

    token = READER.set(language)
    try:
        result, ran, _ = answered(view, question, wrote({"metric": named.id}))
    finally:
        READER.reset(token)
    assert (result.status, ran) == ("needs_clarification", [])
    documents, metrics = result.clarification.options
    assert (result.clarification.term, documents.label) == (word, offered)
    assert documents.held["id"] == mine and metrics.held is None


OWN = [
    {"label": WORD},
    {"label": "damaged crates"},
    {"label": "Weight lost (Damaged crate)"},
    {"label": "Crates of the yard", "name": "damaged_crate"},
    {
        "label": "Crates of the yard",
        "i18n": {"ja": TextForm(label=WORD, origin="generated", basis="b")},
    },
]


@pytest.mark.parametrize("called", OWN)
def test_a_metric_called_by_the_word_is_settled_by_a_person(called):
    """By its own name, in any language: which of the two the word is stays as it was."""
    own = ALIKE.model_copy(update=called)
    view = seen(known(own), held_back(own))
    assert asked(view).terms == [] and by_the_metric(view) == "needs_clarification"
    # Beside a metric that has it as a synonym alone, too.
    other = metric("other", "count", None, ("mark", "=", "worn"), synonyms=[WORD])
    assert asked(seen(known(own, other), held_back(own, other))).terms == []


def test_whichever_form_the_word_is_written_in_the_metric_is_called_by_it():
    short = {"word": "Damaged crate (DC)"}
    own = ALIKE.model_copy(update={"label": "DC", "synonyms": ["Damaged crate (DC)"]})
    assert asked(seen(known(own), held_back(own, **short))).terms == []
    alone = own.model_copy(update={"label": "Crates of the yard"})
    assert held_in(asked(seen(known(alone), held_back(alone, **short))))


TOUCHED = {
    "its synonyms": {"kind": "metric.update", "metric": ALIKE.id, "synonyms": [WORD]},
    "its description": {"kind": "metric.update", "metric": ALIKE.id, "description": "d"},
    "made": {"kind": "metric.add", "table": CRATE, "name": "bad", "definition": {}},
    "approved": {"kind": "proposal.accept", "metric": ALIKE.id},
    "declined": {"kind": "proposal.reject", "metric": ALIKE.id},
    "decided on": {
        "kind": "definition.decide",
        "metrics": [f"{CRATE}.other", ALIKE.id],
        "metric": f"{CRATE}.other",
    },
    "its words in another language": {
        "kind": "form.set",
        "target": "metric",
        "id": ALIKE.id,
        "lang": "ja",
    },
    "what it is divided by": {
        "kind": "metric.update",
        "metric": f"{CRATE}.other",
        "changes": [{"divide_by": ALIKE.id}],
    },
    "by its table's old name": {"kind": "metric.update", "metric": "old.crate.bad"},
}


@pytest.mark.parametrize("touched", TOUCHED)
def test_a_metric_a_person_touched_is_left_as_it_was(touched):
    data = known(ALIKE).model_copy(
        update={"edits": [TOUCHED[touched]], "table_aliases": {"old.crate": CRATE}}
    )
    assert metrics_decided(data) == {ALIKE.id}
    for by in (EVERYTHING, GUIDE):
        view = seen(data, held_back(ALIKE), by=by)
        assert asked(view).terms == [] and by_the_metric(view) == "needs_clarification"


@pytest.mark.parametrize(
    "theirs",
    [
        {"meaning_id": "meaning_1"},
        {"i18n": {"ja": TextForm(label="箱", origin="edited", basis="b")}},
    ],
)
def test_so_is_one_that_has_a_persons_words_or_meaning(theirs):
    own = ALIKE.model_copy(update=theirs)
    assert metrics_decided(known(own)) == {own.id}
    assert asked(seen(known(own), held_back(own))).terms == []


def test_the_analysiss_own_words_in_another_language_are_no_persons():
    forms = {"ja": TextForm(label="置場の箱", origin="generated", basis="b")}
    own = ALIKE.model_copy(update={"i18n": forms})
    assert metrics_decided(known(own)) == set()
    assert held_in(asked(seen(known(own), held_back(own))))


def test_a_change_of_something_else_is_none_of_the_metric():
    edits = [
        {"kind": "metric.update", "metric": f"{CRATE}.other", "synonyms": [WORD, "bad"]},
        {"kind": "metric.add", "table": CRATE, "name": "other", "definition": {}},
        {"kind": "table.update", "table": CRATE, "label": "Crates"},
        {"kind": "column.update", "table": CRATE, "column": "bad", "label": "Bad"},
    ]
    data = known(ALIKE).model_copy(update={"edits": edits})
    assert metrics_decided(data) == set()
    assert held_in(asked(seen(data, held_back(ALIKE))))
    # One of several a person did touch.
    other = metric("other", "count", None, ("mark", "=", "worn"), synonyms=[WORD])
    both = known(ALIKE, other).model_copy(update={"edits": edits})
    assert asked(seen(both, held_back(ALIKE, other))).terms == []


def test_one_calculation_is_one_word():
    """The metric is what the document says: nothing to be told of, nothing to be asked."""
    same = rows_of(of("mark", "=", "bad"))
    view = seen(known(ALIKE), held_back(ALIKE, form=same))
    assert asked(view).terms == []
    result, _, _ = answered(asked(view), QUESTION, wrote({"metric": ALIKE.id}))
    assert (result.status, result.rows) == ("answered", [["1"]]), result.message
    # One of two metrics it is: that one is its figure.
    other = metric("other", "count", None, ("mark", "=", "worn"), synonyms=[WORD])
    assert asked(seen(known(ALIKE, other), held_back(ALIKE, other, form=same))).terms == []


def test_who_may_not_read_the_document_is_told_nothing_of_it():
    """Neither what it says, nor that the word has another meaning: the metric answers them."""
    data, d = known(ALIKE), held_back(ALIKE, meaning=f"{MEANING} (mark)")
    may, may_not = seen(data, d, by=GUIDE), seen(data, d, by=NO_GUIDE)
    assert held_in(asked(may)) and by_the_metric(may) == "needs_clarification"
    assert may_not._document_definitions == [] and asked(may_not).terms == []
    result, _, _ = answered(asked(may_not), QUESTION, wrote({"metric": ALIKE.id}))
    assert (result.status, result.rows) == ("answered", [["1"]]), result.message
    assert "guide" not in result.model_dump_json() and MEANING not in result.model_dump_json()


def test_who_could_not_be_given_its_words_is_asked_as_before():
    """A person kept to some tables is given no document's words that name no column of theirs."""
    data = known(ALIKE)
    d = held_back(ALIKE, meaning="A damaged crate is one that did not come whole.")
    assert held_in(asked(seen(data, d)))
    view = seen(data, d, by=GUIDE)
    assert asked(view).terms == [] and by_the_metric(view) == "needs_clarification"
    # Nor is one told of what a view that does not say who touched the metric may hold.
    scoped = visible(data, GUIDE)
    scoped._metrics_decided = None
    assert metrics_decided(scoped) == {ALIKE.id}


def test_what_is_whole_is_given_as_the_rows_it_is():
    d = held_back(ALIKE, form={}, structure=structure_of(of("seal", "=", "broken")))
    d = d.model_copy(update={"metrics": d.pending, "pending": []})
    view = seen(known(ALIKE), d)
    [told] = asked(view).terms
    assert [(r.table, r.column) for r in told.refers] == [(CRATE, "seal")]
    assert by_the_metric(view) == "needs_clarification"


def test_what_is_not_told_apart_is_said_beside_the_metrics_answer():
    """Of what each crate's lines come to, the metric says nothing: which it is, no one knows,
    and the metric's answer says that a document defines the word, as it did."""
    of_lines = held_back(ALIKE, form=rows_of(None, rows_in=[MANY]))
    # One of two metrics: the other is told apart from it.
    lines = metric("lines", "count_distinct", "line_no", at=LINE, synonyms=[WORD])
    for held, metrics in ((of_lines, [ALIKE]), (held_back(ALIKE, lines), [ALIKE, lines])):
        view = seen(known(*metrics), held)
        assert asked(view).terms == [] and left_as_it_was(known(*metrics), held)
        spec = QuerySpec.model_validate(wrote({"metric": metrics[-1].id}))
        [note] = document_definition_notes(view, spec, QUESTION)
        assert note.code == "figure.document_definition"


ASKS = {
    "answerable": False,
    "clarify": {
        "kind": "choice",
        "term": WORD,
        "question": "Which damaged crates?",
        "options": [{"label": "By the mark"}, {"label": "By the mark or the seal"}],
    },
}


def test_a_question_back_of_the_writers_about_the_word_is_the_persons_to_answer():
    """A word defined once is computed as it is defined, and never asked about; this one is
    defined twice."""
    view = asked(seen(known(ALIKE), held_back(ALIKE)))
    result, _, _ = answered(view, QUESTION, ASKS)
    assert (result.status, result.message) == ("needs_clarification", "Which damaged crates?")
    alone = asked(seen(known(), held_back(read_as_words=True, structure=None)))
    result, _, _ = answered(alone, QUESTION, ASKS, ASKS)
    assert held_in(alone) and result.status != "needs_clarification"


def test_a_reading_of_neither_is_sent_back_for_the_documents():
    """As of any definition a question is given: it is no longer passed over in silence."""
    view = asked(seen(known(ALIKE), held_back(ALIKE)))
    [mine] = held_in(view)
    by_another = wrote({"aggregation": "count", "table": CRATE}, of("kilos", ">", "5"))
    counted = wrote({"aggregation": "count", "table": CRATE}, {"definition": mine})
    result, _, engine = answered(view, QUESTION, by_another, counted)
    assert (result.status, result.rows) == ("answered", [["3"]]), result.message
    assert "mark is bad" in str(engine.asked[-1].failed)


def test_a_metric_of_a_column_of_a_like_name_is_asked_about_too():
    """The metric adds up the column the word is a name of, as the document does of other crates.
    A spec reading that column alone for a figure made of more is refused, and here is no
    misreading: it is the one of two meanings a person has not chosen."""
    word, question = "Hours late", "What are the hours late?"
    late = metric("late", "sum", "late_h", ("mark", "=", "worn"), label="Load", synonyms=[word])
    of_bad = {"aggregation": "sum", "table": CRATE, "column": "late_h"}
    of_bad |= {"filters": [of("mark", "=", "bad")]}
    says = "Hours late is the total of late_h of the crates whose mark is bad."
    d = held_back(late, form=figure_of(of_bad), word=word, meaning=says)
    view = seen(known(late), d)
    by_metric = wrote({"metric": late.id})
    spec = QuerySpec.model_validate(by_metric)
    assert spec_misread(view, question, spec) == []
    result, _, _ = answered(asked(view, question), question, by_metric)
    assert result.status == "needs_clarification", result.message
    # Of no metric's word, the column alone is still no figure of it.
    alone = seen(
        known(late),
        d.model_copy(
            update={"pending": [], "structure": None, "named": view._document_definitions[0].named}
        ),
    )
    assert [x.term for x in spec_misread(alone, question, spec)] == [word]


OF_ANOTHER = DocumentDefinition(
    word=WORD, meaning="A damaged crate is one of 5 kg or less.", document_id="notes"
)


@pytest.mark.parametrize("beside", [[], [ALIKE.id]])
def test_where_another_definition_of_the_word_is_given_that_one_stays(beside):
    """Two documents would say two things of the word, and neither be given."""
    other = OF_ANOTHER.model_copy(update={"read_as_words": True, "metrics": beside})
    [told] = asked(seen(known(ALIKE), held_back(ALIKE), other)).terms
    assert told.source == "document:notes"


def test_one_nothing_was_read_of_hides_none():
    [told] = asked(seen(known(ALIKE), held_back(ALIKE), OF_ANOTHER)).terms
    assert told.source == "document:guide"
    # Two the metric kept back say two things, as two documents of any word do.
    both = OF_ANOTHER.model_copy(update={"metrics": [ALIKE.id]})
    assert asked(seen(known(ALIKE), held_back(ALIKE), both)).terms == []


def test_a_metric_the_word_is_no_name_of_is_not_by_a_synonym():
    """One that counts what the word names is called by it in its own name, and one compared for
    its figure alone is called by another."""
    count = ALIKE.model_copy(update={"label": "Damaged crate count", "synonyms": []})
    every = metric("crates", "count", None, label="Crate count")
    data = known(count, every)
    d = held_back(count).model_copy(update={"metrics": [count.id], "pending": []})
    assert not MetricNames(data).by_synonym_alone(d)
    assert asked(seen(data, d)).terms == [] and left_as_it_was(data, d)
    plain = known(ALIKE.model_copy(update={"synonyms": []}))
    assert not MetricNames(plain).by_synonym_alone(d)
    assert MetricNames(known(ALIKE)).by_synonym_alone(d)


def test_a_persons_word_and_a_figure_of_no_rows_are_left():
    d = held_back(ALIKE).model_copy(update={"terms": [WORD]})
    assert asked(seen(known(ALIKE), d)).terms == [] and left_as_it_was(known(ALIKE), d)
    # What hides no definition hides none: one of no metric's word, or whose metric is gone.
    alone = held_back()
    assert seen(known(ALIKE), alone)._document_definitions == []
    gone = known(ALIKE.model_copy(update={"status": "invalid"}))
    assert asked(seen(gone, held_back(ALIKE))).terms == []
    # A figure is given as the rows of a word are.
    most = figure_of({"aggregation": "max", "table": CRATE, "column": "kilos"})
    heavy = metric("late", "sum", "kilos", label="Load", synonyms=["Hardest load"])
    found = seen(known(heavy), held_back(heavy, form=most, word="Hardest load"))
    assert held_in(asked(found, "What is the hardest load?"))
