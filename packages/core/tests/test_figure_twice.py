"""One calculation shown as two figures under two names (core.query.figure_twice): found on a
reading that ran, told its writer once, and never the answer where it stays. The boat yard of
test_empty_items, and the films of test_defined_concepts for a concept a person defined."""

import sys
from pathlib import Path as FilePath

import pytest

from core.query.answer import FIGURE_TWICE
from core.query.asked_words import asked as asked_words
from core.query.figure_twice import pairs, sent_back
from core.query.path import Path, PathAnswer
from core.query.spec import QuerySpec

sys.path.insert(0, str(FilePath(__file__).parent))
import test_defined_concepts as films
from test_empty_items import KNOWN
from test_left_empty_told import Writes, by_spec

ASKED = "The hours of labour by kind, of the jobs that were rigged and of the others?"
HULL = {"table": "yard.jobs", "column": "kind", "op": "=", "value": "hull"}


def labour(label: str, **extra) -> dict:
    made = {"table": "yard.jobs", "aggregation": "sum", "column": "labour", "label": label}
    return made | extra


def spec(*measures: dict, **extra) -> dict:
    by = [{"table": "yard.jobs", "column": "kind", "label": "kind"}]
    return {"answerable": True, "measures": [*measures], "dimensions": by} | extra


RIGGED = {"table": "yard.jobs", "column": "rig", "op": "is not null"}
OTHERS = {"none_of": [RIGGED]}
# What tells the two apart is only a word beside each: a word of nobody's definition.
LOST = spec(labour("rigged", used_terms=["rigged"]), labour("others", excluded_terms=["rigged"]))
APART = spec(labour("rigged", filters=[RIGGED]), labour("others", filters=[OTHERS]))
SAME = [["hull", "1990.0", "1990.0"], ["mast", "850.0", "850.0"]]


def found(written: dict, rows=SAME, known=KNOWN) -> list[tuple[str, str]]:
    return pairs(known, QuerySpec.model_validate(written), rows)


def test_two_names_of_one_calculation_are_a_pair():
    assert found(LOST) == [("rigged", "others")]
    assert found(spec(labour("a"), labour("b"))) == [("a", "b")]
    # Each two of three, as they are written; the one between them another figure.
    hull = labour("hull", filters=[HULL])
    three = [["hull", "7", "5", "7", "7"]]
    four = spec(labour("a"), hull, labour("b"), labour("c"))
    assert found(four, three) == [("a", "b"), ("a", "c"), ("b", "c")]


@pytest.mark.parametrize(
    "other",
    [
        labour("b", filters=[HULL]),
        labour("b", aggregation="avg"),
        labour("b", column="rig"),
        labour("b", decimals=1),
        labour("b", stated=[0]),
        {"table": "yard.jobs", "aggregation": "count", "label": "b"},
    ],
    ids=["condition", "calculation", "column", "decimals", "threshold", "count"],
)
def test_figures_made_in_two_ways_are_none_even_where_their_numbers_are_the_same(other):
    assert found(spec(labour("a"), other)) == []


def test_nor_is_a_pair_told_where_no_row_shows_it():
    assert found(LOST, []) == found(LOST, [*SAME, ["1990.0"]]) == []
    assert found(spec(labour("a"))) == []
    # Rows that tell them apart after all: the spec does not say everything they are made by.
    assert found(LOST, [["hull", "1", "1"], ["mast", "1", "2"]]) == []


def test_a_concept_a_person_defined_tells_two_figures_apart():
    """The code counts by it, or outside of it: a word that is a condition."""
    count = {"table": "x.films", "aggregation": "count"}
    one, two, whole = (
        count | {"label": "long", "used_terms": ["장편 영화"]},
        count | {"label": "short", "excluded_terms": ["장편 영화"]},
        count | {"label": "all"},
    )

    def of(*measures) -> list[tuple[str, str]]:
        read = QuerySpec.model_validate({"answerable": True, "measures": [*measures]})
        return pairs(films.KNOWN, read, [["2", "2"]])

    assert of(one, two) == of(one, whole) == of(two, whole) == []
    assert of(one, one | {"label": "feature"}) == [("long", "feature")]
    dear = count | {"label": "dear", "used_terms": ["프리미엄 영화"]}
    assert of(one, dear) == []
    # A word that is no concept of theirs is no condition.
    assert of(one | {"used_terms": ["긴 것"]}, whole) == [("long", "all")]


def test_its_writer_is_told_which_two_and_what_a_word_beside_a_figure_does_not_do():
    said = sent_back([("rigged", "others"), ("a", "b")])
    assert "'rigged' = 'others', 'a' = 'b'" in said
    assert '{"definition": id}' in said and "none_of" in said and "used_terms" in said
    assert sent_back([]) == ""


def retried(answer) -> list[str]:
    return [n.code for n in answer.notes if "retried" in n.code]


def test_the_writer_is_told_once_and_writes_what_tells_them_apart():
    engine = Writes(LOST, APART)
    got = by_spec(engine, asked=ASKED)
    assert (got.status, got.engine, len(engine.asked)) == ("answered", "queryspec", 2)
    assert engine.told == [sent_back([("rigged", "others")])]
    assert retried(got) == ["answer.retried_figure_twice"]
    assert all(row[1] != row[2] for row in got.rows)


def test_kept_it_goes_to_the_path_after_it():
    later = PathAnswer(
        status="answered", sql="SELECT 1 AS n", columns=["n"], column_types=["bigint"], rows=[["1"]]
    )
    engine = Writes(LOST)
    got = by_spec(engine, asked=ASKED, later=[Path("direct", lambda *_: later)])
    assert (got.status, got.engine, got.rows) == ("answered", "direct", [["1"]])
    assert len(engine.asked) == 2
    [passed] = got.fallthrough
    assert (passed.engine, passed.kind, passed.code) == ("queryspec", "doubted", FIGURE_TWICE)


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_and_is_refused_in_the_readers_words_where_no_path_answers(language):
    got = by_spec(Writes(LOST), asked=ASKED, response_language=language)
    assert (got.status, got.rows) == ("not_answerable", [])
    said = asked_words("figure_twice", options="", word="rigged", own="others", language=language)
    assert got.refusal.code == "review.figure"
    assert got.refusal.params == {"stated": "others", "problem": said}


def test_a_question_of_one_figure_asked_by_two_names_keeps_one():
    engine = Writes(LOST, spec(labour("labour")))
    got = by_spec(engine, asked="What were the labour and the work billed, by kind?")
    assert (got.status, got.columns, len(engine.asked)) == ("answered", ["kind", "labour"], 2)


def test_a_spec_written_before_is_run_as_it_was():
    engine = Writes(LOST, replayed=True)
    got = by_spec(engine, asked=ASKED)
    assert (got.status, got.engine, len(engine.asked)) == ("answered", "queryspec", 1)
    assert retried(got) == []
