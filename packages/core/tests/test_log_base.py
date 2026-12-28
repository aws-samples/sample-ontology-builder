"""The base of a log a document's formula leaves unwritten, said in the answer (query/log_base):
the base is the writer's SQL's, never chosen by the code; that the document left it open, and
which one was used, is what a person reads."""

import sys
from datetime import date
from pathlib import Path as FilePath

import pytest
import sqlglot
from sqlglot import exp

from core.analysis.athena import QueryResult
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import ColumnKnowledge, TableKnowledge
from core.query.answer import answer
from core.query.definition_choice import document_terms
from core.query.direct import answer_directly
from core.query.log_base import (
    base_notes,
    computed_bases,
    sql_bases,
    unbased_log,
    written_bases,
)
from core.query.notes import KO
from core.query.row_cap import at_most
from core.query.spec import Expression
from core.query.told_parts import Told
from core.sqltree import render

sys.path.insert(0, str(FilePath(__file__).parent))
from test_query import SNAPSHOT, FakeModel


@pytest.mark.parametrize(
    ("formula", "unbased"),
    [
        ("ARS = \\frac{wordlen}{\\log(wordlen)}", True),
        ("ARS = wordlen / \\log wordlen", True),
        ("ARS = wordlen / log(wordlen)", True),
        ("ARS = wordlen / \\log_{10}(wordlen)", False),
        ("ARS = wordlen / \\log_2 wordlen", False),
        ("ARS = wordlen / \\ln(wordlen)", False),
        ("ARS = wordlen / \\lg(wordlen)", False),
        # A name holding the letters is no log.
        ("ARS = backlog(wordlen) + catalog_size", False),
        ("ARS = wordlen / 2", False),
        ("", False),
    ],
)
def test_a_log_is_unbased_only_where_its_base_is_not_written(formula, unbased):
    assert unbased_log(formula) is unbased


@pytest.mark.parametrize(
    ("written", "again"),
    [
        ("SELECT LOG10(b) FROM t", "SELECT LOG10(b) FROM t"),
        ("SELECT LOG(10, b) FROM t", "SELECT LOG10(b) FROM t"),
        ("SELECT LOG10(LOG10(b) + 1) FROM t", "SELECT LOG10(LOG10(b) + 1) FROM t"),
        ("SELECT a FROM t WHERE LOG10(b) >= 3", "SELECT a FROM t WHERE LOG10(b) >= 3"),
        # Of another base, of none written, and of one a column gives: as they are.
        ("SELECT LOG(2, b), LOG2(b), LN(b) FROM t", "SELECT LOG(2, b), LOG(2, b), LN(b) FROM t"),
        ("SELECT LOG(a, b), LOG(b) FROM t", "SELECT LOG(a, b), LOG(b) FROM t"),
        ("SELECT LOG(10.5, b) FROM t", "SELECT LOG(10.5, b) FROM t"),
    ],
)
def test_a_logarithm_of_ten_is_written_again_as_the_one_the_engine_has(written, again):
    """Trino's LOG(10, 1000) is one natural logarithm divided by another, 2.9999999999999996, and
    its LOG10(1000) is 3: read and written again, LOG10 became the other."""
    tree = sqlglot.parse_one(written, read="trino")
    before = tree.sql(dialect="trino")
    assert render(tree) == again
    assert tree.sql(dialect="trino") == before  # what was given is not changed


def test_a_logarithm_that_is_all_there_is_is_written_so_too():
    [log] = sqlglot.parse_one("SELECT LOG10(b) FROM t", read="trino").find_all(exp.Log)
    assert render(log) == "LOG10(b)"


def test_a_capped_query_keeps_its_logarithm():
    sql = "SELECT a, LOG10(b) AS s FROM t WHERE LOG10(b) >= 3 ORDER BY 2 DESC"
    assert " ".join(at_most(sql, 5).split()) == f"{sql} LIMIT 5"


def test_the_bases_are_read_from_the_sql_s_functions_in_order_of_first_use():
    sql = "SELECT LN(a), LOG10(b), LN(c), LOG2(d), LOG(3, e) FROM t"
    assert sql_bases(sql) == ["e", "10", "2", "3"]
    # A one-argument LOG's base is the engine's: not said, never guessed.
    assert sql_bases("SELECT LOG(a) FROM t") == []
    assert sql_bases("SELECT a / 2 FROM t") == []
    assert sql_bases("SELECT FROM WHERE") == []


@pytest.mark.parametrize(
    ("words", "bases"),
    [
        ("S = \\ln(w)", {"e"}),
        ("S = ln w + LN(v)", {"e"}),
        ("S = \\log_{10}(w)", {"10"}),
        ("S = \\log_{ 10 } w", {"10"}),
        ("S = log10(w) - log_2(v)", {"10", "2"}),
        ("S = log₂(w)", {"2"}),
        ("S = \\log_e(w)", {"e"}),
        ("S = \\lg(w)", {"10"}),
        ("S = LOG(3, w)", {"3"}),
        # Written with none, or within a name: none is told.
        ("S = \\log(w)", set()),
        ("S = log(w)", set()),
        ("S = \\log 2w", set()),
        ("S = catalog10 + kiln(w) + log_entries", set()),
        ("", set()),
    ],
)
def test_the_bases_words_write(words, bases):
    assert written_bases(words) == bases


def test_the_bases_a_calculation_is_made_of():
    def of(name: str, e: dict, **by) -> dict:
        return {"applied": {"name": name, "of": e, **by}}

    def over(above: dict, below: dict) -> dict:
        return {"op": "/", "left": above, "right": below}

    w, v = ({"column": {"table": "dw.articles", "column": c}} for c in ("w", "v"))
    for made, bases in (
        (of("ln", w), {"e"}),
        (over(of("log10", w), of("log2", of("ln", v))), {"10", "2", "e"}),
        # One divided by another is the same to any base, and by a number's, to that number.
        (over(of("ln", w), of("ln", v)), set()),
        (over(of("ln", w), of("ln", {"number": 3})), {"3"}),
        (over(of("ln", of("log2", w)), of("ln", v)), {"2"}),
        (of("exp", of("power", w, by={"number": 0.3})), set()),
        (over(of("exp", w), of("exp", v)), set()),
        (w, set()),
    ):
        assert computed_bases(Expression.model_validate(made)) == bases, made
    assert computed_bases() == set()


def test_a_note_per_base_only_where_a_definition_in_hand_leaves_its_base_open():
    open_base = Told("ARS", "Average Readability Score", formula="ARS = w / \\log(w)")
    written = Told("ARS", "Average Readability Score", formula="ARS = w / \\log_{10}(w)")
    sql = "SELECT LN(w), LOG10(w) FROM t"
    got = base_notes([open_base], sql)
    assert [n.code for n in got] == ["answer.log_base_e", "answer.log_base"]
    assert got[0].text == KO["answer.log_base_e"]
    assert "밑이 10인" in got[1].text
    assert base_notes([written], sql) == []
    assert base_notes([], sql) == []
    assert base_notes([open_base], "SELECT w FROM t") == []


ARTICLES = TableKnowledge(
    id="dw.articles",
    source_id="s",
    database="dw",
    name="articles",
    role="dimension",
    columns=[
        ColumnKnowledge(name="article_id", type="string", role="identifier"),
        ColumnKnowledge(name="wordlen", type="double", role="measure"),
    ],
)
SCORE = DocumentDefinition(
    word="Length Log Score (LLS)",
    meaning="LLS is the log of an article's word length",
    formula="LLS = \\log(wordlen)",
    document_id="doc-1",
    document_name="guide",
    named=[("dw.articles", "wordlen")],
)
QUESTION = "Show each article with its Length Log Score."


def _read_in(definition: DocumentDefinition):
    """The knowledge as the question's pipeline reads a document's definition into it: the
    definitions the question's words say."""
    known = SNAPSHOT.model_copy(update={"tables": [*SNAPSHOT.tables, ARTICLES]})
    known._document_definitions = [definition]
    read_in = known.model_copy(update={"terms": [*known.terms, *document_terms(known, QUESTION)]})
    read_in._document_definitions = [definition]
    return read_in


def _answer(sql: str, definition: DocumentDefinition):
    class Writer(FakeModel):
        def converse(self, **request):
            self.spec = {"answerable": True, "sql": sql, "reason": "", "told_parts": []}
            return super().converse(**request)

    def run(table, sql, *checked):
        return QueryResult(["article_id", "lls"], [["a1", "2.3"]], 0)

    return answer_directly(
        QUESTION,
        _read_in(definition),
        client=Writer({}),
        model_id="m",
        run_sql=run,
        today=date(2026, 9, 30),
    )


def test_a_direct_answer_says_the_base_its_sql_used_for_a_log_the_document_left_open():
    got = _answer("SELECT a.article_id, LN(a.wordlen) AS lls FROM dw.articles AS a", SCORE)
    assert got.status == "answered"
    assert KO["answer.log_base_e"] in got.notes
    common = _answer("SELECT a.article_id, LOG10(a.wordlen) AS lls FROM dw.articles AS a", SCORE)
    assert any("밑이 10인" in n for n in common.notes)
    # The document writing its base: nothing to say.
    based = SCORE.model_copy(update={"formula": "LLS = \\log_{10}(wordlen)"})
    said = _answer("SELECT a.article_id, LOG10(a.wordlen) AS lls FROM dw.articles AS a", based)
    assert not any("log의 밑" in n for n in said.notes)


def _computed(name: str, definition: DocumentDefinition):
    """The same question answered by a spec, whose logarithm is `name`."""
    each = {"table": "dw.articles", "column": "article_id", "label": "article"}
    of = {"column": {"table": "dw.articles", "column": "wordlen"}}
    log = {"table": "dw.articles", "aggregation": "max", "label": "LLS"}
    log |= {"expression": {"applied": {"name": name, "of": of}}}
    return answer(
        QUESTION,
        _read_in(definition),
        client=FakeModel({"answerable": True, "measures": [log], "dimensions": [each]}),
        model_id="m",
        run_sql=lambda table, sql, *checked: QueryResult(["d0", "m0"], [["a1", "2.3"]], 0),
        today=date(2026, 9, 30),
    )


def test_an_answer_of_a_spec_says_the_base_too():
    got = _computed("ln", SCORE)
    assert (got.status, got.spec.measures[0].expression.applied.name) == ("answered", "ln")
    assert KO["answer.log_base_e"] in [n.text for n in got.notes]
    assert any("밑이 10인" in n.text for n in _computed("log10", SCORE).notes)
    based = SCORE.model_copy(update={"formula": "LLS = \\log_{10}(wordlen)"})
    assert not any("log의 밑" in n.text for n in _computed("log10", based).notes)
