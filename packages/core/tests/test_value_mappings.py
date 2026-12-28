"""A number a calculation reads each value of a column as is never assumed (2026-12-05
ruling): computed only from one the question, the person's answers, a document or a
definition gives; one the person agreed to among Knoria's proposals is this analysis's
assumption, said in the answer; one no one gave is asked with concrete proposals once, and
then the figure is left out and named with what it needs, the rest answered. Made-up
schema: a review table whose grade column holds A to D."""

import json
import sys
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path as FilePath

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import Assumption, TermKnowledge, TermRef, ValueLabel
from core.query.answer import answer
from core.query.asked_outputs import AskedOutput
from core.query.direct import answer_directly
from core.query.engines import Authored, ReplayEngine, SpecRequest
from core.query.given_numbers import TOOL, given_in
from core.query.path import Path
from core.query.proposals import asked_before, left_unasked, options_of, proposed_before
from core.query.spec import QuerySpec
from core.query.told_parts import column_said, spec_unsourced, told_with
from core.query.told_parts import unsourced as told_unsourced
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
    # The writer is told of each by its column, or as the list it is.
    assert (simple.named(), listed[0].named()) == ("grade", "VALUES")
    # An ordering is no figure; a CASE giving a column is no mapping.
    assert sql_mappings("SELECT grade FROM t ORDER BY CASE grade WHEN 'A' THEN 1 ELSE 2 END") == []
    assert sql_mappings("SELECT CASE WHEN grade = 'A' THEN amt END FROM t") == []


@pytest.mark.parametrize(
    "half, read",
    [
        ("0.5", 0.5),
        ("CAST('0.5' AS DECIMAL(2, 1))", 0.5),
        ("DECIMAL '0.5'", 0.5),
        ("-CAST('0.5' AS DECIMAL(2, 1))", -0.5),
        ("TRY_CAST('0.5' AS DOUBLE)", 0.5),
        ("CAST(CAST('0.5' AS VARCHAR) AS DOUBLE)", 0.5),
        # A text is the text it is, whatever it looks like; and no number at all.
        ("'0.5'", None),
        ("CAST('0.5' AS VARCHAR)", None),
        ("CAST('half' AS DOUBLE)", None),
    ],
)
def test_a_number_is_read_however_the_query_writes_it(half, read):
    sql = f"SELECT SUM(CASE grade WHEN 'A' THEN 3 WHEN 'B' THEN {half} END) FROM t"
    found = [dict(m.pairs) for m in sql_mappings(sql)]
    assert found == ([{"A": 3, "B": read}] if read is not None else []), found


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


def _writer(*written: dict, given=(), fails: bool = False):
    """A fake writer, and beside it the reading of numbers the texts say in words
    (given_numbers): its requests kept apart (`readings`), answered with `given`, or failing."""

    class Writer(FakeModel):
        def __init__(self) -> None:
            super().__init__({})
            self.readings: list[dict] = []

        def converse(self, **request):
            if request["toolConfig"]["toolChoice"].get("tool", {}).get("name") != TOOL:
                self.spec = written[min(len(self.calls), len(written) - 1)]
                return super().converse(**request)
            self.readings.append(request)
            if fails:
                raise RuntimeError("model down")
            use = {"name": TOOL, "input": {"given": list(given)}}
            return {
                "output": {"message": {"content": [{"toolUse": use}]}},
                "usage": {"inputTokens": 500, "outputTokens": 7},
            }

    return Writer()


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


def test_direct_a_writing_told_of_another_thing_is_held_to_its_numbers_too():
    """Run once, its grades are no list as asked: written again for that alone, a SQL reading
    the grades as numbers no one gave is not run, and the first one's answer stands."""
    grades = {"asked": "grades of each store", "column": "grades", "form": "list"}
    listed = COUNTED.replace('COUNT(*) AS "reviews"', 'MAX(r.grade) AS "grades"')
    scored = SCORED.replace('COUNT(*) AS "reviews"', 'ARRAY_AGG(r.grade) AS "grades"')
    executed: list[str] = []
    writer = _writer(_sql(listed, outputs=[grades]), _sql(scored, outputs=[grades]))
    found = _directly("Grades by store", writer, executed=executed)
    assert len(writer.calls) == 2 and "grades of each store" in told(writer.calls[1])
    assert found.status == "answered" and found.rows == [["s1", "C"], ["s2", "D"]]
    assert executed and not [s for s in executed if "CASE" in s]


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


def _by_spec(question: str, *specs: dict, answered=(), known=KNOWN, executed=None, **more):
    model = _writer(*specs)
    found = answer(
        question, known, client=model, model_id="m", run_sql=_run(executed), today=T,
        answered=list(answered), **more,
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


def _labelled(of, label: str, **changed):
    """A table whose grade column is labelled `label`."""
    columns = [
        c.model_copy(update={"label": label}) if c.name == "grade" else c for c in of.columns
    ]
    return of.model_copy(update={"columns": columns, **changed})


def test_the_column_no_one_gave_numbers_for_is_named_as_the_catalog_labels_it():
    """Asked back, or refused, by the name a person knows it by, never by a table's id."""
    known = snapshot([_labelled(REVIEWS, "Review grade")])
    asked = _directly(ASKED, _writer(_sql(SCORED)), known=known).clarification
    assert asked is not None and "'Review grade'" in asked.question
    found, _ = _by_spec(ASKED, _mapped_spec(GRADED), known=known)
    assert found.status == "not_answerable" and "'Review grade'" in found.message
    assert "shop.reviews" not in found.message


@pytest.mark.parametrize(
    ("other", "named"),
    [
        ("Review grade", "Review grade"),
        ("Old grade", "grade"),  # two labels between them: the name they share
    ],
)
def test_a_column_two_tables_have_is_named_by_the_label_they_share(other, named):
    old = _labelled(REVIEWS, other, id="shop.old", name="old")
    known = snapshot([_labelled(REVIEWS, "Review grade"), old])
    [of_a_query] = told_unsourced([], SCORED, known)
    assert column_said(of_a_query, known) == named
    # A spec names its table too: that table's label alone.
    [of_a_spec] = spec_unsourced(known, QuerySpec.model_validate(_mapped_spec(GRADED)))
    assert column_said(of_a_spec, known) == "Review grade"


def test_spec_given_again_is_computed_by_the_numbers_it_was_kept_with():
    """One its answer rested on once: no text is read for its numbers again, nor is it asked
    of the writer that is not there."""
    given: list[SpecRequest] = []

    class Again(ReplayEngine):
        def author(self, request: SpecRequest) -> Authored:
            given.append(request)
            return super().author(request)

    kept = QuerySpec.model_validate(_mapped_spec(GRADED))
    found = answer(
        ASKED, KNOWN, client=None, model_id="m", run_sql=_run(), today=T, engine=Again(kept)
    )
    assert found.status == "answered" and len(given) == 1
    assert {k: float(v) for k, v in _figures(found).items()} == {"s1": 3.0, "s2": 2.0}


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
    # A value's own digits are none of the numbers; one written right after it is.
    for piece in ("1등급=4, 2등급=3", "4 for 1등급, 3 for 2등급", "1등급4점, 2등급3점"):
        assert paired(piece, ["1등급", "2등급"]) == {"1등급": (4.0,), "2등급": (3.0,)}, piece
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
    # The number alone, as a weight or a factor is given.
    for words in (
        "Fineは3、Fairは1です。",
        "Fineに3を掛け、Fairは1とする。",
        "Fineは3倍、Fairは1倍。",
    ):
        assert not unsourced([grade], [words])
    for words in (
        "FineをA3B、FairをA1B。",
        "Fineを第3位、Fairを第1位。",
        "Fineを3%、Fairを1%。",
        "Fineを3点検、Fairを1点検。",
        "Fineは3件、Fairは1件。",
        "Fineは3位、Fairは1位。",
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


# Numbers a person gave for each channel, where they stand before and after each, and another
# scale of the same channels.
FACTORS = Mapping("channel", "", (("web", 1.2), ("app", 1.0), ("store", 0.8)))
RISK = {
    "en": "The channel risk is web 1, app 2, store 3.",
    "ko": "채널 위험 점수는 web 1점, app 2점, store 3점이다.",
    "ja": "チャネルの危険度はweb 1点、app 2点、store 3点とする。",
}
EITHER_WAY = {
    "en": (
        "1.2 if web, 1.0 if app, 0.8 if store, 0 for anything else.",
        "From 2026, web is 1.2, app 1.0 and store 0.8.",
    ),
    "ko": (
        "1.2는 web, 1.0은 app, 0.8은 store이고 그 밖에는 0이야.",
        "2026년부터 web은 1.2, app은 1.0, store는 0.8이야.",
    ),
    "ja": (
        "1.2 はweb、 1.0 はapp、 0.8 はstore、その他は 0 です。",
        "2026年から web は 1.2、app は 1.0、store は 0.8 です。",
    ),
}


@pytest.mark.parametrize("language", sorted(RISK))
def test_a_mapping_a_text_may_say_whole_is_as_given_whatever_another_text_pairs(language):
    """2026-12-27: weights told in reply were "given by no one", and a document's points for
    the same values were to be written in their place."""
    values = [v for v, _ in FACTORS.pairs]
    for said in EITHER_WAY[language]:
        assert paired(said, values) == {}, said  # before each number, or after it
        for given in ([said, RISK[language]], [RISK[language], said]):
            assert unsourced([FACTORS], given) == [], said
        # One that no way of it reads is held to what the other text pairs.
        turned = replace(FACTORS, pairs=(("web", 0.8), ("app", 1.0), ("store", 1.2)))
        [moved] = unsourced([turned], [said, RISK[language]])
        assert [v for v, _, _ in moved.moved] == ["web", "app", "store"]
    # A value the text does not write is of its rest: a number of it, never another's.
    rest = EITHER_WAY[language][0].replace("store", "kiosk")
    both = Mapping("channel", "", (("web", 1.2), ("app", 1.0), ("store", 0.0)))
    assert unsourced([both], [rest, RISK[language]]) == []
    [moved] = unsourced(
        [replace(both, pairs=(*both.pairs[:2], ("store", 2.0)))], [rest, RISK[language]]
    )
    assert ("store", 2.0, (3.0,)) in moved.moved


def test_a_value_filled_up_with_spaces_is_as_long_as_it_is_written():
    """A CHAR column's value: the number right after it was read as a part of it."""
    values = [v.ljust(20) for v, _ in FACTORS.pairs]
    padded = replace(FACTORS, pairs=tuple((v.ljust(20), n) for v, n in FACTORS.pairs))
    for said in (
        "web 1.2, app 1.0, store 0.8",
        "web은 1.2, app은 1.0, store는 0.8",
        "webは1.2、appは1.0、storeは0.8",
    ):
        assert paired(said, values) == dict(zip(values, [(1.2,), (1.0,), (0.8,)], strict=True))
        limits = f"{said}. A day takes back up to web 300, app 200, store 50."
        assert unsourced([padded], [limits.replace("は", "は ")]) == []


# What a person changes the number of one value to, in their question.
CHANGED = {
    "en": "What if the web factor were 1.5?",
    "ko": "web 계수를 1.5로 바꾸면?",
    "ja": "webの係数を1.5に変えると?",
}


@pytest.mark.parametrize("language", sorted(CHANGED))
def test_a_number_the_person_says_of_one_value_alone_is_theirs_whatever_was_given(language):
    given = ["web 1.2, app 1.0, store 0.8"]
    changed = replace(FACTORS, pairs=(("web", 1.5), ("app", 1.0), ("store", 0.8)))
    asked = CHANGED[language]
    [moved] = unsourced([changed], [asked, *given])  # of a document's words, it is not
    assert list(moved.moved) == [("web", 1.5, (1.2,))]
    assert unsourced([changed], [asked, *given], own_words=[asked]) == []
    # The rest of them as the text that gives them says it either way.
    either = [*EITHER_WAY[language], RISK[language]]
    assert unsourced([changed], [asked, *either], own_words=[asked]) == []
    # The number of no other value, and no other number of it.
    for pairs in (
        (("web", 1.5), ("app", 1.5), ("store", 0.8)),
        (("web", 1.4), ("app", 1.0), ("store", 0.8)),
    ):
        [found] = unsourced([replace(FACTORS, pairs=pairs)], [asked, *given], own_words=[asked])
        assert [v for v, _, _ in found.moved] == [v for v, n in pairs if n in (1.5, 1.4)][-1:]
    # Said beside another value, which of the two it is of is not said.
    both = asked.replace("web", "web, app")
    assert unsourced([changed], [both, *given], own_words=[both])


@pytest.mark.parametrize("language", sorted(CHANGED))
def test_a_number_a_document_writes_with_one_value_is_no_change_of_the_one_given(language):
    """An A order ships within 5 days: no grade A read as 5 where a text gives it 4."""
    says = {
        "en": "Grade A ships within 5 days.",
        "ko": "A 등급은 5일 안에 보낸다.",
        "ja": "A等級は5日以内に発送する。",
    }[language]
    word = "shipping promise"
    term = TermKnowledge(
        term=word,
        meaning=says,
        source="document:kb",
        added_by="document",
        added_at=datetime(2026, 11, 30, tzinfo=UTC),
    )
    defined = DocumentDefinition(
        word=word, meaning=says, document_id="kb", document_name="a.txt", candidate_id="c1"
    )
    ruled, held = KNOWN.model_copy(), KNOWN.model_copy(update={"terms": [term]})
    ruled._document_rules = [{"kind": "metric", "about": word, "says": says}]
    held._document_definitions = [defined]
    changed = QuerySpec.model_validate(_mapped_spec(GRADED | {"A": 5}))
    for known in (ruled, held):
        with told_with([], [TOLD]):
            [found] = spec_unsourced(known, changed)
        assert "'A' → 5 (받은 대응: 'A' → 4)" in str(found)
        with told_with([], [TOLD, says]):  # the person's own, whatever else says it
            assert spec_unsourced(known, changed) == []


# The scores told in an earlier turn, and the question that changes one.
TOLD_BEFORE = {
    "en": ("grade score", "A is 4, B is 3, C is 2 and D is 1.", "What if grade A counted 5?"),
    "ko": ("등급 점수", "A는 4점, B는 3점, C는 2점, D는 1점이야.", "A 등급을 5점으로 보면?"),
    "ja": ("等級の点数", "Aは 4点、Bは 3点、Cは 2点、Dは 1点です。", "A等級を5点とすると?"),
}


@pytest.mark.parametrize("language", sorted(TOLD_BEFORE))
def test_a_question_that_changes_the_number_of_one_value_is_computed_with_it(language):
    word, told_, asked = TOLD_BEFORE[language]
    changed = _mapped_spec(GRADED | {"A": 5})
    before = [{"term": word, "meaning": told_, "asked": "formula"}]
    # Said by the question, or in reply to what it asked back.
    for question, replies in ((asked, []), (ASKED, [{"term": "A", "meaning": asked}])):
        found, model = _by_spec(
            question, changed, answered=[*before, *replies], told_earlier=[word]
        )
        assert found.status == "answered" and len(model.calls) == 1, question
        assert {k: float(v) for k, v in _figures(found).items()} == {"s1": 3.5, "s2": 2.0}
        assert not [c for c in _codes(found) if "mapping" in c]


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


# What is no number given to a value, and what a text says of one in other figures.


def test_a_list_or_a_case_that_only_orders_the_rows_is_no_mapping():
    listed = "(VALUES ('A', 4), ('B', 3)) AS v(g, place)"
    joined = f"FROM shop.reviews r JOIN {listed} ON r.grade = v.g"
    for ordering in (
        f"SELECT v.g, COUNT(*) {joined} GROUP BY v.g, v.place ORDER BY v.place",
        f"SELECT v.g, COUNT(*) {joined} GROUP BY v.g ORDER BY MIN(v.place)",
        "WITH v(g, place) AS (VALUES ('A', 4), ('B', 3)) SELECT g FROM v ORDER BY place DESC",
        # Passed on under another name by a select that is no result, then ordered by.
        f"WITH w AS (SELECT v.g, MAX(v.place) AS nth {joined} GROUP BY v.g) "
        "SELECT g FROM w ORDER BY nth",
        "WITH w AS (SELECT grade, CASE grade WHEN 'A' THEN 4 ELSE 3 END AS place "
        "FROM shop.reviews) SELECT grade FROM w GROUP BY grade, place ORDER BY place",
        # Under its own name, and written as another type.
        f"WITH w AS (SELECT v.g, v.place {joined}) SELECT g FROM w ORDER BY place",
        f"WITH w AS (SELECT v.g, CAST(v.place AS DOUBLE) AS nth {joined}) "
        "SELECT g FROM w ORDER BY nth",
        f"WITH w AS (SELECT v.g, MAX(v.place) AS place {joined} GROUP BY v.g) "
        "SELECT g FROM w ORDER BY place",
        "WITH w AS (SELECT grade, CAST(CASE grade WHEN 'A' THEN 4 ELSE 3 END AS INTEGER) AS place "
        "FROM shop.reviews) SELECT grade FROM w GROUP BY grade, place ORDER BY place",
    ):
        assert sql_mappings(ordering) == [], ordering
    for figure in (
        f"SELECT v.g, v.place {joined} ORDER BY v.place",  # shown
        f"SELECT v.g, AVG(v.place) {joined} GROUP BY v.g",  # computed with
        f"SELECT v.g, MAX(v.place) AS top {joined} GROUP BY v.g",  # shown as the greatest
        f"SELECT v.g {joined} WHERE v.place > 3 ORDER BY v.place",  # compared
        f"SELECT * {joined} ORDER BY v.place",
        f"WITH w AS (SELECT v.g, v.place AS nth {joined}) SELECT g, SUM(nth) FROM w GROUP BY g",
        f"SELECT 1 AS one, * {joined} ORDER BY v.place",
        f"SELECT v.g {joined} UNION ALL SELECT CAST(v.place AS VARCHAR) {joined}",
        f"SELECT CAST(v.place AS VARCHAR) {joined} UNION ALL SELECT v.g {joined}",
        f"(SELECT v.g, v.place {joined} ORDER BY v.place LIMIT 2)",
        "WITH w AS (SELECT store_cd, SUM(CASE grade WHEN 'A' THEN 4 ELSE 3 END) AS total FROM t "
        "GROUP BY store_cd) SELECT store_cd, total FROM w",  # computed with, by no name of its own
        "SELECT v.g, v.place FROM (VALUES ('A', 4)) AS v(g, place)",  # a list of one
        "SELECT grade, CASE grade WHEN 'A' THEN 4 ELSE 3 END AS place FROM t ORDER BY place",
        "SELECT AVG(CASE grade WHEN 'A' THEN 4 ELSE 3 END) FROM t",
        "SELECT v.g FROM (VALUES ('A', 4), ('B', 3)) AS v ORDER BY 1",  # its number unnamed
        # In a WITH it is not named by the columns of the query around that: shown here as the
        # first of them, whatever the second is.
        "SELECT q.mark FROM (WITH v AS (VALUES ('A', 4), ('B', 3)) SELECT v._col1, r.place "
        "FROM shop.reviews r JOIN v ON r.grade = v._col0) AS q(mark, place) ORDER BY q.place",
        # The columns named around it are fewer than its own.
        "SELECT q.mark FROM (SELECT v._col1 FROM (VALUES ('A', 4), ('B', 3)) AS v) AS q(mark)",
    ):
        assert len(sql_mappings(figure)) == 1, figure


def test_a_star_shows_the_numbers_of_what_it_is_of_alone():
    """One that names its source is of that source's columns, through as many selects and stars
    as they pass. A table's are the catalog's: what orders its rows from beside is not shown."""
    listed = "(VALUES ('A', 4), ('B', 3)) AS v(g, place)"
    joined = f"FROM shop.reviews r JOIN {listed} ON r.grade = v.g"
    graded = "SELECT grade FROM shop.reviews"
    scored = "SELECT grade, CASE grade WHEN 'A' THEN 4 ELSE 3 END AS place FROM shop.reviews"
    for figure in (
        f"SELECT v.* {joined} ORDER BY v.place",
        f"WITH w AS ({scored}) SELECT w.* FROM w ORDER BY place",
        f"WITH w AS ({scored}) SELECT 1 AS one, X.* FROM W AS x ORDER BY place",
        f"SELECT w.* FROM ({scored}) AS w ORDER BY w.place",
        "WITH v(g, place) AS (VALUES ('A', 4), ('B', 3)) SELECT v.* FROM v",
        # Under another name, of the second of two sets, and through a star of a star.
        f"WITH w AS (SELECT v.g, v.place AS nth {joined}) SELECT w.* FROM w ORDER BY nth",
        f"WITH w AS (SELECT grade, 1 FROM shop.reviews UNION ALL {scored}) SELECT w.* FROM w",
        f"WITH w AS ({scored}), x AS (SELECT * FROM w) SELECT x.* FROM x ORDER BY place",
        f"WITH w AS ({scored}), x AS (SELECT w.* FROM w) SELECT x.* FROM x ORDER BY place",
        f"WITH w AS ({scored}) {graded} UNION ALL SELECT w.* FROM w",
    ):
        assert len(sql_mappings(figure)) == 1, figure
    ordered = f"JOIN {listed} ON w.grade = v.g ORDER BY v.place"
    for ordering in (
        f"SELECT r.*, v.g {joined} ORDER BY v.place",
        f"WITH w AS ({graded}) SELECT w.* FROM w {ordered}",
        f"SELECT w.* FROM ({graded}) AS w {ordered}",
        f"WITH w AS ({scored}), x AS (SELECT w.grade FROM w ORDER BY w.place LIMIT 3) "
        "SELECT x.* FROM x",
        # The table a query is called by the name of, read in that query too.
        f"WITH w AS (SELECT * FROM w) SELECT w.* FROM w {ordered}",
        f"WITH reviews AS ({scored}) SELECT r.* FROM shop.reviews r "
        "JOIN reviews ON r.grade = reviews.grade ORDER BY reviews.place",
        f"SELECT * FROM shop.reviews r ORDER BY (SELECT v.place FROM {listed} WHERE v.g = r.grade)",
        # Nor what a query within it reads.
        f"SELECT * FROM shop.reviews r WHERE r.grade IN "
        f"(SELECT v.g FROM {listed} ORDER BY v.place LIMIT 1)",
    ):
        assert sql_mappings(ordering) == [], ordering


def test_a_percentage_says_its_hundredth_and_a_value_s_own_number_is_its_own():
    shares = Mapping("grade", "", (("A", 0.3), ("B", 0.125)), None)
    for given in ("A counts 30% and B 12.5%.", "A 30 %, B 12.5 %", "A 30\uff05、B 12.5\uff05"):
        assert unsourced([shares], [given]) == [], given
    thousands = Mapping("grade", "", (("A", 1200.0), ("B", 10500.5)), None)
    assert unsourced([thousands], ["A is 1,200 points, B 10,500.5"]) == []
    # The other way round is moved, and a number with no sign is itself alone.
    [moved] = unsourced([shares], ["A counts 12.5% and B 30%."])
    assert {v for v, _, _ in moved.moved} == {"A", "B"}
    assert unsourced([shares], ["A counts 30 and B 12.5."])[0].missing == (0.3, 0.125)
    whole = Mapping("grade", "", (("A", 30.0), ("B", 12.5)), None)
    assert unsourced([whole], ["A counts 30% and B 12.5%."]) == []
    # '125' read as 125 is what it writes; read as 8000, or every other row as a number, not.
    own = Mapping("rate_hz", "", (("125", 125.0), ("1000", 1000.0)), None)
    assert unsourced([own], [ASKED]) == []
    [other] = unsourced([Mapping("rate_hz", "", (("125", 125.0), ("1000", 8000.0)), None)], [])
    assert other.missing == (8000.0,)
    [rest] = unsourced([Mapping("rate_hz", "", (("125", 125.0),), 60.0)], [])
    assert rest.missing == (60.0,)
    # '0' read as 0, and every other row as nothing: neither is a number given to a value.
    zero = Mapping("code", "", (("0", 0.0), ("1", 5.0)), 0.0)
    assert unsourced([zero], ["Code 1 counts 5 points."]) == []


def test_a_number_written_with_a_minus_sign_is_the_negative_one():
    signed = Mapping("side", "", (("Buy", 1.0), ("Sell", -1.0), ("Hold", 0.0)), None)
    for given in (
        "1 if Buy, -1 if Sell, 0 if Hold",
        "-1 if Sell, 0 if Hold, 1 if Buy",
        "Buy = 1, Sell = \u22121, Hold = 0",
        "Buy (1), Sell (-1), Hold (0)",
    ):
        assert unsourced([signed], [given]) == [], given
    [moved] = unsourced([signed], ["Buy = -1, Sell = 1, Hold = 0"])
    assert {v for v, _, _ in moved.moved} == {"Buy", "Sell"}
    # A dash of a range, or one apart from the number, is no sign.
    of_range = Mapping("side", "", (("Buy", 5.0),), None)
    assert unsourced([of_range], ["Buy scores 1-5"]) == []
    assert unsourced([of_range], ["Buy - 5 points"]) == []


def test_a_spec_s_case_of_a_columns_values_is_a_mapping_as_its_mapped_values_are():
    def spec(case: dict, **of_expression) -> list[Mapping]:
        written = _mapped_spec(GRADED)
        written["measures"][1]["expression"] = {"case": case, **of_expression}
        return spec_mappings(QuerySpec.model_validate(written))

    def when(op, value, column="grade"):
        return {"table": "shop.reviews", "column": column, "op": op, "value": value}

    def branch(condition, number):
        return {"when": condition, "then": {"number": number}}

    first, others = branch(when("=", "A"), 4), branch(when("in", ["B", "C"]), 2)
    [m] = spec({"branches": [first, others], "otherwise": {"number": 1}})
    assert (m.table, m.column, m.otherwise) == ("shop.reviews", "grade", 1)
    assert dict(m.pairs) == {"A": 4, "B": 2, "C": 2}
    [named] = spec({"branches": [branch(when("=", "s1", "store_cd"), 2)], "otherwise": None})
    assert dict(named.pairs) == {"s1": 2}
    # Conditions on other columns, or by a range, choose a number by no column's values.
    store = branch(when("=", "s1", "store_cd"), 2)
    assert spec({"branches": [first, store], "otherwise": None}) == []
    assert spec({"branches": [branch(when("!=", "A"), 4)], "otherwise": None}) == []
    either = branch({"any_of": [when("=", "A"), when("=", "s1", "store_cd")]}, 4)
    assert spec({"branches": [either], "otherwise": None}) == []
    # Nor do the codes of a set, or none of them; and every other row as its own number is none.
    of_set = branch(when("in", []) | {"code_set": "top"}, 2)
    assert spec({"branches": [first, of_set], "otherwise": None}) == []
    assert spec({"branches": [branch(when("in", []), 2)], "otherwise": None}) == []
    paid = {"column": {"table": "shop.reviews", "column": "paid"}}
    assert spec({"branches": [first], "otherwise": paid}) == []
    # One within another's branch is read there.
    inner = {"case": {"branches": [first], "otherwise": None}}
    within = {"when": when("=", "s1", "store_cd"), "then": inner}
    assert len(spec({"branches": [within], "otherwise": None})) == 1
    # A definition held by its id computes with its own numbers.
    assert spec({"branches": [first, others], "otherwise": None}, held="doc:x@1") == []


def test_the_catalog_s_words_give_numbers_to_the_column_they_are_of_alone():
    """Two tables have a grade: a SQL's may be either's, one a spec names is its table's."""

    def of(name: str, of_type: str, role: str, **known):
        return column(name, of_type, role).model_copy(update=known)

    reviews = table(
        "shop.reviews",
        [
            of("review_id", "string", "identifier"),
            of("grade", "string", "code", label="review grade", description="A is 4, B is 3."),
            of("paid", "double", "measure", label="Amount", description="A is 9, B is 8."),
        ],
    )
    stores = table("shop.stores", [of("grade", "string", "code", label="tier")])
    known = snapshot([reviews, stores])

    def given(numbers: dict[str, float], *texts: str, table_: str = "shop.reviews") -> bool:
        return not unsourced([Mapping("grade", table_, tuple(numbers.items()))], texts, known)

    assert given({"A": 4, "B": 3}) and given({"A": 4, "B": 3}, table_="")
    assert not given({"A": 9, "B": 8}) and not given({"A": 4, "B": 3}, table_="shop.stores")
    by_name = {"X": 4, "Y": 3}
    assert given(by_name, "The Review Grade is 4 or 3.")
    assert not given(by_name, "The tier is 4 or 3.") and not given(by_name, "The amount: 4 or 3.")
    assert given(by_name, "The tier is 4 or 3.", table_="")
    # A table is named by its id, or by its database and its name.
    known.tables[0] = reviews.model_copy(update={"id": "lake.r1"})
    for named, held in (("lake.r1", True), ("shop.reviews", True), ("lake.reviews", False)):
        assert given({"A": 4, "B": 3}, table_=named) is held, named


def test_a_hundred_of_the_rows_kept_is_a_percentage_only_where_it_is_averaged():
    percent = "CASE grade WHEN 'A' THEN 100 ELSE 0 END"
    for share in (
        f"SELECT AVG({percent}) FROM t",
        "SELECT AVG(CASE grade WHEN 'A' THEN 1 ELSE 0 END) FROM t",
        f"SELECT ROUND(AVG(CAST({percent} AS DOUBLE)), 2) FROM t",
        f"SELECT SUM({percent}) / COUNT(*) FROM t",
        f"SELECT CAST(SUM({percent}) AS DOUBLE) / NULLIF(COUNT(*), 0) FROM t",
    ):
        [m] = sql_mappings(share)
        assert m.averaged and unsourced([m], [ASKED]) == [], share
    for points in (
        f"SELECT SUM({percent}) FROM t",
        f"SELECT SUM({percent}) AS points FROM t",
        "SELECT SUM(v.n) FROM t JOIN (VALUES ('A', 100), ('B', 0)) AS v(g, n) ON t.grade = v.g",
        f"SELECT COUNT(*) / SUM({percent}) FROM t",
        f"SELECT AVG({percent} * paid) FROM t",
        "SELECT AVG(CASE grade WHEN 'A' THEN 100 WHEN 'B' THEN 50 ELSE 0 END) FROM t",
        "SELECT AVG(CASE grade WHEN 'A' THEN 100 ELSE 1 END) FROM t",
        "SELECT AVG(CASE grade WHEN 'A' THEN 10 ELSE 0 END) FROM t",
    ):
        [found] = unsourced(sql_mappings(points), [ASKED])
        assert found.missing, points


def test_a_specs_average_of_a_hundred_of_the_rows_kept_is_a_percentage():
    a = {"table": "shop.reviews", "column": "grade", "op": "=", "value": "A"}
    percent = {
        "case": {
            "branches": [{"when": a, "then": {"number": 100}}],
            "otherwise": {"number": 0},
        }
    }

    def found(aggregation: str, expression: dict, **of_measure) -> list:
        written = _mapped_spec(GRADED)
        measure = written["measures"][1]
        measure |= {"aggregation": aggregation, "expression": expression, **of_measure}
        return unsourced(spec_mappings(QuerySpec.model_validate(written)), [ASKED])

    assert found("avg", percent) == []
    grade = {"table": "shop.reviews", "column": "grade"}
    mapped = grade | {"numbers": [{"value": "A", "number": 100}], "otherwise": 0}
    assert found("avg", {"mapped": mapped}) == [] != found("sum", {"mapped": mapped})
    assert found("sum", percent)[0].missing == (100.0,)
    paid = {"column": {"table": "shop.reviews", "column": "paid"}}
    assert found("avg", {"op": "*", "left": percent, "right": paid})[0].missing == (100.0,)
    # Of a definition held whole, or on some of its rows, every number is the document's.
    assert found("sum", percent, held="doc:x@1") == []
    assert found("sum", percent, narrowed={"tag": "doc:x@1"}) == []


def test_the_one_of_a_factor_leaves_a_figure_as_it_is_and_is_no_number_given():
    halved = "CASE grade WHEN 'A' THEN 0.5 ELSE 1 END"
    for factor in (
        f"SELECT SUM(paid * {halved}) FROM t",
        f"SELECT SUM(CAST({halved} AS DOUBLE) * (paid + tip)) FROM t",
        f"SELECT SUM(paid / {halved}) FROM t",
    ):
        [m] = sql_mappings(factor)
        assert m.factor and unsourced([m], [ASKED])[0].missing == (0.5,), factor
    for score in (
        f"SELECT AVG({halved}) FROM t",
        f"SELECT SUM({halved} * 1.0) FROM t",
        f"SELECT SUM(2 * {halved}) FROM t",
        "SELECT SUM(v.n) FROM t JOIN (VALUES ('A', 0.5), ('B', 1)) AS v(g, n) ON t.grade = v.g",
        f"SELECT SUM({halved} / paid) FROM t",
        f"SELECT SUM(paid + {halved}) FROM t",
    ):
        [m] = sql_mappings(score)
        assert not m.factor and unsourced([m], [ASKED])[0].missing == (0.5, 1), score

    def of(op: str, *sides: dict) -> Mapping:
        written = _mapped_spec(GRADED)
        left, right = sides
        written["measures"][1]["expression"] = {"op": op, "left": left, "right": right}
        [m] = spec_mappings(QuerySpec.model_validate(written))
        return m

    grade = {"table": "shop.reviews", "column": "grade"}
    mapped = {"mapped": grade | {"numbers": [{"value": "A", "number": 0.5}], "otherwise": 1}}
    column, number = {"column": grade | {"column": "paid"}}, {"number": 2}
    assert of("*", column, mapped).factor and of("*", mapped, column).factor
    assert of("/", column, mapped).factor and not of("/", mapped, column).factor
    assert not of("*", number, mapped).factor and not of("*", mapped, number).factor
    assert not of("+", column, mapped).factor


# What a text says in words, as a model reads it (given_numbers).

IN_WORDS = "A review graded A counts double, one graded B as it is, and C or D is not scored."
DOUBLED = {"A": 2, "B": 1}


def _ruled(*says: str):
    known = KNOWN.model_copy(deep=True)
    known._document_rules = [{"kind": "rule", "about": "Reviews", "says": s} for s in says]
    return known


def _says(*words: str, text: str = "T1", numbers=(2, 1)) -> list[dict]:
    return [
        {"id": f"N{i}", "text": text, "words": w, "numbers": [n]}
        for i, (w, n) in enumerate(zip(words, numbers, strict=False))
    ]


def _weighted(numbers: dict[str, float]) -> str:
    branches = " ".join(f"WHEN '{v}' THEN {n}" for v, n in numbers.items())
    return SCORED.replace(
        "WHEN 'A' THEN 4 WHEN 'B' THEN 3 WHEN 'C' THEN 2 WHEN 'D' THEN 1", branches
    )


def test_a_number_a_document_says_in_words_is_read_once_and_used_as_given():
    known = _ruled(IN_WORDS)
    given = _says("counts double", "one graded B as it is")
    spec, sql = _mapped_spec(DOUBLED), _sql(_weighted(DOUBLED))
    model = _writer(spec, given=given)
    found = answer(ASKED, known, client=model, model_id="m", run_sql=_run(), today=T)
    assert found.status == "answered" and len(model.calls) == len(model.readings) == 1
    assert not [c for c in _codes(found) if "mapping" in c]
    # Its tokens are the answer's.
    assert found.tokens["input"] == 510 and found.tokens["output"] == 12
    writer = _writer(sql, given=given)
    found = _directly(ASKED, writer, known=known)
    assert found.status == "answered" and len(writer.calls) == len(writer.readings) == 1
    assert not [c for c in _codes(found) if "mapping" in c]


def test_a_number_only_the_second_writing_reads_is_looked_for_in_the_texts_too():
    """Sent back for numbers no one gave, each writer writes the document's own."""
    known = _ruled(IN_WORDS)
    given = _says("counts double", "one graded B as it is")
    model = _writer(_mapped_spec(GRADED), _mapped_spec(DOUBLED), given=given)
    found = answer(ASKED, known, client=model, model_id="m", run_sql=_run(), today=T)
    assert found.status == "answered" and len(model.calls) == len(model.readings) == 2
    writer = _writer(_sql(SCORED), _sql(_weighted(DOUBLED)), given=given)
    found = _directly(ASKED, writer, known=known)
    assert found.status == "answered" and len(writer.calls) == len(writer.readings) == 2


def test_what_is_read_is_each_value_what_it_means_and_the_texts_the_question_was_given():
    known = _ruled(IN_WORDS)
    label = ValueLabel(display="Top", meaning="the best of a store")
    known.tables[0].columns[2] = (
        known.tables[0]
        .columns[2]
        .model_copy(update={"label": "review grade", "value_labels": {"A": label}})
    )
    spec = _mapped_spec(DOUBLED)
    spec["measures"][1]["expression"]["mapped"]["otherwise"] = 1
    model = _writer(spec)
    answer(ASKED, known, client=model, model_id="m", run_sql=_run(), today=T)
    [reading, again] = model.readings
    # Read once more, the very same, before the writing that reads it so again is refused.
    assert again == reading
    body = json.loads(reading["messages"][0]["content"][0]["text"])
    column = "grade, review grade"
    assert body["readings"] == [
        {
            "id": "N0", "column": column, "value": "A", "means": "Top. the best of a store",
            "as": 2.0,
        },
        {"id": "N1", "column": column, "value": "B", "as": 1.0},
        {
            "id": "N2", "column": column, "value": None, "listed": {"A": 2.0, "B": 1.0},
            "as": 1.0,
        },
    ]  # fmt: skip
    texts = [words for _, words in body["texts"]]
    assert texts[:2] == [ASKED, IN_WORDS] and "A: Top. the best of a store" in texts


def test_a_number_read_in_words_is_given_only_where_it_is_read_of_each_value_it_is_of():
    a, b = ("grade", "A", 2.0), ("grade", "B", 2.0)
    both = Mapping("grade", "", (("A", 2.0), ("B", 2.0)))
    assert unsourced([both], [], read={a, b}) == []
    assert [u.missing for u in unsourced([both], [], read={a})] == [(2.0,)]
    # The value writing that number itself has no need of it.
    assert unsourced([Mapping("grade", "", (("2", 2.0), ("B", 2.0)))], [], read={b}) == []


def test_words_a_text_does_not_hold_or_no_words_give_nothing():
    texts = [ASKED, IN_WORDS]

    def read(*given: dict, name: str = TOOL):
        use = {"toolUse": {"name": name, "input": {"given": list(given)}}}
        return given_in({"output": {"message": {"content": [use]}}}, [2.0, 1.0], texts)

    held = _says("Counts  DOUBLE,", "as it is")
    assert read(*held) == {0, 1}
    # The number read out of the words is the query's, or gives it nothing.
    assert read(*_says("counts double", "as it is", numbers=(2.01, 1.5))) == {0}
    assert read(*_says("counts double", numbers=(None,))) == set()
    assert read(*_says("counts double", numbers=(True,))) == set()
    assert read(*_says("counts twice")) == read(*_says("")) == set()  # none of its words
    assert read(*_says("counts double", text="T0")) == set()  # another text's
    none_asked = {"id": "N9", "text": "T1", "words": "double", "numbers": [2]}
    assert read(none_asked, "x") == set()
    assert read(*held, name="record_query") == set()
    assert given_in({}, [2.0, 1.0], texts) == set()


def test_a_reading_that_gives_nothing_or_fails_leaves_the_number_no_one_s():
    for model in (_writer(_mapped_spec(GRADED)), _writer(_mapped_spec(GRADED), fails=True)):
        executed: list[str] = []
        found = answer(
            ASKED, _ruled(IN_WORDS), client=model, model_id="m", run_sql=_run(executed), today=T
        )
        assert len(model.calls) == len(model.readings) == 2 and executed == []
        assert found.status == "not_answerable"
        assert found.fallthrough[0].kind == "told.mapping_unsourced"


def test_a_number_a_text_pairs_the_value_with_otherwise_is_not_read():
    model = _writer(_mapped_spec(GRADED), given=_says("A as 1", numbers=(4,)))
    answer(
        f"{ASKED}, counting A as 1, B as 2, C as 3 and D as 4", KNOWN, client=model,
        model_id="m", run_sql=_run(), today=T,
    )  # fmt: skip
    assert len(model.calls) == 2 and model.readings == []


class Missing:
    """The reading of numbers said in words, which finds them given from its `found`th on."""

    def __init__(self, writer, found: int) -> None:
        self.writer, self.found = writer, found

    def converse(self, **request):
        said = self.writer.converse(**request)
        for block in said["output"]["message"]["content"]:
            if block["toolUse"].get("name") == TOOL and len(self.writer.readings) < self.found:
                block["toolUse"]["input"] = {"given": []}
        return said


@pytest.mark.parametrize("found", [2, 3])
def test_a_number_missed_once_is_looked_for_again_before_its_query_is_refused(found):
    """A writer told that no one gives a number writes it again, as a document does say it: the
    texts are read a second time, and only then is the person asked for it."""
    known, given = _ruled(IN_WORDS), _says("counts double", "one graded B as it is")
    model = _writer(_mapped_spec(DOUBLED), given=given)
    got = answer(ASKED, known, client=Missing(model, found), model_id="m", run_sql=_run(), today=T)
    writer = _writer(_sql(_weighted(DOUBLED)), given=given)
    direct = _directly(ASKED, Missing(writer, found), known=known)
    for made, asked in ((got, model), (direct, writer)):
        assert len(asked.calls) == len(asked.readings) == 2
        assert (made.status == "answered") == (found == 2)


def test_a_number_missed_twice_is_not_looked_for_by_the_path_after():
    """Two readings of the texts are all one question gives a number, on whichever path."""
    known = _ruled(IN_WORDS)
    model, writer = _writer(_mapped_spec(DOUBLED)), _writer(_sql(_weighted(DOUBLED)))
    run = _run()
    found = answer(
        ASKED, known, client=model, model_id="m", run_sql=run, today=T,
        later=[
            Path(
                engine="direct",
                run=lambda q, s, p: answer_directly(
                    q, s, client=writer, model_id="m", run_sql=run, today=T
                ),
            )
        ],
    )  # fmt: skip
    assert len(model.readings) == 2 and writer.readings == []
    assert len(writer.calls) == 2 and found.status == "needs_clarification"


def test_the_texts_are_read_twice_for_a_number_at_most_and_what_one_reading_finds_stays_found():
    """Once as a query is first written with it, and once more as it is written again by a
    writer told that no one gives it: each value of a number may be found by either."""
    a, b = ("grade", "A", 2.0), ("grade", "B", 2.0)
    finds = [{a: True, b: False}, {a: False, b: True}]
    asked: list[list[str]] = []

    def reader(unsourced_, given):
        asked.append(given)
        return finds[len(asked) - 1]

    sql = _weighted({"A": 2, "B": 2})
    with told_with([], [ASKED]):

        def no_ones(again: bool) -> list:
            return told_unsourced([], sql, KNOWN, reader, again)

        assert [len(no_ones(False)), len(asked)] == [1, 1]
        assert [len(no_ones(False)), len(asked)] == [1, 1]  # as another path's first writing
        assert [len(no_ones(True)), len(asked)] == [0, 2]
        assert [len(no_ones(True)), len(asked)] == [0, 2]
    finds[1], asked[:] = {a: False, b: False}, []
    with told_with([], [ASKED]):
        assert [len(no_ones(again)) for again in (False, True, True)] == [1, 1, 1]
        assert len(asked) == 2
