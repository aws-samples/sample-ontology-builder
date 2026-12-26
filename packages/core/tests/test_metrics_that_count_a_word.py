"""A document's word beside a metric that counts what it names, called so in whatever language
(core.knowledge.metric_names): told by what the two count, with no list of what a
count is called. Synthetic tables and wording."""

import pytest
from test_metrics_by_a_form import as_registered
from test_metrics_told import (
    BAD,
    CRATE,
    EITHER,
    LINE,
    MANY,
    SAID,
    answered,
    figure_of,
    given,
    known,
    metric,
    of,
    rows_of,
    structure_of,
    wrote,
)

from core.knowledge.document_definitions import DocumentDefinition, still_held
from core.knowledge.metric_names import MetricNames
from core.knowledge.model import Concept, ConceptBinding, KnowledgeSnapshot, MetricKnowledge
from core.query.held import held_in

# What each language calls the rows, a count of all of them, the word, and a count of it.
CALLED = {
    "ko": ("상자", "전체 상자", "상자 개수", "파손 상자", "파손 상자 개수"),
    "en": ("Crate", "All crates", "crate tally", "Damaged crate", "Damaged crate tally"),
    "ja": ("箱", "全箱", "箱の数", "破損箱", "破損箱の数"),
    "de": ("Kiste", "Alle Kisten", "Kistenanzahl", "Defekte Kiste", "Defekte Kistenanzahl"),
}
LANGUAGES = pytest.mark.parametrize("language", list(CALLED))
WORD, COUNT_OF_IT = CALLED["ja"][3:]
ONE = rows_of(of("mark", "=", "bad"))


def yard(*metrics: MetricKnowledge, language: str = "ja", every: str = "") -> KnowledgeSnapshot:
    """The yard's knowledge in a language, with its count of every crate."""
    rows, label, synonym, *_ = CALLED[language]
    data = known(metric("every", "count", None, label=label, synonyms=[every or synonym]), *metrics)
    tables = [t.model_copy(update={"label": rows}) if t.id == CRATE else t for t in data.tables]
    return data.model_copy(update={"tables": tables})


def read(data: KnowledgeSnapshot, d: DocumentDefinition) -> tuple[list[str], ...]:
    """The metrics a question finds the definition to be, not to be, and pending of."""
    [found] = still_held(data, [d])
    assert (found.usable, found.read_as_words) == (d.usable, d.read_as_words)
    each = (found.equivalent, found.metrics, found.pending)
    return tuple([i.rpartition(".")[2] for i in x] for x in each)


@LANGUAGES
def test_a_count_of_what_a_word_names_is_beside_it_in_every_language(language):
    word, label = CALLED[language][3:]
    counted = BAD.model_copy(update={"label": label})
    data = yard(counted, language=language)
    assert read(data, as_registered(rows_of(EITHER), word=word)) == ([], ["bad"], [])
    assert read(data, as_registered(ONE, word=word)) == (["bad"], [], [])
    keyed = counted.model_copy(update={"aggregation": "count", "target_column": None})
    data = yard(keyed, language=language)
    assert read(data, as_registered(rows_of(EITHER), word=word)) == ([], ["bad"], [])


def test_what_counts_are_called_is_read_of_the_counts_of_every_row():
    counted = BAD.model_copy(update={"label": COUNT_OF_IT})
    d = as_registered(rows_of(EITHER), word=WORD)
    assert read(yard(counted), d) == ([], ["bad"], [])
    # No count of every row is called so, or it is one of some rows, or of a column's values.
    assert read(yard(counted, every="箱の全数"), d) == ([], [], [])
    for some in (
        metric("some", "count", None, ("seal", "=", "whole"), label="箱の数"),
        metric("some", "count_distinct", "seal", label="箱の数"),
        metric("some", "count", None, label="箱の数", divide_by=f"{CRATE}.every"),
    ):
        assert read(yard(counted, some, every="箱の全数"), d) == ([], [], [])
    # By another name of the rows: their concept's, not their table's.
    crate = Concept(
        name="case",
        label="ケース",
        bindings=[ConceptBinding(table=CRATE, columns=["crate_no"], identity=True)],
    )
    data = yard(counted, every="ケースの数").model_copy(update={"concepts": [crate]})
    assert read(data, d) == ([], ["bad"], [])


@pytest.mark.parametrize(
    "label, more",
    [
        # What follows the word is no count's name: another figure, or other rows.
        ("破損箱の重量", {"aggregation": "sum", "target_column": "kilos"}),
        ("破損箱の数", {"aggregation": "sum", "target_column": "kilos"}),
        ("破損箱以外の箱の数", {}),
        ("未確認の破損箱の数", {}),
        ("箱の数", {}),
        ("破損箱", {}),  # its own word, compared when its document was registered
        # It counts other things, or is a share.
        ("破損箱の数", {"table": LINE, "target_column": "line_no", "filters": []}),
        ("破損箱の数", {"target_column": "seal"}),
        ("破損箱の数", {"divide_by": f"{CRATE}.every"}),
        ("破損箱の数", {"status": "invalid"}),
    ],
)
def test_a_metric_that_does_not_count_what_the_word_names_is_none_of_it(label, more):
    counted = BAD.model_copy(update={"label": label, "name": "m"} | more)
    data, d = yard(counted), as_registered(rows_of(EITHER), word=WORD)
    assert MetricNames(data).counts(d) == ([counted.id] if "table" in more else [])
    assert read(data, d) == ([], [], [])


def test_one_not_told_is_said_nowhere():
    """Nothing says more of it than its name: a condition on what the other says nothing of, rows
    decided by those of another table, a word no calculation is held of."""
    narrower = BAD.model_copy(update={"label": COUNT_OF_IT})
    for form in (rows_of(of("seal", "=", "broken")), ONE | {"rows_in": [MANY]}):
        assert read(yard(narrower), as_registered(form, word=WORD)) == ([], [], [])
    words = as_registered(
        None, word=WORD, structure=structure_of(of("mark", "in", ["bad", "worn"]))
    )
    assert read(yard(narrower), words) == ([], [], [])
    assert MetricNames(yard(narrower)).counts(words) == []


def test_one_compared_with_it_before_is_told_no_second_time():
    counted = BAD.model_copy(update={"label": COUNT_OF_IT})
    d = as_registered(rows_of(EITHER), word=WORD)
    for held in ("equivalent", "metrics"):
        before = d.model_copy(update={held: [counted.id]})
        found = ["bad"] if held == "equivalent" else [], ["bad"] if held == "metrics" else [], []
        assert read(yard(counted), before) == found
    # Pending of one metric, and beside a count: each told or left by itself.
    other = metric("other", "sum", "kilos", label="別")
    before = d.model_copy(update={"pending": [other.id]})
    assert read(yard(counted, other), before) == ([], ["bad"], ["other"])


def test_a_word_that_is_a_count_is_told_by_what_it_counts():
    counted = BAD.model_copy(update={"label": COUNT_OF_IT})
    count = {"aggregation": "count", "table": CRATE}
    either = figure_of(count | {"filters": [EITHER]})
    assert read(yard(counted), as_registered(either, word=WORD)) == ([], ["bad"], [])
    one = figure_of(count | {"filters": [of("mark", "=", "bad")]})
    assert read(yard(counted), as_registered(one, word=WORD)) == (["bad"], [], [])
    weight = figure_of({"aggregation": "avg", "table": CRATE, "column": "kilos"})
    assert read(yard(counted), as_registered(weight, word=WORD)) == ([], [], [])


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_a_question_counting_by_the_metric_is_asked_which_is_meant(language):
    word, label = CALLED[language][3:]
    question = SAID[language][3]
    counted = BAD.model_copy(update={"label": label})
    structure = structure_of(of("mark", "=", "bad"))
    d = as_registered(rows_of(EITHER), word=word, structure=structure)
    view, before = (
        given(yard(m, language=language), d, question)
        for m in (counted, counted.model_copy(update={"label": "x"}))
    )
    assert held_in(view) == held_in(before) and held_in(view)
    told = [[t.model_dump(exclude={"added_at"}) for t in x.terms] for x in (view, before)]
    assert told[0] == told[1]
    by_metric = wrote({"metric": counted.id})
    result, ran, _ = answered(view, question, by_metric)
    assert (result.status, ran) == ("needs_clarification", [])
    assert result.clarification.term == word and len(result.clarification.options) == 2
    # No metric's word, it is the document's: the rows its sentence was read as are not all.
    result, ran, _ = answered(before, question, by_metric)
    assert (result.status, ran) == ("not_answerable", [])
