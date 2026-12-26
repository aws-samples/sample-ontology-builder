"""A document's word written with its abbreviation, beside the metrics either form of it names
(core.knowledge.metric_names): told where a question reads it, its document having registered it as
a word of no metric. Synthetic tables and wording."""

import pytest
from test_metrics_told import (
    BAD,
    CRATE,
    EITHER,
    LINE,
    answered,
    defined,
    figure_of,
    given,
    known,
    metric,
    of,
    rows_of,
    structure_of,
    wrote,
)

from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation, still_held
from core.knowledge.metric_names import MetricNames
from core.knowledge.model import Concept, MetricKnowledge
from core.query.held import held_in

WORD = "Damaged crate (DC)"


def called(label: str, *synonyms: str) -> MetricKnowledge:
    return BAD.model_copy(update={"label": label, "synonyms": list(synonyms)})


def as_registered(form: dict | None, word: str = WORD, **more) -> DocumentDefinition:
    """Of no metric's word, as its document registered it: used by a question where a structure
    holds it whole, else its words."""
    whole = bool(more.get("structure"))
    return defined(form, word=word, usable=whole, read_as_words=not whole, **more)


def read(d: DocumentDefinition, *metrics: MetricKnowledge) -> tuple[list[str], ...]:
    """The metrics a question finds the definition to be, not to be, and pending of."""
    [found] = still_held(known(*metrics), [d])
    assert found.usable == d.usable and found.structure == d.structure
    each = (found.equivalent, found.metrics, found.pending)
    return tuple([i.rpartition(".")[2] for i in x] for x in each)


@pytest.mark.parametrize(
    "named",
    [
        called("Damaged crate"),
        called("damaged  crates"),  # its plural, spaced otherwise
        called("Damaged crate count"),
        called("Crates of the yard", "damaged crate"),
        called("DC"),
        called("Crates of the yard", "dc"),  # letters its own name does not start with
    ],
)
def test_a_word_written_with_its_abbreviation_is_beside_the_metric_either_form_names(named):
    d = as_registered(rows_of(EITHER))
    assert read(d, named) == ([], ["bad"], [])
    assert read(as_registered(rows_of(of("mark", "=", "bad"))), named) == (["bad"], [], [])
    wide = as_registered(rows_of(EITHER), word="Damaged crate\uff08DC\uff09")
    assert read(wide, named) == ([], ["bad"], [])
    gone = named.model_copy(update={"status": "invalid"})
    assert read(d, gone) == ([], [], [])


def test_a_form_is_the_word_as_the_knowledge_writes_it():
    """In the plural where the metric is not, or by another name of the thing."""
    d = as_registered(rows_of(EITHER), word="Damaged crates (DC)")
    assert read(d, called("Damaged crate")) == ([], ["bad"], [])
    crate = Concept(name="crate", label="Crate", synonyms=["carton"])
    data = known(called("Damaged crate")).model_copy(update={"concepts": [crate]})
    [found] = still_held(data, [as_registered(rows_of(EITHER), word="Damaged carton (DC)")])
    assert found.metrics == [BAD.id]


@pytest.mark.parametrize(
    "word, named",
    [
        # What stands in parentheses is part of the name, in whatever language.
        ("Damaged crate (net)", called("Damaged crate")),
        ("Damaged crate (net)", called("net")),
        ("Damaged (daily)", called("Damaged", "daily")),
        ("\ud30c\uc190 \uc0c1\uc790 (\uc21c\uc218)", called("\ud30c\uc190 \uc0c1\uc790")),
        ("\u7834\u640d\u7bb1\uff08\u7d14\uff09", called("\u7834\u640d\u7bb1", "\u7d14")),
        # No name of it: words stand after it, none before it, or it is one letter.
        ("Damaged crate (DC) by dock", called("DC")),
        ("(DC)", called("Damaged crate")),
        ("Damaged (D)", called("Damaged", "d")),
        # Another figure of those letters, which says what they stand for.
        (WORD, called("Days closed", "DC")),
        (WORD, called("Mean of days closed", "dc")),
        # A figure of the name is another, as it is of a word written without one.
        (WORD, called("Damaged crate per dock")),
        (WORD, called("Net damaged crate")),
        # Compared by the whole word, when its document was registered.
        ("Damaged crate", called("Damaged crate")),
        (WORD, called(WORD)),
        (WORD, called(WORD, "Damaged crate")),
    ],
)
def test_what_else_a_word_says_names_no_metric_here(word, named):
    assert MetricNames(known(named)).by_a_form(word) == []
    assert read(as_registered(rows_of(EITHER), word=word), named) == ([], [], [])


def test_each_metric_a_form_names_is_told_by_what_it_computes():
    whole, letters = called("Damaged crate"), called("Crates marked", "DC")
    letters = letters.model_copy(
        update={
            "id": f"{CRATE}.hurt",
            "filters": metric("hurt", "count", None, ("mark", "in", ["worn", "bad"])).filters,
        }
    )
    other = metric("other", "count", None, label="Days closed", synonyms=["DC"])
    assert MetricNames(known(whole, letters, other)).by_a_form(WORD) == [whole, letters]
    either = {"any_of": [of("mark", "=", "worn"), of("mark", "=", "bad")]}
    d = as_registered(rows_of(either))
    # One of them is the document's word, and the other counts fewer of the same rows.
    assert read(d, whole, letters, other) == (["hurt"], ["bad"], [])
    # One it was found equal to, against or pending of before is told no second time.
    before = d.model_copy(update={"equivalent": [whole.id]})
    assert read(before, whole, letters, other) == (["bad", "hurt"], [], [])
    lines = metric("lines", "count", None, at=LINE, label="Lines")
    before = d.model_copy(update={"metrics": [other.id], "pending": [lines.id]})
    assert read(before, whole, letters, other, lines) == (["hurt"], ["other", "bad"], ["lines"])


def test_what_its_calculation_does_not_tell_is_said_beside_the_metrics_answer():
    """A condition the document says nothing of is no other meaning, though the two structures
    differ by it."""
    held = called("Damaged crate").model_copy(
        update={"filters": metric("m", "count", None, ("kilos", "is not null", "null")).filters}
    )
    structure = structure_of(of("mark", "=", "bad"))
    d = as_registered(rows_of(of("mark", "=", "bad")), structure=structure)
    assert read(d, held) == ([], [], ["bad"])
    # With no calculation read of it, its structure tells: as when a document is registered.
    d.calculation = None
    assert read(d, held) == ([], ["bad"], [])
    assert read(d, called("Damaged crate")) == (["bad"], [], [])
    [found] = still_held(known(held), [d])
    assert "kilos" in found.reasons["yard.crate.bad"]
    # Read with all its document says of it and not held, its sentence by itself tells nothing.
    d.calculation = ReadCalculation(why="open")
    [found] = still_held(known(held), [d])
    assert (found.structure, found.read_as_words) == (None, True)
    assert (found.equivalent, found.metrics, found.pending) == ([], [], [held.id])
    # Another column of the same rows was measured then, and is not here.
    weighed = structure_of(of("mark", "=", "bad"), aggregation="sum", column="kilos")
    late = metric("bad", "sum", "late_h", ("mark", "=", "bad"), label="Damaged crate")
    assert read(as_registered(None, structure=weighed), late) == ([], [], ["bad"])


def test_a_metric_of_another_subject_or_beside_words_alone_is_left():
    """The same word of a table nothing joins is no second definition of it."""
    apart = metric("lines", "count", None, at="yard.code", label="Damaged crate")
    structure = structure_of(of("mark", "=", "bad"))
    marked = rows_of(of("mark", "=", "bad"))
    for form in (None, marked):
        assert read(as_registered(form, structure=structure), apart) == ([], [], [])
    joined = metric("lines", "count", None, at=LINE, label="Damaged crate")
    assert read(as_registered(marked, structure=structure), joined) == ([], [], ["lines"])
    assert read(as_registered(None), called("Damaged crate")) == ([], [], [])


@pytest.mark.parametrize(
    "question", ["How many damaged crates are there?", "What is the DC of this yard?"]
)
def test_a_question_computing_the_metric_is_asked_and_is_given_what_it_was(question):
    counted, other = called("Damaged crate"), called("Crates of the yard")
    d = as_registered(rows_of(EITHER), structure=structure_of(of("mark", "=", "bad")))
    view, before = given(known(counted), d, question), given(known(other), d, question)
    assert held_in(view) == held_in(before) and held_in(view)
    told = [[t.model_dump(exclude={"added_at"}) for t in x.terms] for x in (view, before)]
    assert told[0] == told[1]
    by_metric = wrote({"metric": counted.id})
    result, ran, _ = answered(view, question, by_metric)
    assert (result.status, ran) == ("needs_clarification", [])
    assert result.clarification.term == WORD and len(result.clarification.options) == 2
    # No metric's word, it is the document's: the rows its sentence was read as are not all.
    result, ran, _ = answered(before, question, by_metric)
    assert (result.status, ran) == ("not_answerable", [])
    # The document's, computed by its id, is asked of nowhere.
    [mine] = held_in(view)
    by_document = wrote({"aggregation": "count", "table": CRATE}, {"definition": mine})
    result, _, _ = answered(view, question, by_document)
    assert (result.status, result.rows) == ("answered", [["3"]]), result.message


def test_a_figure_is_told_from_another_of_the_same_column():
    longest = metric("late", "sum", "late_h", label="Hours late")
    most = figure_of({"aggregation": "max", "table": CRATE, "column": "late_h"})
    assert read(as_registered(most, word="Hours late (HL)"), longest) == ([], ["late"], [])
    every = figure_of({"aggregation": "sum", "table": CRATE, "column": "late_h"})
    assert read(as_registered(every, word="Hours late (HL)"), longest) == (["late"], [], [])
