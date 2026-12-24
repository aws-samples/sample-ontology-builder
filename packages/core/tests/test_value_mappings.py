"""A number a calculation reads each value of a column as is never assumed (2026-12-05
ruling): computed only from one the question, the person's answers, a document or a
definition gives; one the person agreed to among Knoria's proposals is this analysis's
assumption, said in the answer; one no one gave is asked with concrete proposals once, and
then the figure is left out and named with what it needs, the rest answered. Made-up
schema: a review table whose grade column holds A to D."""

import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path as FilePath

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.model import Assumption, TermKnowledge, TermRef
from core.query.answer import answer
from core.query.asked_outputs import AskedOutput
from core.query.direct import answer_directly
from core.query.path import Path
from core.query.proposals import asked_before, left_unasked, options_of, proposed_before
from core.query.spec import QuerySpec
from core.query.value_mappings import (
    Mapping,
    paired,
    spec_mappings,
    sql_mappings,
    unsourced,
)

sys.path.insert(0, str(FilePath(__file__).parent))
from test_query import FakeModel, told
from test_query_semantics import column, loaded, snapshot, table
from trino_duckdb import to_duckdb

T = date(2026, 11, 30)
REVIEWS = table(
    "shop.reviews",
    [
        column("review_id", "string", "identifier"),
        column("store_cd", "string", "code", values=["s1", "s2"]),
        column("grade", "string", "code", values=["A", "B", "C", "D"]),
    ],
    key_columns=["review_id"],
    key_verified=True,
)
KNOWN = snapshot([REVIEWS])
ROWS = {
    "shop.reviews": [
        ("r1", "s1", "A"),
        ("r2", "s1", "C"),
        ("r3", "s2", "B"),
        ("r4", "s2", "D"),
    ]
}
GRADED = {"A": 4, "B": 3, "C": 2, "D": 1}
ASKED = "Review count and average grade score by store"
TOLD = f"{ASKED}, counting A as 4, B as 3, C as 2 and D as 1"
AGREED = "A 4, B 3, C 2, D 1"
OFFERED = [AGREED, "A 3, B 2, C 1, D 0"]
SCORE = "grade score"
CANNOT = {"answerable": False, "unsupported": "x", "reason": "x"}

SCORED = (
    'SELECT r.store_cd AS "store", COUNT(*) AS "reviews", AVG(CASE r.grade WHEN \'A\' THEN 4 '
    "WHEN 'B' THEN 3 WHEN 'C' THEN 2 WHEN 'D' THEN 1 END) AS \"grade score\" "
    "FROM shop.reviews AS r GROUP BY r.store_cd ORDER BY 1"
)
COUNTED = (
    'SELECT r.store_cd AS "store", COUNT(*) AS "reviews" FROM shop.reviews AS r '
    "GROUP BY r.store_cd ORDER BY 1"
)
NEEDS = "a number for each grade (A to D)"
LEFT_OUT = [{"asked": "average grade score", "column": "", "needs": NEEDS}]


def _run(executed: list[str] | None = None):
    db = loaded(KNOWN, ROWS)

    def run(_table, sql, *_args, **_kwargs):
        if executed is not None:
            executed.append(sql)
        result = db.execute(to_duckdb(sql))
        return QueryResult(
            [c[0] for c in result.description],
            [[str(v) if v is not None else None for v in row] for row in result.fetchall()],
            0,
        )

    return run


def _proposed(agreed: str = "", *, term: str = SCORE) -> TermKnowledge:
    """The conversation's term of an answer to Knoria's proposals of the grade's numbers."""
    return TermKnowledge(
        term=term,
        meaning=f"{term}: {agreed}" if agreed else "I don't know",
        refers=[TermRef(table="shop.reviews", column="grade")],
        source="conversation:c",
        added_by="alice",
        added_at=datetime(2026, 11, 30, tzinfo=UTC),
        assumption=Assumption(offered=OFFERED, agreed=agreed),
    )


def _agreed() -> list[dict]:
    return [{"term": SCORE, "meaning": f"{SCORE}: {AGREED}", "assumption": AGREED}]


def _took_none() -> list[dict]:
    return [{"term": SCORE, "meaning": "I don't know", "offered": " | ".join(OFFERED)}]


# The code reads a mapping by its structure, never by the words around it.


def test_a_case_or_a_list_reading_a_columns_values_as_numbers_is_a_mapping():
    [simple] = sql_mappings(SCORED)
    assert (simple.column, dict(simple.pairs), simple.otherwise) == ("grade", GRADED, None)
    searched = sql_mappings(
        "SELECT SUM(CASE WHEN grade IN ('A', 'B') THEN 2 WHEN grade = 'C' THEN 1 ELSE 0 END) "
        "FROM shop.reviews"
    )
    assert [dict(m.pairs) for m in searched] == [{"A": 2, "B": 2, "C": 1}]
    listed = sql_mappings(
        "SELECT AVG(v.n) FROM shop.reviews r JOIN (VALUES ('A', 4), ('B', 3)) AS v(g, n) "
        "ON r.grade = v.g"
    )
    assert [dict(m.pairs) for m in listed] == [{"A": 4, "B": 3}]
    # An ordering is no figure; a CASE giving a column is no mapping.
    assert sql_mappings("SELECT grade FROM t ORDER BY CASE grade WHEN 'A' THEN 1 ELSE 2 END") == []
    assert sql_mappings("SELECT CASE WHEN grade = 'A' THEN amt END FROM t") == []


def test_a_number_is_given_only_by_a_text_that_writes_it_beside_what_it_maps():
    [scored] = sql_mappings(SCORED)
    assert unsourced([scored], [TOLD]) == []
    assert unsourced([scored], ["grade: A is 4 points, B is 3, C is 2, D is 1"]) == []
    [missing] = unsourced([scored], [ASKED])
    assert missing.missing == (4, 3, 2, 1)
    # A number of another sentence, about something else, gives none.
    assert unsourced([scored], ["We have 4 stores. Grades run from A to D."])[0].missing == (
        4,
        3,
        2,
        1,
    )


def test_rows_marked_by_0_and_1_and_every_other_row_as_nothing_are_no_scale():
    marks = Mapping("grade", "", (("A", 1.0), ("B", 1.0)), 0.0)
    assert unsourced([marks], [ASKED]) == []
    rest = Mapping("grade", "", (("A", 4.0), ("B", 3.0)), 0.0)
    [said] = unsourced([rest], ["Count A as 4 and B as 3."]) or [None]
    assert said is None
    zero = Mapping("grade", "", (("A", 4.0), ("D", 0.0)), None)
    assert unsourced([zero], ["Count A as 4."])[0].missing == (0.0,)


def test_a_spec_s_mapped_values_are_its_mappings():
    spec = _mapped_spec(GRADED)
    [m] = spec_mappings(QuerySpec.model_validate(spec))
    assert (m.table, m.column, dict(m.pairs)) == ("shop.reviews", "grade", GRADED)


# The direct path: SQL the model writes.


def _writer(*written: dict):
    class Writer(FakeModel):
        def converse(self, **request):
            self.spec = written[min(len(self.calls), len(written) - 1)]
            return super().converse(**request)

    return Writer({})


def _sql(sql: str, **extra) -> dict:
    return {"answerable": True, "sql": sql, "reason": "r", "told_parts": [], **extra}


def _directly(question: str, writer, answered=(), known=KNOWN, executed=None):
    run = _run(executed)
    return answer(
        question, known, client=FakeModel(CANNOT), model_id="m", run_sql=run, today=T,
        answered=list(answered),
        later=[
            Path(
                engine="direct",
                run=lambda q, s, p: answer_directly(
                    q, s, client=writer, model_id="m", run_sql=run, today=T
                ),
            )
        ],
    )  # fmt: skip


def _codes(found) -> list[str]:
    return [n.code for n in found.notes]


def test_direct_a_mapping_the_question_gives_is_used_as_given():
    writer = _writer(_sql(SCORED))
    found = _directly(TOLD, writer)
    assert found.status == "answered" and len(writer.calls) == 1
    assert found.rows == [["s1", "2", "3.0"], ["s2", "2", "2.0"]]
    assert not [c for c in _codes(found) if "mapping" in c]


def test_direct_a_mapping_no_one_gave_is_sent_back_once_and_never_run():
    executed: list[str] = []
    writer = _writer(_sql(SCORED))
    found = _directly(ASKED, writer, executed=executed)
    assert len(writer.calls) == 2
    sent = told(writer.calls[1])
    assert "'A' → 4, 'B' → 3, 'C' → 2, 'D' → 1" in sent and "지어내지 않습니다" in sent
    assert found.status != "answered" and not [s for s in executed if "CASE" in s]
    assert found.clarification is not None and found.clarification.reads_as == "mapping"


def test_direct_left_to_knoria_the_next_ask_offers_concrete_proposals():
    asking = {
        "answerable": False,
        "reason": "no number for each grade is given",
        "undefined": [
            {
                "term": SCORE,
                "kind": "mapping",
                "question": "What number should each grade count as?",
                "options": [
                    {"way": o, "refers": [{"table": "shop.reviews", "column": "grade"}]}
                    for o in OFFERED
                ],
            }
        ],
    }
    writer = _writer(_sql(SCORED), asking)
    left = [{"term": SCORE, "meaning": "use whatever you normally use"}]
    found = _directly(ASKED, writer, answered=left)
    asked = found.clarification
    assert found.status == "needs_clarification" and asked is not None
    assert asked.reads_as == "mapping" and [o.label for o in asked.options] == OFFERED
    assert asked.options[0].refers == [TermRef(table="shop.reviews", column="grade")]


def test_direct_an_agreed_proposal_is_applied_and_said_as_this_analysis_s_assumption():
    writer = _writer(_sql(SCORED))
    known = KNOWN.model_copy(update={"terms": [_proposed(AGREED)]})
    found = _directly(ASKED, writer, answered=_agreed(), known=known)
    assert found.status == "answered" and len(writer.calls) == 1
    [assumed] = [n for n in found.notes if n.code == "told.assumed"]
    assert assumed.params == {"term": SCORE, "assumption": AGREED}
    assert "지식에는 저장하지" in assumed.text


def test_direct_a_proposal_taken_none_of_leaves_that_figure_out_and_answers_the_rest():
    asking_again = {
        "answerable": False,
        "reason": "no number for each grade",
        "undefined": [{"term": SCORE, "kind": "mapping", "question": "Which numbers?"}],
    }
    writer = _writer(asking_again, _sql(COUNTED, outputs=LEFT_OUT))
    known = KNOWN.model_copy(update={"terms": [_proposed()]})
    found = _directly(ASKED, writer, answered=_took_none(), known=known)
    assert len(writer.calls) == 2 and "다시 묻지 마세요" in told(writer.calls[1])
    assert found.status == "answered" and found.engine == "direct"
    assert found.rows == [["s1", "2"], ["s2", "2"]]
    [left] = [n for n in found.notes if n.code == "answer.figure_left_out"]
    assert left.params == {"figure": "average grade score", "needs": NEEDS}
    assert "answer.asked_unshown" not in _codes(found)


# The QuerySpec path.


def _mapped_spec(numbers: dict[str, float], **extra) -> dict:
    return {
        "answerable": True,
        "measures": [
            {"table": "shop.reviews", "aggregation": "count", "label": "reviews"},
            {
                "table": "shop.reviews",
                "aggregation": "avg",
                "label": SCORE,
                "expression": {
                    "mapped": {
                        "table": "shop.reviews",
                        "column": "grade",
                        "numbers": [{"value": v, "number": n} for v, n in numbers.items()],
                        "otherwise": None,
                    }
                },
            },
        ],
        "dimensions": [{"table": "shop.reviews", "column": "store_cd", "label": "store"}],
        **extra,
    }


def _counted(**extra) -> dict:
    spec = _mapped_spec(GRADED, **extra)
    spec["measures"] = spec["measures"][:1]
    return spec


def _by_spec(question: str, *specs: dict, answered=(), known=KNOWN, executed=None):
    model = _writer(*specs)
    found = answer(
        question, known, client=model, model_id="m", run_sql=_run(executed), today=T,
        answered=list(answered),
    )  # fmt: skip
    return found, model


def _figures(found) -> dict[str, str]:
    return {row[0]: row[-1] for row in found.rows}


def test_spec_a_mapping_the_question_gives_is_used_as_given():
    found, model = _by_spec(TOLD, _mapped_spec(GRADED))
    assert found.status == "answered" and len(model.calls) == 1
    assert {k: float(v) for k, v in _figures(found).items()} == {"s1": 3.0, "s2": 2.0}
    assert not [c for c in _codes(found) if "mapping" in c]


def test_spec_a_mapping_no_one_gave_is_sent_back_once_then_asked_with_proposals():
    asking = {
        "answerable": False,
        "clarify": {
            "kind": "term",
            "reads_as": "mapping",
            "term": SCORE,
            "question": "What number should each grade count as?",
            "options": [
                {
                    "label": o,
                    "meaning": f"{SCORE}: {o}",
                    "refers": [{"table": "shop.reviews", "column": "grade"}],
                }
                for o in OFFERED
            ],
        },
    }
    executed: list[str] = []
    found, model = _by_spec(ASKED, _mapped_spec(GRADED), asking, executed=executed)
    assert len(model.calls) == 2 and "지어내지 않습니다" in told(model.calls[1])
    assert "reads_as mapping" in told(model.calls[1])
    assert found.status == "needs_clarification" and executed == []
    assert found.clarification is not None
    assert [o.label for o in found.clarification.options] == OFFERED


def test_spec_still_inventing_after_it_was_told_is_never_computed():
    executed: list[str] = []
    found, model = _by_spec(ASKED, _mapped_spec(GRADED), executed=executed)
    assert len(model.calls) == 2 and executed == []
    assert found.status == "not_answerable"
    assert "grade" in found.message and found.fallthrough
    assert found.fallthrough[0].kind == "told.mapping_unsourced"


def test_spec_left_to_knoria_is_no_agreement():
    left = [{"term": SCORE, "meaning": "use whatever you normally use"}]
    executed: list[str] = []
    found, model = _by_spec(ASKED, _mapped_spec(GRADED), answered=left, executed=executed)
    assert len(model.calls) == 2 and executed == [] and found.status != "answered"


def test_spec_a_formula_left_to_knoria_is_followed_by_concrete_proposals_never_a_refusal():
    formula = {
        "answerable": False,
        "clarify": {
            "kind": "term",
            "reads_as": "computed",
            "term": SCORE,
            "question": "How is the grade score computed?",
            "options": [],
        },
    }
    proposing = {
        "answerable": False,
        "clarify": {
            "kind": "term",
            "reads_as": "mapping",
            "term": SCORE,
            "question": "Which number should each grade count as?",
            "options": [{"label": o, "meaning": o, "refers": []} for o in OFFERED],
        },
    }
    left = [{"term": SCORE, "meaning": "use whatever you normally use", "asked": "formula"}]
    found, model = _by_spec(ASKED, formula, proposing, answered=left)
    assert len(model.calls) == 2
    sent = told(model.calls[1])
    assert "다시 묻지 마세요" in sent and "reads_as mapping" in sent
    assert found.status == "needs_clarification" and found.clarification is not None
    assert found.clarification.reads_as == "mapping"
    assert [o.label for o in found.clarification.options] == OFFERED
    # Proposed once already, the next reading is told to answer the rest only.
    known = KNOWN.model_copy(update={"terms": [_proposed()]})
    _, model = _by_spec(ASKED, formula, _counted(), answered=left, known=known)
    assert "reads_as mapping" not in told(model.calls[1])


def test_spec_an_agreed_proposal_is_applied_and_said_as_this_analysis_s_assumption():
    known = KNOWN.model_copy(update={"terms": [_proposed(AGREED)]})
    found, model = _by_spec(ASKED, _mapped_spec(GRADED), answered=_agreed(), known=known)
    assert found.status == "answered" and len(model.calls) == 1
    assert {k: float(v) for k, v in _figures(found).items()} == {"s1": 3.0, "s2": 2.0}
    [assumed] = [n for n in found.notes if n.code == "told.assumed"]
    assert assumed.params == {"term": SCORE, "assumption": AGREED}
    payload = json.loads(told(model.calls[0]))
    assert any(a.get("assumption") == AGREED for a in payload.get("answered", []))


def test_spec_a_proposal_taken_none_of_leaves_that_figure_out_and_answers_the_rest():
    asking_again = {
        "answerable": False,
        "clarify": {
            "kind": "term",
            "reads_as": "mapping",
            "term": SCORE,
            "question": "Which numbers?",
            "options": [{"label": o, "meaning": o, "refers": []} for o in OFFERED],
        },
    }
    known = KNOWN.model_copy(update={"terms": [_proposed()]})
    found, model = _by_spec(
        ASKED, asking_again, _counted(outputs=LEFT_OUT), answered=_took_none(), known=known
    )
    assert len(model.calls) == 2 and "다시 묻지 마세요" in told(model.calls[1])
    assert found.status == "answered"
    assert _figures(found) == {"s1": "2", "s2": "2"}
    [left] = [n for n in found.notes if n.code == "answer.figure_left_out"]
    assert left.params == {"figure": "average grade score", "needs": NEEDS}
    assert "answer.retried_partial" in _codes(found)


def test_spec_a_proposal_asked_again_after_the_rest_was_asked_is_refused_not_asked():
    asking_again = {
        "answerable": False,
        "clarify": {
            "kind": "term",
            "reads_as": "mapping",
            "term": SCORE,
            "question": "Which numbers?",
            "options": [{"label": o, "meaning": o, "refers": []} for o in OFFERED],
        },
    }
    known = KNOWN.model_copy(update={"terms": [_proposed()]})
    found, model = _by_spec(ASKED, asking_again, answered=_took_none(), known=known)
    assert len(model.calls) == 2
    assert found.status == "not_answerable" and found.clarification is None


# A mapping is proposed once in a conversation.


def test_a_mapping_is_proposed_once_by_its_word_or_by_the_column_it_maps():
    known = KNOWN.model_copy(update={"terms": [_proposed()]})
    grade = [TermRef(table="shop.reviews", column="grade")]

    class Way:
        def __init__(self, way, refers):
            self.way, self.refers = way, refers

    assert proposed_before(known, SCORE, [])
    assert proposed_before(known, "quality points", [Way("x", grade)])
    assert not proposed_before(known, "quality points", [])
    assert not proposed_before(KNOWN, SCORE, [])
    assert asked_before(known, SCORE, "meaning", [])
    options = options_of(KNOWN, SCORE, [Way(o, grade) for o in [*OFFERED, *OFFERED, "x", "y"]])
    assert [o.label for o in options] == OFFERED


# A figure is left out only after this conversation asked for what it needs and did not
# get it (proposals.left_unasked): left out on first sight, it is sent back once to be
# asked, and asked back if left out so again (BIRD-Interact 2026-12-05: never-asked
# figures left out on first sight, fewer asks, follow-up accuracy 26.0 to 19.0).

UNASKED = "never asked in this conversation"


def _no_formula() -> list[dict]:
    """An answer to a question back of how the grade score is computed that gave none."""
    return [{"term": SCORE, "meaning": "I don't know", "asked": "formula"}]


def _taught(term: str, synonyms=(), meaning: str = "I don't know") -> TermKnowledge:
    return TermKnowledge(
        term=term,
        meaning=meaning,
        synonyms=list(synonyms),
        source="conversation:c",
        added_by="alice",
        added_at=datetime(2026, 11, 30, tzinfo=UTC),
    )


def _computed_asked(term: str = SCORE) -> dict:
    return {
        "answerable": False,
        "clarify": {
            "kind": "term",
            "reads_as": "computed",
            "term": term,
            "question": f"How is the {term} computed?",
            "options": [],
        },
    }


def test_a_figure_is_asked_for_by_a_word_asked_so_written_in_its_words_or_needs():
    # Its word in full-width letters ("grade"), one with it in NFKC.
    left = AskedOutput(asked="average \uff47\uff52\uff41\uff44\uff45 score", needs="its formula")
    by_needs = AskedOutput(asked="quality", needs="how the Grade Score is computed")
    named = [left, by_needs]
    # Never asked: every one is unasked, even of a word the conversation answered otherwise.
    assert left_unasked(KNOWN, named, []) == named
    taught = KNOWN.model_copy(update={"terms": [_taught(SCORE, ["quality points"])]})
    assert left_unasked(taught, named, []) == named
    # Its formula asked (by its word, NFKC and case folded), or its synonym's; the figure
    # of its words left out, it was not given, and the figure needing it was asked too.
    assert left_unasked(KNOWN, named, ["Grade Score"]) == []
    synonym = AskedOutput(asked="quality points per store", needs="a formula")
    assert left_unasked(taught, [synonym], [SCORE]) == []
    # A mapping proposed and none taken; one agreed to is no figure to leave out.
    declined = KNOWN.model_copy(update={"terms": [_proposed()]})
    assert left_unasked(declined, named, []) == []
    agreed = KNOWN.model_copy(update={"terms": [_proposed(AGREED)]})
    assert left_unasked(agreed, named, []) == named
    # Another word asked says nothing of this one; a figure shown is none left out.
    assert left_unasked(KNOWN, named, ["store rank"]) == named
    assert left_unasked(KNOWN, [AskedOutput(asked=SCORE, column="s")], []) == []


# A word asked and answered that the answer does not leave out is what a figure is
# computed from, never what it lacks: a figure whose `needs` names it was never asked
# for itself (BIRD-Interact 2026-12-09: 'the classification' left out for the category
# cut-offs on the Battery Efficiency Ratio, whose formula the person gave). Each wording:
# the word whose formula was given, the figure computed from it by cut-offs, the figure's
# word as a question back asks it, and what the figure needs.
WORDINGS = {
    "en": (
        "grade score",
        "each store's grade band",
        "grade band",
        "the band names and their grade score cut-offs",
    ),
    "ko": ("평점 점수", "매장별 평점 구간", "평점 구간", "구간 이름과 평점 점수의 경계값"),
    "ja": ("評価スコア", "店舗ごとの評価区分", "評価区分", "区分の名前と評価スコアの境界値"),
}


@pytest.mark.parametrize("language", WORDINGS)
def test_a_figure_needing_a_word_whose_formula_was_given_was_never_asked(language):
    word, figure, _, needs = WORDINGS[language]
    band = AskedOutput(asked=figure, needs=needs)
    scored = AskedOutput(asked=word, column="s")
    # Its formula given: shown, or no figure of its own; either way the band was never
    # asked, and is asked back.
    assert left_unasked(KNOWN, [scored, band], [word]) == [band]
    assert left_unasked(KNOWN, [band], [word]) == [band]
    given = KNOWN.model_copy(update={"terms": [_taught(word, meaning="A 4, B 3, C 2, D 1")]})
    assert left_unasked(given, [scored, band], [word]) == [band]


@pytest.mark.parametrize("language", WORDINGS)
def test_a_figure_needing_a_word_asked_and_not_given_is_left_out(language):
    word, figure, _, needs = WORDINGS[language]
    band = AskedOutput(asked=figure, needs=needs)
    # Its formula asked, and the answer leaves its own figure out too: not given.
    unscored = AskedOutput(asked=word, needs="its formula")
    assert left_unasked(KNOWN, [unscored, band], [word]) == []
    # A number for each value proposed, and none taken.
    declined = KNOWN.model_copy(update={"terms": [_proposed(term=word)]})
    assert left_unasked(declined, [band], []) == []


@pytest.mark.parametrize("language", WORDINGS)
def test_a_figure_asked_for_itself_and_not_given_is_left_out_never_asked_again(language):
    # Its own word asked how it is computed, and still left out: never asked a third
    # time (query/semantics/mappings.md), whatever its needs names.
    word, figure, asked_as, needs = WORDINGS[language]
    band = AskedOutput(asked=figure, needs=needs)
    scored = AskedOutput(asked=word, column="s")
    assert left_unasked(KNOWN, [scored, band], [word, asked_as]) == []
    assert left_unasked(KNOWN, [AskedOutput(asked=figure, needs="?")], [asked_as]) == []


def test_spec_a_figure_left_out_never_asked_is_sent_back_once_then_asked():
    executed: list[str] = []
    found, model = _by_spec(ASKED, _counted(outputs=LEFT_OUT), _computed_asked(), executed=executed)
    assert len(model.calls) == 2
    sent = told(model.calls[1])
    assert UNASKED in sent and f"'average grade score' needs {NEEDS}" in sent
    assert "reads_as computed or condition" in sent
    assert found.status == "needs_clarification" and executed == []
    assert found.clarification is not None and found.clarification.term == SCORE
    assert found.clarification.reads_as == "computed"
    assert "answer.figure_left_out" not in _codes(found)


def test_spec_a_figure_left_out_again_unasked_is_asked_back_never_a_partial_answer():
    executed: list[str] = []
    found, model = _by_spec(ASKED, _counted(outputs=LEFT_OUT), executed=executed)
    assert len(model.calls) == 2 and executed == []
    assert found.status == "needs_clarification" and found.clarification is not None
    assert found.clarification.term == "average grade score"
    assert found.clarification.reads_as == "computed" and found.clarification.options == []
    assert "answer.figure_left_out" not in _codes(found)


def test_spec_a_figure_whose_formula_was_asked_and_not_given_is_left_out_as_a_part():
    known = KNOWN.model_copy(update={"terms": [_taught(SCORE)]})
    found, model = _by_spec(ASKED, _counted(outputs=LEFT_OUT), answered=_no_formula(), known=known)
    assert found.status == "answered" and len(model.calls) == 1
    assert _figures(found) == {"s1": "2", "s2": "2"}
    [left] = [n for n in found.notes if n.code == "answer.figure_left_out"]
    assert left.params == {"figure": "average grade score", "needs": NEEDS}


def test_spec_a_figure_whose_mapping_was_declined_is_left_out_as_a_part():
    known = KNOWN.model_copy(update={"terms": [_proposed()]})
    found, model = _by_spec(ASKED, _counted(outputs=LEFT_OUT), answered=_took_none(), known=known)
    assert found.status == "answered" and len(model.calls) == 1
    assert "answer.figure_left_out" in _codes(found)


def test_direct_a_figure_left_out_never_asked_is_sent_back_once_then_asked():
    asking = {
        "answerable": False,
        "reason": "no formula for the grade score",
        "undefined": [{"term": SCORE, "kind": "meaning", "question": "How is it computed?"}],
    }
    executed: list[str] = []
    writer = _writer(_sql(COUNTED, outputs=LEFT_OUT), asking)
    found = _directly(ASKED, writer, executed=executed)
    assert len(writer.calls) == 2
    sent = told(writer.calls[1])
    assert sent.startswith("A figure the question asks was left out")
    assert UNASKED in sent and "undefined kind meaning" in sent
    assert found.status == "needs_clarification" and executed == []
    assert found.clarification is not None and found.clarification.term == SCORE


def test_direct_a_figure_left_out_again_unasked_is_asked_back_never_a_partial_answer():
    executed: list[str] = []
    writer = _writer(_sql(COUNTED, outputs=LEFT_OUT))
    found = _directly(ASKED, writer, executed=executed)
    assert len(writer.calls) == 2 and executed == []
    assert found.status == "needs_clarification" and found.clarification is not None
    assert found.clarification.term == "average grade score"
    assert found.clarification.reads_as == "computed"
    assert "answer.figure_left_out" not in _codes(found)


def test_direct_a_figure_whose_formula_was_asked_and_not_given_is_left_out_as_a_part():
    writer = _writer(_sql(COUNTED, outputs=LEFT_OUT))
    known = KNOWN.model_copy(update={"terms": [_taught(SCORE)]})
    found = _directly(ASKED, writer, answered=_no_formula(), known=known)
    assert found.status == "answered" and len(writer.calls) == 1
    assert found.rows == [["s1", "2"], ["s2", "2"]]
    [left] = [n for n in found.notes if n.code == "answer.figure_left_out"]
    assert left.params == {"figure": "average grade score", "needs": NEEDS}


def test_direct_a_figure_whose_mapping_was_declined_is_left_out_as_a_part():
    writer = _writer(_sql(COUNTED, outputs=LEFT_OUT))
    known = KNOWN.model_copy(update={"terms": [_proposed()]})
    found = _directly(ASKED, writer, answered=_took_none(), known=known)
    assert found.status == "answered" and len(writer.calls) == 1
    assert "answer.figure_left_out" in _codes(found)


# The person gave the grade score's formula; the band, read from it by cut-offs no one
# gave, was never asked: sent back once, then asked back, on either path. Asked how it is
# computed and not given, it is left out, never asked again.

BANDED = "Review count, average grade score and grade band by store"
GIVEN = "counting A as 4, B as 3, C as 2 and D as 1"
BAND_NEEDS = "the band names and their grade score cut-offs"
BANDED_OUTPUTS = [
    {"asked": "store", "column": "store"},
    {"asked": "review count", "column": "reviews"},
    {"asked": "average grade score", "column": SCORE},
    {"asked": "grade band", "column": "", "needs": BAND_NEEDS},
]
BAND_UNGIVEN = {"term": "grade band", "meaning": "I don't know", "asked": "formula"}


def _formula_given(*more: dict) -> list[dict]:
    """The answers to the questions back: the grade score's formula, given."""
    return [{"term": SCORE, "meaning": GIVEN, "asked": "formula"}, *more]


def _given_known(*more: TermKnowledge):
    return KNOWN.model_copy(update={"terms": [_taught(SCORE, meaning=GIVEN), *more]})


def test_spec_a_figure_needing_a_word_whose_formula_was_given_is_asked_back():
    executed: list[str] = []
    spec = _mapped_spec(GRADED, outputs=BANDED_OUTPUTS)
    found, model = _by_spec(
        BANDED, spec, answered=_formula_given(), known=_given_known(), executed=executed
    )
    assert len(model.calls) == 2
    sent = told(model.calls[1])
    assert UNASKED in sent and f"'grade band' needs {BAND_NEEDS}" in sent
    assert found.status == "needs_clarification" and executed == []
    assert found.clarification is not None and found.clarification.term == "grade band"
    assert found.clarification.reads_as == "computed"
    assert "answer.figure_left_out" not in _codes(found)


def test_spec_a_figure_asked_how_it_is_computed_and_not_given_is_never_asked_again():
    found, model = _by_spec(
        BANDED,
        _mapped_spec(GRADED, outputs=BANDED_OUTPUTS),
        answered=_formula_given(BAND_UNGIVEN),
        known=_given_known(_taught("grade band")),
    )
    assert found.status == "answered" and len(model.calls) == 1
    assert {k: float(v) for k, v in _figures(found).items()} == {"s1": 3.0, "s2": 2.0}
    [left] = [n for n in found.notes if n.code == "answer.figure_left_out"]
    assert left.params == {"figure": "grade band", "needs": BAND_NEEDS}


def test_direct_a_figure_needing_a_word_whose_formula_was_given_is_asked_back():
    executed: list[str] = []
    writer = _writer(_sql(SCORED, outputs=BANDED_OUTPUTS))
    found = _directly(
        BANDED, writer, answered=_formula_given(), known=_given_known(), executed=executed
    )
    assert len(writer.calls) == 2 and executed == []
    sent = told(writer.calls[1])
    assert sent.startswith("A figure the question asks was left out") and UNASKED in sent
    assert found.status == "needs_clarification" and found.clarification is not None
    assert found.clarification.term == "grade band"
    assert found.clarification.reads_as == "computed"


def test_direct_a_figure_asked_how_it_is_computed_and_not_given_is_never_asked_again():
    writer = _writer(_sql(SCORED, outputs=BANDED_OUTPUTS))
    found = _directly(
        BANDED,
        writer,
        answered=_formula_given(BAND_UNGIVEN),
        known=_given_known(_taught("grade band")),
    )
    assert found.status == "answered" and len(writer.calls) == 1
    assert found.rows == [["s1", "2", "3.0"], ["s2", "2", "2.0"]]
    [left] = [n for n in found.notes if n.code == "answer.figure_left_out"]
    assert left.params == {"figure": "grade band", "needs": BAND_NEEDS}


# A value given with its number is read as that number: the pair, not the number alone.

REVERSED = {"A": 1, "B": 2, "C": 3, "D": 4}


def test_a_text_pairs_each_value_with_the_number_where_it_stands():
    values = ["A", "B", "C", "D"]
    want = {"A": (1.0,), "B": (2.0,), "C": (3.0,), "D": (4.0,)}
    assert paired("A=1, B=2, C=3, D=4", values) == want
    assert paired("등급 A는 1점, B는 2점, C는 3점, D는 4점", values) == want
    assert paired("1 for A, 2 for B, 3 for C, 4 for D", values) == want
    assert paired("A, B, C and D as 1, 2, 3 and 4", values) == want
    assert paired("1, 2, 3, 4 for A, B, C and D", values) == want
    # One value, a value written twice, or numbers that pair no one way: no pairing.
    assert paired("grade A customers over 30 days", values) == {}
    assert paired("A=1, B=2, C=3, A again", values) == {}
    assert paired("A 1 2 B", values) == {}


def test_a_mapping_moving_a_pair_given_writes_every_number_given_and_is_unsourced():
    given = ["Count A=1, B=2, C=3, D=4."]
    told = Mapping("grade", "", tuple((v, float(n)) for v, n in REVERSED.items()))
    assert unsourced([told], given) == []
    turned = Mapping("grade", "", tuple((v, float(n)) for v, n in GRADED.items()))
    [moved] = unsourced([turned], given)
    assert moved.missing == () and [v for v, _, _ in moved.moved] == ["A", "B", "C", "D"]
    assert "'A' → 4 (받은 대응: 'A' → 1)" in moved.said()
    one = Mapping("grade", "", (("A", 1.0), ("B", 3.0), ("C", 2.0), ("D", 4.0)))
    [swapped] = unsourced([one], given)
    assert list(swapped.moved) == [("B", 3.0, (2.0,)), ("C", 2.0, (3.0,))]
    # Two texts pairing a value otherwise say nothing of it: its number is only present.
    torn = ["Count A=1, B=2, C=3, D=4.", "Or A=4, B=3, C=2, D=1."]
    assert unsourced([turned], torn) == []


def test_a_value_whose_part_writes_several_numbers_is_held_to_being_one_of_them():
    # A formula written by cases: the number of each case stands with another part's.
    by_case = (
        r"SHELF = \begin{cases} 0.9 - \frac{draft}{10} & \text{if seal = 'Tight'} "
        r"\\ 0.6 - \frac{draft}{20} & \text{if seal = 'Loose'} "
        r"\\ 0.3 & \text{if seal = 'Torn'} \end{cases}"
    )
    values = ["Tight", "Loose", "Torn"]
    assert paired(by_case, values) == {
        "Tight": (10.0, 0.9),
        "Loose": (20.0, 0.6),
        "Torn": (0.3,),
    }
    right = Mapping("seal", "", (("Tight", 0.9), ("Loose", 0.6), ("Torn", 0.3)))
    assert unsourced([right], [by_case]) == []
    # A number of another value's part is still none of its own.
    turned = Mapping("seal", "", (("Tight", 0.6), ("Loose", 0.9), ("Torn", 0.3)))
    [moved] = unsourced([turned], [by_case])
    assert moved.missing == ()
    assert list(moved.moved) == [("Tight", 0.6, (10.0, 0.9)), ("Loose", 0.9, (20.0, 0.6))]
    assert "'Tight' → 0.6 (받은 대응: 'Tight' → 10 또는 0.9)" in moved.said()


def test_texts_that_share_a_number_for_a_value_are_held_together_and_apart_say_nothing():
    several = "Top is 5 points with weight 2, Mid is 3 points with weight 1."
    alone = "Top 5, Mid 3."
    read = Mapping("band", "", (("Top", 5.0), ("Mid", 3.0)))
    weighed = Mapping("band", "", (("Top", 2.0), ("Mid", 1.0)))
    turned = Mapping("band", "", (("Top", 3.0), ("Mid", 5.0)))
    for given in ([several, alone], [alone, several]):
        assert unsourced([read], given) == []
        assert unsourced([weighed], given) == []
        [moved] = unsourced([turned], given)
        assert [v for v, _, _ in moved.moved] == ["Top", "Mid"]
    # A third pairing it with neither: the three say no one thing of the value.
    assert unsourced([turned], [several, alone, "Top 9, Mid 8, of 3 and 5."]) == []


def test_unspaced_japanese_points_are_evidence_only_for_their_exact_grade_pairs():
    grade = Mapping("grade", "", (("Fine", 3.0), ("Fair", 1.0)))
    given = "出荷検査時の各梱包を使い、Fineを3点、Fairを1点として数えてください。"
    assert not unsourced([grade], [given])
    assert not unsourced([grade], ["Fineは3点、Fairは1点。"])
    assert not unsourced([grade], ["Score Fine as 3 and Fair as 1."])
    assert not unsourced([grade], ["Fine은 3점, Fair는 1점."])
    for words in (
        "FineをA3B、FairをA1B。",
        "Fineを第3位、Fairを第1位。",
        "Fineを3%、Fairを1%。",
        "Fineを3点検、Fairを1点検。",
        "FineとFairの所得は年3万から年1万。",
        "Fineを3点ではなく、Fairを1点ではなく計算する。",
        "Fineを3点としない。Fairを1点としない。",
        "Fineを3点、Fairを1点として採点しない。",
    ):
        assert unsourced([grade], [words])
    assert unsourced([Mapping("grade", "", (("Fine", 1.0), ("Fair", 3.0)))], [given])
    assert unsourced([Mapping("grade", "", (*grade.pairs, ("Other", 3.0)))], [given])
    assert unsourced([Mapping("grade", "", grade.pairs, otherwise=3.0)], [given])
    # Conflicting evidence does not establish either score.
    assert unsourced([grade], [given, "Fineを1点、Fairを3点。"])


def test_a_note_in_brackets_after_japanese_points_ends_the_number():
    for opened, closed in (("\uff08", "\uff09"), ("(", ")")):
        given = "、".join(
            f"{grade}は{points}点{opened}重み{weight}{closed}"
            for grade, points, weight in (("Low", 3, 1), ("Medium", 2, 2), ("High", 1, 3))
        )
        assert (
            unsourced([Mapping("grade", "", (("Low", 3), ("Medium", 2), ("High", 1)))], [given])
            == []
        )
        [moved] = unsourced(
            [Mapping("grade", "", (("Low", 4), ("Medium", 2), ("High", 1)))], [given]
        )
        assert "4" in moved.said()


def test_spec_a_mapping_given_in_the_question_with_its_pairs_moved_is_sent_back():
    asked = f"{ASKED}, counting A as 1, B as 2, C as 3 and D as 4"
    found, model = _by_spec(asked, _mapped_spec(GRADED), _mapped_spec(REVERSED))
    assert len(model.calls) == 2 and "받은 대응: 'A' → 1" in told(model.calls[1])
    assert found.status == "answered"
    assert {k: float(v) for k, v in _figures(found).items()} == {"s1": 2.0, "s2": 3.0}


def test_direct_a_case_with_its_pairs_moved_is_sent_back_once_and_never_run():
    asked = f"{ASKED}, counting A as 1, B as 2, C as 3 and D as 4"
    executed: list[str] = []
    writer = _writer(_sql(SCORED))
    found = _directly(asked, writer, executed=executed)
    assert len(writer.calls) == 2 and "받은 대응: 'D' → 4" in told(writer.calls[1])
    assert found.status != "answered" and not [s for s in executed if "CASE" in s]
