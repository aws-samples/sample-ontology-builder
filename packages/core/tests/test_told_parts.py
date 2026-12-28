"""A definition in hand (a person's answer to what was asked back, a document's definition
of a word the question says) reaches the SQL whole (query/told_parts.py): every number it
writes, every column a document names and every part the writer says it applied are held
to the SQL by code; the writer is sent back once told exactly what is missing, and what
is still missing, or not applied and why, is said in the answer's notes."""

import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path as FilePath

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.document_definitions import (
    DocumentDefinition,
    ReadCalculation,
    newest_readings,
)
from core.knowledge.model import TermKnowledge, TermRef
from core.query import direct
from core.query.answer import answer
from core.query.asked_outputs import AskedOutput
from core.query.direct import answer_directly
from core.query.path import Path, PathAnswer
from core.query.spec import Condition, Dimension, Measure, QuerySpec
from core.query.terms import with_words
from core.query.told_parts import (
    TOLD_UNHELD,
    Told,
    ToldPart,
    Unheld,
    in_hand,
    numbers,
    quoted,
    reply_of,
    said,
    spec_unheld,
    stated,
    told_with,
    unheld,
)

sys.path.insert(0, str(FilePath(__file__).parent))
from test_query import SNAPSHOT, FakeModel, result_rows, told

REPLY = (
    "Big spenders are sales whose amount is above 500. Group them by country, and show the "
    "average amount as its own column."
)
BIG = Told("big spenders", REPLY)
HELD = (
    'SELECT t.country_cd AS "country", AVG(t.amt) AS "average amount" FROM dw.sales AS t '
    "WHERE t.amt > 500 GROUP BY t.country_cd"
)
UNFILTERED = (
    'SELECT t.country_cd AS "country", AVG(t.amt) AS "average amount" FROM dw.sales AS t '
    "GROUP BY t.country_cd"
)


def test_the_numbers_a_definition_writes_are_read_by_their_digits_alone():
    assert numbers("above 5%, 0.15 g/m², 1,000 rows; from -5 to 30-day, x2 t0") == [
        5.0,
        0.15,
        1000.0,
        30.0,
    ]
    assert numbers("2025-04-01") == [2025.0, 4.0, 1.0]


def test_a_number_a_definition_writes_that_the_sql_holds_nowhere_is_unheld():
    found = unheld([BIG], [], UNFILTERED)
    assert [(u.kind, u.missing) for u in found] == [("number", "500")]
    assert found[0].words == "Big spenders are sales whose amount is above 500."
    assert unheld([BIG], [], HELD) == []


def test_a_part_the_writer_lists_holds_its_own_values_as_the_sql_writes_them():
    # 5% of a column holding a fraction is 0.05 in the SQL: the part's values, not its words.
    share = Told("thin margin", "A thin margin is a margin under 5%.")
    sql = "SELECT COUNT(*) FROM dw.sales AS t WHERE t.amt < 0.05"
    part = ToldPart(quote="a margin under 5%", applied=True, values=["0.05"])
    assert unheld([share], [part], sql) == []
    assert [u.kind for u in unheld([share], [], sql)] == ["number"]


def test_a_day_a_person_said_tells_no_rows_apart_is_nothing_the_sql_must_hold():
    """Where its words write it, and nowhere else (in_force.to_hold)."""
    words = "It holds from 1 May 2031. Big spenders are sales of 1 item or more, out by 2 June."
    day = "1 May 2031"
    asked = Told("big spenders", words, document=True)
    left = Told("big spenders", words, document=True, held_to=words.replace(day, " " * len(day)))
    clause = ToldPart(quote="holds from 1 may  2031", applied=True, values=["2031-05-01"])

    def lacking(told_, *parts, sql=UNFILTERED):
        return [(u.kind, u.missing, u.words) for u in unheld([told_], parts, sql)]

    since, said_in = words.split(". ")
    assert lacking(asked) == [
        *(("number", n, f"{since}.") for n in ("1", "2031")), ("number", "2", said_in),
    ]  # fmt: skip
    assert lacking(left) == [("number", n, said_in) for n in ("1", "2")]
    # A part the writer says of that day asks for none, nor does it hold the other condition's 1.
    two = " WHERE t.amt > 2"
    assert lacking(asked, clause, sql=UNFILTERED.replace(" GROUP", f"{two} GROUP")) == [
        ("part", "1, 2031", clause.quote)
    ]
    assert lacking(left, clause, sql=UNFILTERED.replace(" GROUP", f"{two} GROUP")) == [
        ("number", "1", said_in)
    ]
    both = UNFILTERED.replace(" GROUP", f"{two} AND t.qty >= 1 GROUP")
    assert lacking(left, clause, sql=both) == lacking(left, sql=both) == []
    # Of a part said not applied, its own words are shown.
    declined = clause.model_copy(update={"applied": False, "why_not": "every row counts"})
    assert lacking(left, declined, sql=both) == [("declined", "", clause.quote)]
    # Any other part is read as it is quoted.
    other = ToldPart(quote="sales of 1 item or more", applied=True)
    assert lacking(left, other, sql=UNFILTERED.replace(" GROUP", f"{two} GROUP")) == [
        ("part", "1", other.quote)
    ]


def test_a_part_said_applied_whose_output_or_column_the_sql_lacks_is_unheld():
    shown = ToldPart(
        quote="show the average amount as its own column",
        applied=True,
        output="average amount",
        columns=["amt"],
    )
    no_output = 'SELECT t.country_cd AS "country" FROM dw.sales AS t WHERE t.amt > 500'
    found = unheld([BIG], [shown], no_output)
    assert [(u.kind, u.missing) for u in found] == [("part", "average amount")]
    assert unheld([BIG], [shown], HELD) == []


def test_a_part_the_writer_declines_is_said_with_its_reason_and_its_numbers_are_its_own():
    declined = ToldPart(
        quote="Big spenders are sales whose amount is above 500.",
        applied=False,
        why_not="no amount column",
    )
    found = unheld([BIG], [declined], UNFILTERED)
    assert [(u.kind, u.why) for u in found] == [("declined", "no amount column")]
    assert found[0].note().code == "told.declined"


def test_a_part_quoted_from_no_definition_in_hand_is_not_read():
    invented = ToldPart(quote="amount above 500", applied=False, why_not="x")
    assert [u.kind for u in unheld([BIG], [invented], UNFILTERED)] == ["number"]


def test_a_column_a_document_names_that_the_sql_never_reads_is_unread():
    formula = Told("margin score", "Margin score is amt times 2.", columns=("amt",))
    assert [(u.kind, u.missing) for u in unheld([formula], [], "SELECT 2 FROM dw.sales")] == [
        ("column", "amt")
    ]
    # A JSON field read by its path reads its column's field.
    field = Told("tier", "Tier is the engagement field.", columns=("engagement",))
    sql = "SELECT JSON_EXTRACT_SCALAR(t.details, '$.engagement') FROM dw.sales AS t"
    assert unheld([field], [], sql) == []


def test_a_number_of_the_word_itself_is_its_name_no_condition():
    top = Told("top 10 countries", "The top 10 countries by amount.")
    assert unheld([top], [], "SELECT t.country_cd FROM dw.sales AS t") == []


def test_a_number_a_read_columns_name_or_description_writes_is_the_columns_own():
    from test_query_semantics import column, snapshot, table

    catalog = snapshot(
        [
            table(
                "dw.readings",
                [
                    column("id", "string", "identifier"),
                    column("swing48h", "double", "measure"),
                    column("drift", "double", "measure", description="Drift over 7 days"),
                ],
            )
        ]
    )
    rated = Told("unstable", "Unstable is a 48-hour swing plus the 7-day drift above 3.")
    sql = "SELECT id FROM dw.readings AS r WHERE r.swing48h + r.drift > 3"
    assert unheld([rated], [], sql, catalog) == []
    # Without the catalog, or a column the SQL does not read, the numbers are unheld.
    assert [u.missing for u in unheld([rated], [], sql)] == ["48", "7"]
    other = "SELECT id FROM dw.readings AS r WHERE r.swing48h > 3"
    assert [u.missing for u in unheld([rated], [], other, catalog)] == ["7"]
    # The threshold itself is still held to the SQL.
    loose = "SELECT id FROM dw.readings AS r WHERE r.swing48h + r.drift > 0"
    assert [u.missing for u in unheld([rated], [], loose, catalog)] == ["3"]


def test_the_person_s_own_words_are_read_beside_the_reading_of_them():
    meaning = with_words("Sales over 500.", REPLY)
    assert reply_of(meaning) == REPLY
    assert reply_of("Sales over 500.") == "Sales over 500."
    with told_with([{"term": "big spenders", "meaning": meaning}]):
        assert in_hand(SNAPSHOT) == [BIG]
    assert in_hand(SNAPSHOT) == []


def _documented():
    term = TermKnowledge(
        term="margin score",
        meaning="자료 기준(미승인), 문서 'guide'의 정의(식): Margin score is amt times 2.",
        refers=[TermRef(table="dw.sales", column="amt")],
        source="document:doc-1",
        added_by="document",
        added_at=datetime.now(UTC),
    )
    known = SNAPSHOT.model_copy(update={"terms": [*SNAPSHOT.terms, term]})
    known._document_definitions = [
        DocumentDefinition(
            word="margin score", meaning="Margin score is amt times 2.", document_id="doc-1"
        )
    ]
    return known


def test_a_document_s_definition_read_in_as_the_question_s_term_is_in_hand_in_its_own_words():
    assert in_hand(_documented()) == [
        Told("margin score", "Margin score is amt times 2.", columns=("amt",), document=True)
    ]
    assert in_hand(_documented(), documents=False) == []


def _unheld_numbers(known, **extra) -> list[object]:
    notes = said(known, "SELECT SUM(amt) / 2 FROM dw.sales", **extra)
    return [n.params["number"] for n in notes if n.code == "told.number_unheld"]


SHARE = r"Margin score = \frac{amt}{500} \times 100"


@pytest.mark.parametrize(
    "meaning, formula",
    [
        ("Margin score is amt / 500 \u00d7 100.", ""),
        ("Margin score is 100 * amt / 500.", ""),
        (r"Margin score is $\frac{amt}{500} \times 100\%$.", ""),
        ("Margin score is amt / 500 x 100", ""),
        # Its words write no sign: its formula does, as the code reads it.
        ("Margin score is amt over 500 times 100.", SHARE),
    ],
)
def test_the_100_a_document_s_percentage_multiplies_by_is_held_by_a_share_shown_as_one(
    meaning, formula
):
    # An answer showing its share as a percentage holds the document's 100, though its SQL
    # keeps the fraction. Another number of the document is said unheld all the same, and so
    # is the 100 where nothing is shown as a percentage.
    known = _documented()
    known._document_definitions[0].meaning = meaning
    known._document_definitions[0].formula = formula
    assert sorted(_unheld_numbers(known)) == ["100", "500"]
    assert _unheld_numbers(known, percentages=True) == ["500"]
    # A person's own 100 is said as before: theirs to be told of.
    with told_with([{"term": "big spenders", "meaning": "Those paying 100 or more."}]):
        assert _unheld_numbers(known, percentages=True) == ["100", "500"]


def test_the_100_a_calculation_multiplies_by_is_read_of_it_too():
    known = _documented()
    d = known._document_definitions[0]
    d.meaning = "Margin score is the share of the amount, times 100."
    assert _unheld_numbers(known, percentages=True) == ["100"]
    amount = {"column": {"table": "dw.sales", "column": "amt"}}
    d.calculation = ReadCalculation(
        held={"measures": [{"expression": {"op": "*", "left": {"number": 100.0}, "right": amount}}]}
    )
    assert _unheld_numbers(known, percentages=True) == []
    d.calculation.held["measures"][0]["expression"]["op"] = "-"
    assert _unheld_numbers(known, percentages=True) == ["100"]


@pytest.mark.parametrize(
    "meaning, formula",
    [
        ("A seller with a margin score has at least 100 sales.", ""),
        # Emphasis, a longer number, and one more 100 than the formula multiplies by.
        ("A seller with a margin score has at least **100** sales.", ""),
        ("Margin score is amt \u00d7 1000 of sellers with 100 sales.", ""),
        ("Margin score is amt / 500 \u00d7 100, of sellers with 100 sales.", ""),
        ("Margin score is amt over 500 times 100, of sellers with 100 sales.", SHARE),
    ],
)
def test_a_100_a_document_compares_with_is_said_unheld_whatever_is_shown(meaning, formula):
    known = _documented()
    known._document_definitions[0].meaning = meaning
    known._document_definitions[0].formula = formula
    assert "100" in _unheld_numbers(known)
    assert "100" in _unheld_numbers(known, percentages=True)


# A share of the document's, multiplied by 100 in its formula alone.
RATE = r"Margin score = \frac{amt}{total} \times 100"


@pytest.mark.parametrize(
    "meaning, formula",
    [
        # Its formula multiplies by 100; the one its words write is a count of its own.
        ("Margin score of a seller, given only to sellers with at least 100 sales.", SHARE),
        ("Margin score of a seller, given only to sellers with at least **100** sales.", RATE),
        ("판매가 100건 이상인 판매자의 마진 점수.", RATE),
        ("판매가 100 이상인 판매자의 마진 점수.", RATE),
        ("マージンスコア（100件以上の販売がある販売者）。", RATE),  # noqa: RUF001
        ("マージンスコア（100以上の販売がある販売者）。", RATE),  # noqa: RUF001
        ("Margin score of the sellers of sales > 100.", RATE),
        ("Margin score of a seller, 100 - the share of its returns.", RATE),
        ("Margin score of a seller at 50, 100, 200.", RATE),
        # Words that leave the formula's other number out do not say the formula again.
        ("Margin score of the sellers whose sales exceed 100.", SHARE),
        # One multiplied by and one alone: which, the formula's one 100 does not say.
        ("Margin score is amt / total \u00d7 100, of sellers whose sales exceed 100.", RATE),
    ],
)
def test_a_100_beside_a_formula_that_multiplies_by_one_is_told_of_where_it_is_another(
    meaning, formula
):
    known = _documented()
    known._document_definitions[0].meaning = meaning
    known._document_definitions[0].formula = formula
    assert "100" in _unheld_numbers(known, percentages=True)
    assert "100" in _unheld_numbers(known)


@pytest.mark.parametrize(
    "meaning",
    [
        "Margin score is the share of the amount, multiplied by 100.",
        "Margin score is the share of the amount, from 0 to 100.",
        "Margin score is the share of the amount (0-100%).",
        "금액의 비율에 100을 곱한 값.",
        "金額の割合。100を掛けた値。",
        "金額の割合。範囲は0〜100。",
    ],
)
def test_a_100_standing_alone_is_the_one_its_formula_multiplies_by(meaning):
    """Its answer shows the share as a percentage: that the SQL holds no 100 is no news."""
    known = _documented()
    d = known._document_definitions[0]
    d.meaning, d.formula = meaning, RATE
    assert "100" not in _unheld_numbers(known, percentages=True)
    assert "100" in _unheld_numbers(known)
    # As its calculation reads them, where the document writes no formula; not where that
    # compares with a 100 too, or leaves one of the words out.
    amount = {"column": {"table": "dw.sales", "column": "amt"}}
    figure = {"expression": {"op": "*", "left": {"number": 100.0}, "right": amount}}
    d.formula, d.calculation = "", ReadCalculation(held={"measures": [figure]})
    assert "100" not in _unheld_numbers(known, percentages=True)
    kept = {"table": "dw.sales", "column": "n", "op": ">=", "value": "100"}
    d.calculation = ReadCalculation(held={"measures": [figure | {"filters": [kept]}]})
    assert "100" in _unheld_numbers(known, percentages=True)
    d.calculation = ReadCalculation(held={"measures": [figure]}, left_out=[meaning])
    assert "100" in _unheld_numbers(known, percentages=True)
    # Nothing but its words: not known to be one, so said.
    d.calculation = None
    assert "100" in _unheld_numbers(known, percentages=True)


def test_one_document_s_word_is_read_as_its_newest_analysis_read_it():
    def read(version: int, meaning: str, document: str = "doc-1") -> DocumentDefinition:
        return DocumentDefinition(
            word="Margin Score",
            meaning=meaning,
            document_id=document,
            citations=[f"document:{document}#analysis-{version}/segment-0"],
        )

    older, newer = read(2, "Margin score equals amt x 2."), read(4, "Margin score is amt * 2.")
    other = read(1, "Margin score is amt.", document="doc-2")
    uncited = DocumentDefinition(word="Margin Score", meaning="m", document_id="doc-1")
    assert newest_readings([older, newer, other, uncited]) == [newer, other, uncited]


def _writer(*sqls: str, parts: list[list[dict]] | None = None):
    class Writer(FakeModel):
        def converse(self, **request):
            i = min(len(self.calls), len(sqls) - 1)
            self.spec = {
                "answerable": True,
                "sql": sqls[i],
                "reason": "r",
                "told_parts": (parts or [[]] * len(sqls))[i],
            }
            return super().converse(**request)

    return Writer({})


def _direct(model, answered=({"term": "big spenders", "meaning": REPLY},)):
    def run(table, sql, *checked):
        return QueryResult(["country", "average amount"], [["KR", "700"]], 0)

    with told_with(list(answered)):
        return answer_directly(
            "big spenders by country", SNAPSHOT, client=model, model_id="m", run_sql=run,
            today=date(2026, 9, 30),
        )  # fmt: skip


def test_the_writer_is_told_the_definitions_in_hand_and_the_rule_to_apply_them_whole():
    model = _writer(HELD)
    got = _direct(model)
    assert got.status == "answered" and len(model.calls) == 1
    payload = json.loads(told(model.calls[0]))
    assert payload["told"] == [{"term": "big spenders", "definition": REPLY}]
    sent = model.calls[0]["system"][0]["text"]
    assert direct.text("query/direct/told") in sent
    # A question with no definition in hand is sent the prompt as it was before the rule.
    plain = _writer(HELD)
    _direct(plain, answered=())
    assert "told" not in json.loads(told(plain.calls[0]))
    assert plain.calls[0]["system"][0]["text"] == direct.system_for(SNAPSHOT)
    assert direct.text("query/direct/told") not in direct.system()


def test_sql_leaving_out_a_told_part_is_written_again_once_told_exactly_what_is_missing():
    model = _writer(UNFILTERED, HELD)
    got = _direct(model)
    assert got.status == "answered" and len(model.calls) == 2
    retry = told(model.calls[1])
    assert "500" in retry and "Big spenders are sales whose amount is above 500." in retry
    assert TOLD_UNHELD not in retry and "실행하지 못했습니다" not in retry
    assert "amt > 500" in got.sql


def test_a_part_the_writer_says_it_cannot_apply_is_not_asked_of_it_again():
    quote = "show the average amount as its own column"
    model = _writer(HELD, parts=[[{"quote": quote, "applied": False, "why_not": "no such"}]])
    got = _direct(model)
    assert got.status == "answered" and len(model.calls) == 1
    assert [(p.applied, p.why_not) for p in got.told] == [(False, "no such")]


def test_sql_still_leaving_it_out_is_answered_once_more_written_and_the_parts_kept():
    parts = [{"quote": "show the average amount as its own column", "applied": True}]
    model = _writer(UNFILTERED, UNFILTERED, parts=[parts, parts])
    got = _direct(model)
    assert got.status == "answered" and len(model.calls) == 2
    assert [p.quote for p in got.told] == ["show the average amount as its own column"]


def test_a_told_retry_keeps_the_retry_of_a_sql_that_does_not_run():
    calls: list[str] = []

    def run(table, sql, *checked):
        calls.append(sql)
        if len(calls) == 1:
            from core.analysis.athena import QueryFailed

            raise QueryFailed("COLUMN_NOT_FOUND: x")
        return QueryResult(["country", "average amount"], [["KR", "700"]], 0)

    model = _writer(UNFILTERED, HELD, HELD.replace('"country"', '"nation"'))
    with told_with([{"term": "big spenders", "meaning": REPLY}]):
        got = answer_directly(
            "big spenders by country", SNAPSHOT, client=model, model_id="m", run_sql=run,
            today=date(2026, 9, 30),
        )  # fmt: skip
    assert got.status == "answered" and len(model.calls) == 3 and len(calls) == 2


def _later(sql: str, parts: list[ToldPart] | None = None, answered=None):
    cannot = {"answerable": False, "unsupported": "x", "reason": "x"}
    got = PathAnswer(
        status="answered", sql=sql, columns=["country"], rows=[["KR"]], told=parts or []
    )
    return answer(
        "big spenders by country", SNAPSHOT, client=FakeModel(cannot), model_id="m",
        run_sql=lambda *a: QueryResult(["country"], [["KR"]], 0), today=date(2026, 9, 30),
        later=[Path(engine="ontop", run=lambda q, s, p: got)],
        answered=answered if answered is not None else [{"term": "big spenders", "meaning": REPLY}],
    )  # fmt: skip


def test_a_later_path_s_answer_says_what_of_a_definition_in_hand_its_sql_left_out():
    found = _later(UNFILTERED)
    assert found.status == "answered"
    notes = [n for n in found.notes if n.code.startswith("told.")]
    assert [(n.code, n.params["number"]) for n in notes] == [("told.number_unheld", "500")]
    assert _told_notes(_later(HELD)) == []
    assert _told_notes(_later(UNFILTERED, answered=[])) == []


def _told_notes(found) -> list[str]:
    return [n.code for n in found.notes if n.code.startswith("told.")]


def test_a_part_the_writer_declined_is_said_beside_the_answer():
    declined = ToldPart(
        quote="show the average amount as its own column", applied=False, why_not="no such"
    )
    found = _later(HELD, [declined])
    assert [(n.code, n.params["why"]) for n in found.notes if n.code.startswith("told.")] == [
        ("told.declined", "no such")
    ]


def _by_country(**extra) -> QuerySpec:
    return QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.revenue", label="매출")],
        dimensions=[Dimension(table="dw.sales", column="country_cd", label="국가")],
        **extra,
    )


SERVER_5 = "Only server 5 counts."


def test_a_spec_holding_a_number_of_the_person_s_answer_nowhere_is_unheld():
    with told_with([{"term": "our server", "meaning": SERVER_5}]):
        assert [u.missing for u in spec_unheld(SNAPSHOT, _by_country())] == ["5"]
        held = _by_country(
            filters=[Condition(table="dw.sales", column="server_cd", op="=", value="5")]
        )
        assert spec_unheld(SNAPSHOT, held) == []
        # Its free words (a reason saying the number) hold nothing.
        assert spec_unheld(SNAPSHOT, _by_country(reason="server 5")) != []
        # Nor do the question's words for what it asks to show.
        shown = [AskedOutput(asked="server 5 revenue", column="매출")]
        assert spec_unheld(SNAPSHOT, _by_country(outputs=shown)) != []


def test_the_marks_numbering_a_reply_s_items_are_no_numbers_it_states():
    # A person numbering their answers as they were asked: "(1)", "(2)" number the words
    # after them; the cut-off a numbered item states is still the spec's to hold.
    reply = (
        "(1) Sensitive means a rating of High or Medium.\n\n"
        "(2) Use the thresholds. High must not exceed 50 lux. 3) Medium 200 lux."
    )
    assert stated(reply) == [50.0, 200.0]
    with told_with([{"term": "sensitive", "meaning": reply}]):
        assert [u.missing for u in spec_unheld(SNAPSHOT, _by_country())] == ["50", "200"]
    # A number in parentheses inside a sentence, or a decimal at a line's start, is stated.
    assert stated("Keep level (2) rows.\n2.5 lux at most.") == [2.0, 2.5]


@pytest.mark.parametrize(
    "reply",
    [
        "Rules:\n\n1) Count each region once.\n2) Use a threshold of 50.",
        "기준\r\n  (1) 지역별 합계\r\n  (2) 기준은 50 이상",
        "条件\n**1.** 地域別の合計\n**2.** 50 以上",
    ],
)
def test_numbered_reply_preserves_only_the_actual_threshold(reply):
    for reading in ("Regions", " ".join(reply.split()), reply):
        meaning = with_words(reading, reply)
        assert stated(reply_of(meaning)) == [50]
        with told_with([{"term": "threshold", "meaning": meaning}]):
            assert [u.missing for u in spec_unheld(SNAPSHOT, _by_country())] == ["50"]


def test_compacting_replies_does_not_guess_markers_or_drop_real_values():
    assert reply_of(with_words("sales", "  sales\n  by region ")) == "sales by region"
    assert stated(reply_of(with_words("level", "Level (1) only.\n2.5 or higher."))) == [1, 2.5]
    assert stated(reply_of(with_words("limit", "Limit: 1. Then count.\n2) Sum."))) == [1]
    assert stated(reply_of(with_words("limit", "Rules:\n1) Use at least 1 item."))) == [1]


def test_only_list_markers_are_removed_from_sentence_final_decimals():
    assert stated("Only scores above 8.5. Sort.") == [8.5]
    assert stated("Minimum -0.25. Maximum 2.75.") == [0.25, 2.75]
    assert stated("See section 3.12. Keep totals above 1,234.56.") == [3.12, 1234.56]
    assert stated("1. Use 1.25. 2) Cap at 3.50. (3) Round.") == [1.25, 3.5]
    assert stated("List!1) Keep 2.5.\n(2) Show counts.") == [2.5]

    words = "Only amounts above 8.5. Sort them."
    for value, missing in (("8.5", []), ("8", ["8.5"])):
        sql = f'SELECT s.amt AS "amount" FROM dw.sales s WHERE s.amt > {value}'
        assert [u.missing for u in unheld([Told("large", words)], [], sql)] == missing
        condition = Condition(table="dw.sales", column="amt", op=">", value=value)
        with told_with([{"term": "large", "meaning": words}]):
            assert [
                u.missing for u in spec_unheld(SNAPSHOT, _by_country(filters=[condition]))
            ] == missing


def test_a_threshold_explicitly_replaced_by_another_is_not_required_at_its_old_occurrence():
    assert stated("Use 0.3 instead of 0.2.") == [0.3]
    assert stated("A score below 0.2 (instead of the usual 0.3) qualifies.") == [0.2]
    assert stated("Use not 0.2, but 0.3. Grade B still uses 0.2.") == [0.3, 0.2]
    assert stated("Use 30% rather than 20%.") == [30]
    assert stated("Do not use the default 0.2. Compare 0.2 to 0.3.") == [0.2, 0.3]
    assert stated("1. Keep 0.2. 2. Keep 0.3.") == [0.2, 0.3]
    assert stated('The example reads "use 0.3 instead of 0.2".') == [0.3, 0.2]
    assert stated("The old setting is 0.2. Show both old and new (0.3).") == [0.2, 0.3]
    assert stated("See sections 2.3 and 2.4 for both thresholds.") == [2.3, 2.4]
    assert stated("Use 0.3 instead of 0.2 and 0.1 for the alternate grades.") == [0.3, 0.2, 0.1]
    assert stated("Compare 0.3 with 0.2 instead of 0.1 and 0.0.") == [0.3, 0.2, 0.1, 0.0]


def test_a_spec_that_left_out_the_person_s_number_is_sent_back_once_told_which():
    good = _by_country(
        filters=[Condition(table="dw.sales", column="server_cd", op="=", value="5")]
    ).model_dump(mode="json")
    bad = _by_country().model_dump(mode="json")

    class Model(FakeModel):
        def converse(self, **request):
            self.spec = bad if not self.calls else good
            return super().converse(**request)

    model = Model(bad)
    result = answer(
        "국가별 매출", SNAPSHOT, client=model, model_id="m", run_sql=lambda *_: result_rows(),
        today=date(2026, 9, 24), answered=[{"term": "our server", "meaning": SERVER_5}],
    )  # fmt: skip
    assert result.status == "answered" and len(model.calls) == 2
    assert "Only server 5 counts." in told(model.calls[1])
    assert not [n for n in result.notes if n.code.startswith("told.")]


def test_the_notes_say_each_unheld_part_in_words():
    found = said(SNAPSHOT, UNFILTERED)
    assert found == []
    with told_with([{"term": "big spenders", "meaning": REPLY}]):
        (only,) = said(SNAPSHOT, UNFILTERED)
    assert only.text == (
        "'big spenders'의 정의가 말한 500이(가) SQL에 없습니다: "
        "Big spenders are sales whose amount is above 500."
    )


# A reply telling the labels to put on rows, each in quote marks (archeology-like).
ZONES = Told(
    "risk zone",
    "Sites scoring above 5 are the 'High Risk Zone'; all others are 'Not in Risk Zone'.",
)
LABELLED = (
    "SELECT t.country_cd, CASE WHEN t.amt > 5 THEN '{high}' ELSE 'Not in Risk Zone' END "
    'AS "zone" FROM dw.sales AS t'
)


def test_a_value_a_definition_writes_in_quote_marks_is_written_by_the_sql_as_told():
    assert quoted("""the 'High Risk Zone', a customer's "Gold" tier, “Low”, '2024-01-01'""") == [
        "High Risk Zone",
        "Gold",
        "Low",
    ]
    shorter = unheld([ZONES], [], LABELLED.format(high="Risk Zone"))
    assert [(u.kind, u.missing) for u in shorter] == [("value", "High Risk Zone")]
    assert shorter[0].words == "Sites scoring above 5 are the 'High Risk Zone';"
    assert shorter[0].note().code == "told.value_unheld"
    # Written as told, its case aside: held.
    assert unheld([ZONES], [], LABELLED.format(high="high risk zone")) == []
    # A LIKE pattern of it, an output named so, a column of that name: held too.
    kept = Told("flagged rows", "Keep the rows whose note says 'Flagged'.")
    assert unheld([kept], [], "SELECT * FROM dw.sales WHERE note LIKE '%Flagged%'") == []
    assert unheld([kept], [], 'SELECT 1 AS "flagged" FROM dw.sales') == []
    # A part the writer lists for it holds its own values (a code the label maps to).
    part = ToldPart(quote="'Flagged'", applied=True, values=["F"])
    assert unheld([kept], [part], "SELECT * FROM dw.sales WHERE note = 'F'") == []
    assert [u.kind for u in unheld([kept], [], "SELECT * FROM dw.sales WHERE note = 'F'")] == [
        "value"
    ]
    # A definition's word quoted (another's in hand) names it: no value to write.
    other = Told("margin", "Kept rows are the 'flagged rows' with a margin under 5.")
    assert unheld([kept, other], [], "SELECT * FROM dw.sales WHERE m < 5") == [
        Unheld("value", "flagged rows", "Keep the rows whose note says 'Flagged'.", "Flagged")
    ]


@pytest.mark.parametrize(
    "clause, sql",
    [
        (
            'Only count rows whose order status is "Open".',
            "SELECT status, quantity FROM dw.sales WHERE quantity > 0",
        ),
        ('Name the output column "Open".', "SELECT status AS current_status FROM dw.sales"),
    ],
)
def test_shared_reply_term_names_cannot_exempt_required_values_or_output_labels(clause, sql):
    reply = clause + " Also report the quantity."
    answers = [{"term": t, "meaning": reply} for t in ("unit sales", "Open")]
    with told_with(answers):
        [definition] = in_hand(SNAPSHOT)
    assert definition.payload() == {"term": "unit sales", "definition": reply}
    part = ToldPart(quote=clause, applied=True, columns=["status"])
    assert [u.missing for u in unheld([definition], [part], sql)] == ["Open"]
    assert [u.missing for u in unheld([definition], [], sql)] == ["Open"]
    provided = (
        sql + " AND status = 'Open'" if "WHERE" in sql else 'SELECT status AS "Open" FROM dw.sales'
    )
    assert not unheld([definition], [part], provided)


def test_a_told_definition_says_the_question_it_answers():
    which = "1) What is a unit sale? 2) I would sort them by quantity, highest first."
    first = {"term": "unit sales", "meaning": "yes, both", "replies_to": which}
    with told_with([first, {"term": "sort them", "meaning": "yes, both"}]):
        [definition] = in_hand(SNAPSHOT)
    assert definition.payload() == {
        "term": "unit sales",
        "definition": "yes, both",
        "replies_to": which,
    }
    # The same word in reply to another question is another answer; to the same one, one.
    since = {"term": "recent", "meaning": "yes, both", "replies_to": "Since the newest day?"}
    with told_with([first, since, first], earlier=["unit sales"]):
        both = in_hand(SNAPSHOT)
        assert [(d.term, d.replies_to) for d in both] == [
            ("unit sales", which),
            ("recent", "Since the newest day?"),
        ]
        assert [d.earlier for d in both] == [True, False]
        assert [d.term for d in in_hand(SNAPSHOT, earlier=False)] == ["recent"]


ASKED_BACK = (
    "How is risk counted?\n1. I would read big spenders as customers above 80. Yes?\n"
    "2. I would count from today (2026-12-03). Yes?\n3. One row per customer, 10 rows. Right?"
)


def _asks_for(reply: str, *, read: str = "A reading of it.", asked: str | None = None) -> list[str]:
    """The numbers of a reply asked of the SQL written for it, and of the spec: the same ones."""
    said = {"term": "big spenders", "meaning": f"{read}\n«{reply}»" if read else reply}
    with told_with([{**said, "replies_to": ASKED_BACK if asked is None else asked}]):
        found = unheld(in_hand(SNAPSHOT), [], "SELECT customer_id FROM dw.sales")
        assert found == spec_unheld(SNAPSHOT, _by_country())
        assert all(u.missing in u.words for u in found)  # said where it is theirs
    return [u.missing for u in found]


@pytest.mark.parametrize(
    ("reply", "values"),
    [
        # What names a point of the question back by its number.
        ("Your point 3 is right.", []),
        ("**Point 2:** the columns are right. Your points 1 to 3: yes.", []),
        ("Points 1, 2 and 3 are right; see my answer to 2.", []),
        ("Net revenue. - **3.** Yes. - (2) Yes.", []),
        ("Here they are: 1. Above 95. 2. Yes. #3 is right.", ["95"]),
        ("1번부터 3번까지는 맞아요.", []),
        ("1, 2번은 맞고 3번: 네.", []),
        ("1번 네, 2번 아니요, 3번 그대로요.", []),
        ("1番と3番はそのとおりです。", []),
        # A number as much of something is theirs, also where the list has as many points.
        ("80 or more, and at least 3 at once. Point 2 is right.", ["80", "3"]),
        ("3 or more.", ["3"]),
        ("The top 3 of them.", ["3"]),
        ("Their three scores, (a + b + c) / 3.", ["3"]),
        ("3번 이상 산 고객이요.", ["3"]),
        ("3번 넘게요. 2번은 맞아요.", ["3"]),
        ("3번 산 고객이요.", ["3"]),
        ("3번째 주문부터요.", ["3"]),
        ("3番目の注文から。", ["3"]),
        ("3개 이상이고, 3번은 맞아요.", ["3"]),
        # One it wrote as a value is taken, or turned down: which of them, no code can tell.
        ("80 or more.", ["80"]),
        ("No, not a score above 80.", ["80"]),
        ("Not above 80 but above 95, and your point 2 is right.", ["80", "95"]),
        # A day is one value, its month no 12 of the question's.
        ("But today is 2025-04-01.", ["2025", "4", "1"]),
    ],
)
def test_a_number_of_a_reply_is_asked_of_its_reader_unless_it_places_a_point(reply, values):
    """The question back proposes numbers ("80 or more?") that a reply takes by saying them again,
    and numbers its points, which a reply names ("your point 3 is right"): no value of theirs."""
    assert sorted(_asks_for(reply)) == sorted(values)


@pytest.mark.parametrize(
    ("reply", "asked"),
    [
        ("Your point 3 is right.", ""),  # of no question known
        ("Your point 7 is right.", ASKED_BACK),  # of none of its points
        # The question wrote it as a value too: which of the two is meant is not known.
        ("Your point 3 is right.", "1) Net?\n2) By country?\n3) The top 3 of them?"),
    ],
)
def test_a_number_that_is_no_place_the_question_back_gave_is_theirs(reply, asked):
    assert len(_asks_for(reply, asked=asked)) == 1


def test_a_place_the_reply_was_read_as_a_value_of_is_held_as_one():
    """Read as "bought at least 3 times", a reply that says "no. 3" gave a value."""
    assert _asks_for("No. 3, please.", read="Customers of store 3.") == ["3"]
    assert _asks_for("No. 3, please.") == []
    # Of the words asked of together, what either was read as.
    reply = "Big is above 80. No. 3, please."
    given = [("big spenders", "A score above 80."), ("our store", "Store 3.")]
    told_of = [
        {"term": t, "meaning": f"{m}\n«{reply}»", "replies_to": ASKED_BACK} for t, m in given
    ]
    with told_with(told_of):
        assert {u.missing for u in spec_unheld(SNAPSHOT, _by_country())} == {"80", "3"}
    with told_with(told_of[:1]):
        assert {u.missing for u in spec_unheld(SNAPSHOT, _by_country())} == {"80"}


def test_an_option_taken_and_a_proposal_agreed_to_keep_the_numbers_they_say():
    """What a person took of the question back is theirs by taking it, though it wrote it."""
    took = with_words("Above 80.", "the second one", took=[(2, "customers above 80")])
    agreed = {"assumption": "customers above 80", "meaning": "your point 1 works"}
    sql = "SELECT customer_id FROM dw.sales"
    for given in ({"meaning": took}, agreed):
        with told_with([{"term": "big spenders", "replies_to": ASKED_BACK, **given}]):
            assert [u.missing for u in unheld(in_hand(SNAPSHOT), [], sql)] == ["80"]


class _Specs(FakeModel):
    """A spec writer: each reading in turn, the last of them for every request after it."""

    def __init__(self, *readings: QuerySpec):
        self.readings = [r.model_dump(mode="json") for r in readings]
        super().__init__(self.readings[0])

    def converse(self, **request):
        self.spec = self.readings[min(len(self.calls), len(self.readings) - 1)]
        return super().converse(**request)


def _asked(model, reply: str, read: str = "A reading of it."):
    return answer(
        "국가별 매출", SNAPSHOT, client=model, model_id="m", run_sql=lambda *_: result_rows(),
        today=date(2026, 9, 24),
        answered=[{
            "term": "our server", "meaning": f"{read}\n«{reply}»", "asked": "meaning",
            "replies_to": "Which server is ours?\n1) Revenue is net.\n2) Highest first.\n"
            "3) One row per country. For instance server 5.",
        }],
    )  # fmt: skip


def test_a_proposed_number_said_again_is_held_and_said_where_it_is_not():
    """'For instance server 5?' - 'server 5': a spec counting every server is sent back once, and
    where it leaves the number out still its answer says so."""
    held = _by_country(filters=[Condition(table="dw.sales", column="server_cd", op="=", value="5")])
    model = _Specs(_by_country(), held)
    result = _asked(model, "Server 5.")
    assert result.status == "answered" and len(model.calls) == 2
    assert "Server 5." in told(model.calls[1])
    assert not [n for n in result.notes if n.code.startswith("told.")]
    model = _Specs(_by_country())
    result = _asked(model, "Server 5.")
    assert len(model.calls) == 2
    [left] = [n for n in result.notes if n.code == "told.number_unheld"]
    assert (left.params["term"], left.params["number"]) == ("our server", "5")


def test_the_place_of_a_point_is_no_number_its_answer_lacks():
    """'Point 3 is right' has no writer read again and nothing said beside the answer. Beside a
    number that is a value, the value alone is asked for and said."""
    model = _Specs(_by_country())
    result = _asked(model, "Point 3 is right.")
    assert result.status == "answered" and len(model.calls) == 1
    assert not [n for n in result.notes if n.code.startswith("told.")]
    model = _Specs(_by_country())
    result = _asked(model, "Server 5, and point 3 is right.")
    assert len(model.calls) == 2
    assert [n.params["number"] for n in result.notes if n.code == "told.number_unheld"] == ["5"]


@pytest.mark.parametrize(
    ("said", "hours", "missing"),
    [
        ("밤 9시부터요.", [21], []),
        ("오후 9시부터요.", [21], []),
        ("오전 9시부터요.", [21], ["9"]),
        ("9시 이후요.", [9], []),
        ("밤 12시부터 새벽 5시까지요.", [0, 5], []),
        ("9時から。", [21], []),
        ("From 9 pm.", [21], []),
        ("From 9 a.m.", [21], ["9"]),
        ("From 9:30 p.m.", [21, 30], []),
        ("From 21:00 on.", [21], []),
        # Another hour, a length of hours, and an hour no condition has.
        ("밤 9시부터요.", [22], ["9"]),
        ("9시간 넘게요.", [21], ["9"]),
        ("9時間以上。", [21], ["9"]),
        ("From 21:30 on.", [20, 30], ["21"]),
        # On the hour of a clock of twelve: its 00 is no number either.
        ("From 9:00 pm.", [21], []),
        ("오후 9:00부터요.", [21], []),
        ("午後9:00から。", [21], []),
        # A range that says the half of the day once.
        ("From 2 to 4 pm.", [14, 16], []),
        ("Between 9 and 11 pm.", [21, 23], []),
        ("오후 2~4시요.", [14, 16], []),
        ("午後2時から4時まで。", [14, 16], []),
        ("From 2 to 4 pm.", [14, 17], ["4"]),
        ("From 2 to 4 pm.", [15, 16], ["2"]),
        # Written into the words around it, as Japanese writes.
        ("営業は夜9時から。", [21], []),
        ("営業は9時間以上。", [21], ["9"]),
    ],
)
def test_an_hour_a_clock_of_twelve_says_is_the_hour_of_the_day_it_is(said, hours, missing):
    """The catalog's hours are the day's twenty-four: "밤 9시" is its 21, read right and sent back
    as a 9 that no condition held."""
    late = _by_country(
        filters=[Condition(table="dw.sales", column="qty", op=">=", value=str(h)) for h in hours]
    )
    kept = " AND ".join(f"qty >= {h}" for h in hours)
    sql = f"SELECT country_cd, sum(revenue) FROM dw.sales WHERE {kept} GROUP BY 1"
    with told_with([{"term": "at night", "meaning": f"Late sales.\n«{said}»"}]):
        assert [u.missing for u in spec_unheld(SNAPSHOT, late)] == missing
        assert [u.missing for u in unheld(in_hand(SNAPSHOT), [], sql)] == missing


@pytest.mark.parametrize("said", ["밑은 10이에요.", "Base 10, please.", "10を底にします。"])
def test_the_base_of_a_logarithm_a_reply_says_is_the_function_that_computes_it(said):
    """A spec names the base by its function (log10): a reply that says 10 is held by it, and by
    no logarithm of another base."""

    def logs(name: str) -> QuerySpec:
        revenue = {"column": {"table": "dw.sales", "column": "revenue"}}
        score = {"aggregation": "sum", "table": "dw.sales", "label": "score"}
        score |= {"expression": {"applied": {"name": name, "of": revenue}}}
        return QuerySpec.model_validate({"answerable": True, "measures": [score]})

    with told_with([{"term": "score", "meaning": f"The logarithm of revenue.\n«{said}»"}]):
        assert spec_unheld(SNAPSHOT, logs("log10")) == []
        assert [u.missing for u in spec_unheld(SNAPSHOT, logs("ln"))] == ["10"]


def test_sql_writing_a_told_quoted_label_otherwise_is_written_again_once_told_which():
    model = _writer(LABELLED.format(high="Risk Zone"), LABELLED.format(high="High Risk Zone"))
    got = _direct(model, answered=({"term": "risk zone", "meaning": ZONES.words},))
    assert got.status == "answered" and len(model.calls) == 2
    retry = told(model.calls[1])
    assert "'High Risk Zone'" in retry and TOLD_UNHELD not in retry
    assert "'High Risk Zone'" in got.sql


def test_a_number_with_a_unit_or_particle_of_another_script_is_read():
    """'0.3을', '10점', '2倍': the digits are the number, the letters after them its unit or
    particle; a Latin letter or digit after them makes a name, no number (q3, x2, v1.2)."""
    from core.query.told_parts import numbers

    assert numbers("비율이 0.3을 넘으면") == [0.3]
    assert numbers("10점 이상, 3.5배") == [10.0, 3.5]
    assert numbers("2倍") == [2.0]
    assert numbers("1,000원") == [1000.0]
    assert numbers("q3 값과 x2, v1.2") == []


@pytest.mark.parametrize(
    ("words", "held"),
    [
        ("注文金額が500以上の注文です", [500.0]),
        ("金額が1,000を超え、数量は2.5倍", [1000.0, 2.5]),
        ("金額이500이상", [500.0]),
        ("比率は0.3未満", [0.3]),
        ("コードq3とx2", []),
    ],
)
def test_a_number_written_into_words_of_a_script_without_spaces_is_read(words, held):
    assert numbers(words) == held


@pytest.mark.parametrize(
    ("said", "missing"),
    [
        ("売上が500以上の注文です", ["500"]),
        ("매출이 500 이상인 주문이요", ["500"]),
        ("Orders of a revenue of 500 or more", ["500"]),
    ],
)
def test_a_threshold_a_reply_says_is_asked_of_the_reader_in_every_language(said, missing):
    """A Japanese threshold stands against the words before it: read as none, a spec of another
    one (300 for 500) was answered with nothing said beside it."""

    def least(value: str) -> QuerySpec:
        kept = Condition(table="dw.sales", column="revenue", op=">=", value=value)
        return _by_country(filters=[kept])

    sql = "SELECT country_cd, sum(revenue) FROM dw.sales WHERE revenue >= {} GROUP BY 1"
    with told_with([{"term": "big orders", "meaning": f"Orders of a large revenue.\n«{said}»"}]):
        assert [u.missing for u in spec_unheld(SNAPSHOT, least("300"))] == missing
        assert spec_unheld(SNAPSHOT, least("500")) == []
        assert [u.missing for u in unheld(in_hand(SNAPSHOT), [], sql.format(300))] == missing
        assert unheld(in_hand(SNAPSHOT), [], sql.format(500)) == []


def test_the_place_of_a_point_is_read_where_words_stand_against_it():
    """ "の3番" names the third point; "上位3件" is a number of theirs."""
    assert _asks_for("ご質問の3番はそのとおりです。") == []
    assert _asks_for("上位3件です。") == ["3"]


# A reply telling how to order the rows it classes, and the part the writer lists for it
# as the SQL writes it: an order, no value of a row (BIRD-Interact polar_3).
SORTED = Told(
    "reliability classification",
    "High when LSSR >= 0.8, Moderate when 0.6 <= LSSR < 0.8, Low otherwise. "
    "Sort by LSSR from highest to lowest.",
)
CLASSED = (
    "SELECT code, lssr AS score, CASE WHEN lssr >= 0.8 THEN 'High' WHEN lssr >= 0.6 "
    "THEN 'Moderate' ELSE 'Low' END AS c FROM t"
)
SORT = "Sort by LSSR from highest to lowest."
SENT = [("part", "DESC")]


def _sort_unheld(sql: str, value: str = "DESC", output: str = "") -> list[tuple[str, str]]:
    part = ToldPart(quote=SORT, applied=True, values=[value], output=output)
    return [(u.kind, u.missing) for u in unheld([Told("order", SORT)], [part], sql)]


def test_an_order_a_part_lists_is_held_by_the_order_the_sql_writes_for_its_output():
    # Listed as the SQL writes it (DESC), naming no output: held by the rows' order.
    sql = f"{CLASSED} ORDER BY lssr DESC, code"
    assert unheld([SORTED], [ToldPart(quote=SORT, applied=True, values=["DESC"])], sql) == []
    assert unheld([SORTED], [ToldPart(quote=SORT, applied=True)], sql) == []
    # Its output by its name, its position or its expression (case, quote marks, a table
    # alias aside), its nulls placed either way it did not say (polar_3: DESC NULLS LAST).
    for key in ("score", '"SCORE"', "2", "lssr", "t.lssr", "(lssr)"):
        sql = f"{CLASSED} ORDER BY {key} DESC NULLS LAST, code ASC"
        assert _sort_unheld(sql, output="score") == [], key
    # A set operation's ORDER BY orders its rows.
    assert _sort_unheld(f"{CLASSED} UNION ALL {CLASSED} ORDER BY score DESC", output="score") == []


def test_an_order_told_that_the_sql_does_not_write_or_writes_the_other_way_is_unheld():
    assert _sort_unheld(f"{CLASSED} ORDER BY score DESC", output="score") == []
    assert _sort_unheld(CLASSED) == SENT
    assert _sort_unheld(f"{CLASSED} ORDER BY lssr") == SENT
    # Its output named: ordered the other way, or not at all, beside another key ordered so.
    assert _sort_unheld(f"{CLASSED} ORDER BY lssr ASC, code DESC", output="score") == SENT
    assert _sort_unheld(f"{CLASSED} ORDER BY code DESC", output="score") == SENT
    # Naming none, it names no key: a key of the rows ordered so holds it.
    assert _sort_unheld(f"{CLASSED} ORDER BY lssr ASC, code DESC") == []


def test_an_ascending_order_is_held_by_an_ascending_key_written_or_by_sql_s_default():
    for key in ("lssr", "lssr ASC", "score ASC NULLS LAST"):
        assert _sort_unheld(f"{CLASSED} ORDER BY {key}", value="ASC", output="score") == [], key
    assert _sort_unheld(f"{CLASSED} ORDER BY lssr DESC", value="asc") == [("part", "asc")]


def test_where_the_nulls_go_is_held_only_where_the_part_says_it_as_the_sql_runs():
    # Said with no place for the nulls: held wherever the SQL puts them.
    assert _sort_unheld(f"{CLASSED} ORDER BY lssr DESC NULLS FIRST", output="score") == []
    # Said with it: where they go as the SQL runs, Trino's last when it writes none.
    for value, key in (
        ("DESC NULLS FIRST", "lssr DESC NULLS FIRST"),
        ("DESC NULLS LAST", "lssr DESC"),
        ("NULLS LAST", "lssr"),
    ):
        assert _sort_unheld(f"{CLASSED} ORDER BY {key}", value=value, output="score") == []
    for value, key in (("DESC NULLS FIRST", "lssr DESC"), ("nulls first", "lssr NULLS LAST")):
        sql = f"{CLASSED} ORDER BY {key}"
        assert _sort_unheld(sql, value=value, output="score") == [("part", value)]


def test_a_window_s_or_an_aggregate_s_order_holds_the_order_of_the_figure_it_computes():
    ranked = "SELECT code, RANK() OVER (ORDER BY lssr DESC) AS place FROM t ORDER BY place"
    assert _sort_unheld(ranked, output="place") == []
    listed = "SELECT ARRAY_AGG(code ORDER BY lssr DESC) AS codes FROM t"
    assert _sort_unheld(listed, output="codes") == []
    # It orders no rows of the answer: no part naming no output, nor another output, by it.
    assert _sort_unheld(ranked) == SENT
    assert _sort_unheld(f"{ranked}, code", output="code") == SENT


def test_a_subquery_s_order_holds_only_when_it_cuts_the_rows_it_keeps():
    inner = "SELECT code, lssr AS score FROM t ORDER BY lssr DESC"
    assert _sort_unheld(f"SELECT * FROM ({inner} LIMIT 10) AS s") == []
    sql = f"SELECT s.code, s.score FROM ({inner} FETCH FIRST 10 ROWS ONLY) AS s"
    assert _sort_unheld(sql, output="score") == []
    # One cutting none orders nothing the answer keeps (Trino drops it).
    assert _sort_unheld(f"SELECT * FROM ({inner}) AS s") == SENT
    assert _sort_unheld(f"WITH s AS ({inner}) SELECT code, score FROM s", output="score") == SENT


def test_a_value_of_a_row_that_spells_an_order_is_held_only_as_written():
    kept = Told(
        "flagged",
        "Keep the rows whose status is 'DESC'. Sort them by LSSR from highest to lowest.",
    )
    status = ToldPart(
        quote="Keep the rows whose status is 'DESC'.",
        applied=True,
        values=["DESC"],
        columns=["status"],
    )
    order = ToldPart(
        quote="Sort them by LSSR from highest to lowest.", applied=True, values=["DESC"]
    )
    held = "SELECT code FROM t WHERE status = 'DESC' ORDER BY lssr DESC"
    assert unheld([kept], [status, order], held) == []
    # The status left out beside an ORDER BY ... DESC: the value missing, the order held.
    lost = unheld([kept], [status, order], "SELECT code FROM t ORDER BY status DESC, lssr DESC")
    assert [(u.words, u.missing) for u in lost] == [(status.quote, "DESC")]
    # A value the writer itself writes between quote marks is a text too.
    said = Told("flagged", "Keep the rows whose status is DESC.")
    text = ToldPart(quote=said.words, applied=True, values=["'DESC'"], columns=["status"])
    assert unheld([said], [text], "SELECT code FROM t WHERE status = 'DESC'") == []
    ordered = unheld([said], [text], "SELECT code FROM t ORDER BY status DESC")
    assert [u.missing for u in ordered] == ["'DESC'"]


# What a definition quotes to name, what an earlier turn told, and what a writer lists as
# the SQL writes it: none of them a value left out.
RISKY = "By 'risky customers' I mean those whose amount is under 3."
UNDER = "SELECT COUNT(*) FROM dw.sales AS t WHERE t.amt < 3"


def _kinds(found: list[Unheld]) -> list[tuple[str, str]]:
    return [(u.kind, u.missing) for u in found]


def test_a_question_s_own_words_quoted_back_to_say_what_they_mean_are_no_value():
    [given] = [{"term": "low amount", "meaning": RISKY}]
    with told_with([given], ["How many risky customers are there?"]):
        assert unheld(in_hand(SNAPSHOT), [], UNDER) == []
        # The number it says beside them is held as before.
        assert _kinds(unheld(in_hand(SNAPSHOT), [], "SELECT 1 FROM dw.sales")) == [("number", "3")]
    # A plural, and words of the question left out among them, are still its words.
    with told_with([given], ["Count each risky new customer by country."]):
        assert unheld(in_hand(SNAPSHOT), [], UNDER) == []
    # Words the question does not say, or itself writes as a value, are one.
    for question in ("How many are there?", "How many are marked 'risky customers'?"):
        with told_with([given], [question]):
            assert _kinds(unheld(in_hand(SNAPSHOT), [], UNDER)) == [("value", "risky customers")]


def test_words_quoted_back_are_read_where_a_script_attaches_its_particles():
    given = {"term": "연체", "meaning": "'위험 고객'은 연체가 3회를 넘는 고객입니다."}
    sql = "SELECT COUNT(*) FROM dw.sales AS t WHERE t.amt > 3"
    with told_with([given], ["위험 고객은 몇 명인가요?"]):
        assert unheld(in_hand(SNAPSHOT), [], sql) == []
    with told_with([given], ["고객은 몇 명인가요?"]):
        assert _kinds(unheld(in_hand(SNAPSHOT), [], sql)) == [("value", "위험 고객")]


def test_one_word_the_catalog_s_rows_hold_is_a_value_though_the_question_says_it():
    column = SNAPSHOT.tables[0].columns[2]
    rows = column.model_copy(update={"values": ["High", "Low"]})
    table = SNAPSHOT.tables[0].model_copy(
        update={
            "columns": [rows if c.name == column.name else c for c in SNAPSHOT.tables[0].columns]
        }
    )
    known = SNAPSHOT.model_copy(update={"tables": [table, *SNAPSHOT.tables[1:]]})
    given = {"term": "tier", "meaning": "Keep the rows whose tier is 'High'."}
    with told_with([given], ["How many high sales are there?"]):
        assert _kinds(unheld(in_hand(known), [], "SELECT 1 FROM dw.sales", known)) == [
            ("value", "High")
        ]
        assert unheld(in_hand(SNAPSHOT), [], "SELECT 1 FROM dw.sales", SNAPSHOT) == []


def test_a_definition_of_an_earlier_turn_is_this_question_s_only_where_it_says_its_word():
    given = {
        "term": "big spenders",
        "meaning": "Big spenders are sales above 500; label them 'Key Account'.",
    }
    asked = ["Show the average by country.", "How many big spenders are there?"]
    with told_with([given], asked, earlier=["big spenders"]):
        [told] = in_hand(SNAPSHOT)
        assert told.earlier
        assert unheld([told], [], UNFILTERED) == []
        # What the writer says it applies of it is held all the same.
        part = ToldPart(quote="sales above 500", applied=True)
        assert _kinds(unheld([told], [part], UNFILTERED)) == [("part", "500")]
    # Said by this question, in a form of it, or in this turn: all of it is held.
    missing = [("number", "500"), ("value", "Key Account")]
    for question in ("Show each big spender's average.", "BIG SPENDERS by country"):
        with told_with([given], [question, *asked], earlier=["big spenders"]):
            assert _kinds(unheld(in_hand(SNAPSHOT), [], UNFILTERED)) == missing
    with told_with([given], asked):
        assert _kinds(unheld(in_hand(SNAPSHOT), [], UNFILTERED)) == missing
    # The same words said again now are this question's own.
    with told_with([given, dict(given, term="key accounts")], asked, earlier=["big spenders"]):
        [again] = in_hand(SNAPSHOT)
        assert not again.earlier


def test_a_list_s_marks_are_no_numbers_where_a_heading_stops_or_a_sentence_names_them():
    assert stated("**(1) Usage.** Use 40 rows.\n**(2) Cost.** Under 5.") == [40.0, 5.0]
    assert stated("2) and 3) are the same: keep 7 rows.") == [7.0]
    # A parenthesis opened before it on its line closes a term, never a list's mark.
    assert stated("Take (amount + 2) and keep it over 9.") == [2.0, 9.0]


def test_a_piece_of_sql_listed_for_a_part_is_held_where_the_sql_writes_it():
    told_as = Told("spread", "Take the log of the largest amount, for every country.")
    sql = (
        "SELECT c.country_ko_nm, LOG10(MAX(t.amt)) AS spread FROM meta.country AS c "
        "LEFT JOIN dw.sales AS t ON t.country_cd = c.country_iso2_cd AND t.game_id <> 'g' "
        "GROUP BY c.country_ko_nm"
    )
    for value in ("LEFT JOIN", "LOG10", "MAX(amt)", 'max("t"."amt")', "game_id != 'g'"):
        part = ToldPart(quote="Take the log of the largest amount", applied=True, values=[value])
        assert unheld([told_as], [part], sql) == [], value
    # The base a function's name says is a number the SQL computes with.
    base = Told("spread", "Take the log base 10 of the amount.")
    assert unheld([base], [], sql) == []
    assert _kinds(unheld([base], [], "SELECT LN(t.amt) FROM dw.sales AS t")) == [("number", "10")]
    # The end of a JSON path the SQL reads is that field.
    field = Told("size", "Use the size field.")
    part = ToldPart(quote="Use the size field.", applied=True, values=["position.size"])
    path = "SELECT JSON_EXTRACT_SCALAR(t.details, '$.position.size') FROM dw.sales AS t"
    assert unheld([field], [part], path) == []


def test_listing_pieces_of_sql_alone_leaves_the_quote_s_own_number_to_be_held():
    part = ToldPart(
        quote="Big spenders are sales whose amount is above 500.",
        applied=True,
        values=["GROUP BY"],
    )
    assert _kinds(unheld([BIG], [part], UNFILTERED)) == [("part", "500")]
    assert unheld([BIG], [part], HELD) == []
    # A piece the SQL does not write and the definition does not say is the writer's own
    # account of its SQL: nothing of the definition is missing by it.
    own = part.model_copy(update={"values": ["RIGHT JOIN"]})
    assert unheld([BIG], [own], HELD) == []


def test_a_part_naming_several_outputs_is_held_by_each_of_them():
    both = ToldPart(quote="show the average amount", applied=True, output="country, average amount")
    assert unheld([BIG], [both], HELD) == []
    more = both.model_copy(update={"output": "country, largest amount"})
    assert _kinds(unheld([BIG], [more], HELD)) == [("part", "country, largest amount")]


def test_a_rank_s_first_place_is_the_one_its_function_begins_at():
    first = Told("best", "The best country is the one ranked 1.")
    ranked = "SELECT t.country_cd, RANK() OVER (ORDER BY t.amt DESC) AS r FROM dw.sales AS t"
    assert unheld([first], [], ranked) == []
    assert _kinds(unheld([first], [], "SELECT t.country_cd FROM dw.sales AS t")) == [
        ("number", "1")
    ]


def test_an_output_rounding_the_key_its_rows_are_ordered_by_is_ordered_by_it():
    sql = "SELECT code, ROUND(MAX(x) / 2, 3) AS top FROM t GROUP BY code ORDER BY {key} DESC"
    assert _sort_unheld(sql.format(key="MAX(x) / 2"), output="top") == []
    assert _sort_unheld(sql.format(key="MAX(x)"), output="top") == []
    # Another aggregate of the column, or another column, is another figure.
    assert _sort_unheld(sql.format(key="MIN(x)"), output="top") == SENT
    assert _sort_unheld(sql.format(key="MAX(y)"), output="top") == SENT


def test_an_order_listed_with_its_key_is_held_by_that_key_s_own_order():
    sql = f"{CLASSED} ORDER BY lssr DESC, code"
    for value in ("lssr DESC", "ORDER BY lssr DESC", "score desc", "LSSR DESC NULLS LAST"):
        assert _sort_unheld(sql, value=value, output="score") == [], value
    assert _sort_unheld(sql, value="lssr ASC", output="score") == [("part", "lssr ASC")]
    assert _sort_unheld(sql, value="code DESC", output="score") == [("part", "code DESC")]
    # A figure's word that names nothing of the SQL: the order of the part's output.
    assert _sort_unheld(sql, value="grade DESC", output="score") == []
    assert _sort_unheld(sql, value="grade ASC", output="score") == [("part", "grade ASC")]


def test_a_document_s_scale_of_a_column_the_sql_reads_is_the_column_s_own():
    scale = Told("amt", "A rating of 0 to 10 the customer gives.", document=True)
    assert unheld([scale], [], UNFILTERED) == []
    assert _kinds(unheld([scale], [], "SELECT t.guid FROM dw.sales AS t")) == [
        ("number", "0"),
        ("number", "10"),
    ]
    # A person's own words of it are theirs to hold.
    assert _kinds(unheld([Told("amt", "Keep an amt under 10.")], [], UNFILTERED)) == [
        ("number", "10")
    ]


@pytest.mark.parametrize("aggregation", ["first", "last"])
def test_repair_explains_one_selected_row_but_still_checks_a_separate_threshold(aggregation):
    from core.query.spec import InnerQuery
    from core.query.told_parts import spec_repair

    measure = Measure(
        table="dw.sales", column="price", aggregation=aggregation, by="sold_at", label="price"
    )
    direct = QuerySpec(answerable=True, measures=[measure])
    nested = _by_country(over=InnerQuery(measures=[measure], dimensions=_by_country().dimensions))
    with told_with([{"term": "eligible", "meaning": "The price must exceed 1."}]):
        for spec in (direct, nested):
            missing = spec_unheld(SNAPSHOT, spec)
            assert [m.missing for m in missing] == ["1"]
            correction = spec_repair(missing, spec)
            assert "first·last" in correction and "The price must exceed 1" in correction
            assert "임계값" in correction
            assert "first·last" not in spec_repair(missing, _by_country())
    with told_with([{"term": "eligible", "meaning": "The price must exceed 2."}]):
        missing = spec_unheld(SNAPSHOT, nested)
        assert [m.missing for m in missing] == ["2"]
        assert "first·last" not in spec_repair(missing, nested)
