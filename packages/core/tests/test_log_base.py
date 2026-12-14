"""The base of a log a document's formula leaves unwritten, said in the answer (query/log_base):
the base is the writer's SQL's, never chosen by the code; that the document left it open, and
which one was used, is what a person reads."""

import sys
from datetime import date
from pathlib import Path as FilePath

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import ColumnKnowledge, TableKnowledge
from core.query.definition_choice import document_terms
from core.query.direct import answer_directly
from core.query.log_base import base_notes, sql_bases, unbased_log
from core.query.notes import KO
from core.query.told_parts import Told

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


def test_the_bases_are_read_from_the_sql_s_functions_in_order_of_first_use():
    sql = "SELECT LN(a), LOG10(b), LN(c), LOG2(d), LOG(3, e) FROM t"
    assert sql_bases(sql) == ["e", "10", "2", "3"]
    # A one-argument LOG's base is the engine's: not said, never guessed.
    assert sql_bases("SELECT LOG(a) FROM t") == []
    assert sql_bases("SELECT a / 2 FROM t") == []
    assert sql_bases("SELECT FROM WHERE") == []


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


def _answer(sql: str, definition: DocumentDefinition):
    class Writer(FakeModel):
        def converse(self, **request):
            self.spec = {"answerable": True, "sql": sql, "reason": "", "told_parts": []}
            return super().converse(**request)

    known = SNAPSHOT.model_copy(update={"tables": [*SNAPSHOT.tables, ARTICLES]})
    known._document_definitions = [definition]
    # As the question's pipeline reads them in: the documents' definitions its words say.
    read_in = known.model_copy(update={"terms": [*known.terms, *document_terms(known, QUESTION)]})
    read_in._document_definitions = [definition]
    known = read_in

    def run(table, sql, *checked):
        return QueryResult(["article_id", "lls"], [["a1", "2.3"]], 0)

    return answer_directly(
        QUESTION, known, client=Writer({}), model_id="m", run_sql=run, today=date(2026, 9, 30)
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
