"""What a person reads over the columns a SPARQL named by its variables (query/headings.py): its
writer's words for them, else the label of the stored column one shows, else the question's own
words for it; the columns stay named as the SQL returns them. Synthetic: the trips of a ferry."""

import json
import sys
from datetime import date
from pathlib import Path as FilePath

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.model import KnowledgeSnapshot
from core.query.answer import Answer, answer
from core.query.asked_words import READER
from core.query.headings import LONGEST, by_variable, headed
from core.query.path import Path, PathAnswer
from core.query.sparql import tool_spec

sys.path.insert(0, str(FilePath(__file__).parent))
from test_asked_outputs import out
from test_doubted_sql_again import Model
from test_query_semantics import column, table

PIER = column("pier_no", "varchar", "identifier")
PIER.label = "선착장 번호"
NAME = column("pier_nm", "varchar", "dimension")
NAME.label = "Pier"
KNOWN = KnowledgeSnapshot(
    project_id="p", version=1, created_at="2026-01-01T00:00:00Z", joins=[], metrics=[], concepts=[],
    tables=[table("sea.trips", [PIER, NAME, column("riders", "bigint", "measure")], label="Trip")],
    code_domains=[], analysis_runs=[], base_language="ko",
)  # fmt: skip
SQL = (
    'SELECT CAST(t.pier_no AS VARCHAR) AS "pn", t.pier_nm AS "nm", '
    'AVG(CAST(t.riders AS DOUBLE)) AS "avg_r" FROM sea.trips t GROUP BY 1, 2'
)
COLUMNS = ["pn", "nm", "avg_r"]


@pytest.fixture(autouse=True)
def reader():
    token = READER.set("ko")
    yield
    READER.reset(token)


def heads(*outputs, columns=COLUMNS, sql=SQL, **written):
    return headed(KNOWN, sql, columns, outputs, written)


def test_the_writer_s_words_head_each_column_it_has_them_for():
    written = by_variable(COLUMNS, ["선착장", " 선착장 이름。", "하루 평균\n탑승객?"])
    assert headed(KNOWN, SQL, COLUMNS, [], written) == {
        "pn": "선착장",
        "nm": "선착장 이름",
        "avg_r": "하루 평균 탑승객",
    }
    # A sign of what it counts in is no end of a sentence.
    assert heads(avg_r="탑승률 %")["avg_r"] == "탑승률 %"
    assert heads(avg_r="FAQ")["avg_r"] == "FAQ"
    # As long as a heading is; one word more is the question.
    assert heads(avg_r="가" * LONGEST)["avg_r"] == "가" * LONGEST
    assert "avg_r" not in heads(avg_r="가" * (LONGEST + 1))
    # A column that has words already keeps them, though they begin as a name of code does.
    assert "pn (%)" not in heads(columns=["pn (%)", "nm", "avg_r"], **{"pn (%)": "선착장"})
    # Of another number of columns, which is of which is not told.
    assert by_variable(COLUMNS, ["선착장", "평균"]) == {}


def test_without_them_a_stored_column_is_headed_by_its_label_and_the_rest_by_the_question():
    asked = [out("선착장별", "pn"), out("선착장 이름도", "nm"), out("평균 탑승객은", "avg_r")]
    # "Pier" is no Korean reader's word: that one is headed as it was asked for.
    named = {"pn": "선착장 번호", "nm": "선착장 이름도", "avg_r": "평균 탑승객은"}
    assert heads(*asked) == named
    READER.set("en")
    assert heads(*asked) == {"pn": "선착장별", "nm": "Pier", "avg_r": "평균 탑승객은"}
    READER.set("ko")
    # Said of one alone, the others are headed as they would be.
    assert heads(*asked, avg_r="평균") == {**named, "avg_r": "평균"}
    # An SQL that is not read says nothing of what is stored.
    assert heads(*asked, sql="not a query (")["pn"] == "선착장별"


def test_words_that_would_head_two_columns_head_neither():
    both = "선착장별 평균 탑승객"
    # One has its label: the words are the other's alone.
    assert heads(out(both, "pn"), out(both, "avg_r")) == {"pn": "선착장 번호", "avg_r": both}
    assert heads(out(both, "nm"), out(both, "avg_r")) == {"pn": "선착장 번호"}
    # The writer's own, twice, and one that another column is named by.
    assert heads(pn="값", avg_r="값") == {"pn": "값"}
    assert heads(columns=["pn", "선착장 번호"]) == {}
    # Two things asked of one column: which of the two it is headed by is not told.
    assert "avg_r" not in heads(out("평균", "avg_r"), out("탑승객", "avg_r"))


def test_a_column_named_in_words_or_named_twice_keeps_its_name():
    assert heads(columns=["선착장", "avg_r"], avg_r="평균", 선착장="x") == {"avg_r": "평균"}
    assert heads(columns=["n", "n"], n="평균") == {}
    assert heads(columns=["n"], n="  ") == heads(columns=["n"], n="평" * (LONGEST + 1)) == {}
    assert heads(columns=["n"], n="평" * LONGEST) != {}


def test_a_name_or_a_kind_shown_beside_one_is_headed_as_it_is():
    columns = ["pn", "pn 이름", "pn identifier", "avg_r"]
    assert heads(columns=columns, pn="선착장") == {
        "pn": "선착장",
        "pn 이름": "선착장 이름",
        "pn identifier": "선착장 식별자",
    }


def test_the_writer_is_asked_for_them_once_the_query_is_written():
    fields = [*tool_spec(KNOWN)["toolSpec"]["inputSchema"]["json"]["properties"]]
    assert fields.index("headings") == fields.index("sparql") + 1


# As the answer is given.


def answered(engine, **said) -> Answer:
    given = PathAnswer(
        status="answered", sql=SQL, columns=COLUMNS, rows=[["P1", "동쪽", "12.5"]],
        outputs=[out("평균", "avg_r")], **said,
    )  # fmt: skip
    return answer(
        "선착장별 하루 평균 탑승객", KNOWN, client=Model([], []), model_id="m",
        run_sql=lambda *_: QueryResult([], [], 0), today=date(2026, 1, 9),
        later=[Path(engine, lambda *_: given)],
    )  # fmt: skip


def test_an_answer_keeps_what_heads_its_columns_beside_the_names_its_sql_returns():
    headings = {"pn": "선착장", "nm": "이름", "avg_r": "하루 평균 탑승객"}
    found = answered("ontop", headings=headings)
    assert (found.status, found.columns, found.headings) == ("answered", COLUMNS, headings)
    kept = json.loads(found.model_dump_json())
    assert kept["columns"] == COLUMNS and Answer.model_validate(kept).headings == headings
    # Whose writer said none: its record of what was asked, and the labels.
    assert answered("ontop").headings == {"pn": "선착장 번호", "avg_r": "평균"}
    # An SQL's own are words already, and nothing is kept of them.
    plain = answered("direct")
    assert plain.columns == COLUMNS and "headings" not in json.loads(plain.model_dump_json())
