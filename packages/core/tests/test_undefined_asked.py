"""A word no path could answer for want of its meaning is asked back, not refused
(answer._asked_undefined): when the QuerySpec leaves a question to the later paths (a
document formula, a shape it cannot say) and each later path says it is not answerable
because a word of the question (a threshold, a formula) is defined nowhere it read, the
person is asked what the word means, as the QuerySpec path asks an unknown word
(2026-12-03, BIRD-Interact: 13 turns refused a word the person would have defined).
Synthetic tables only."""

from datetime import date

from test_document_formulas import CCS, SNQI, _asked
from test_query import FakeModel

from core.analysis.athena import QueryResult
from core.knowledge.model import TermKnowledge
from core.query import direct, intent
from core.query.answer import answer
from core.query.direct import WrittenSql
from core.query.path import UNDEFINED_FIELD, Path, PathAnswer, Undefined
from core.query.sparql import SparqlAnswer

GOOD = Undefined(term="good conditions", question="What counts as good conditions?")
QUESTION = "Which signals have good conditions by CCS?"
REFUSED = {"answerable": False, "reason": "A spec aggregates one column."}


class Later:
    def __init__(self, given: PathAnswer):
        self.given, self.asked = given, 0

    def __call__(self, question, seen, periods):
        self.asked += 1
        return self.given


def _through(*later: PathAnswer, shot=None):
    paths = [
        Path(engine, Later(given))
        for engine, given in zip(("ontop", "direct"), later, strict=False)
    ]
    return answer(
        QUESTION, shot if shot is not None else _asked(CCS, SNQI),
        client=FakeModel(REFUSED), model_id="m",
        run_sql=lambda *a: QueryResult(["m0"], [["1"]], 0), today=date(2026, 12, 3),
        later=paths,
    )  # fmt: skip


def test_a_word_no_later_path_could_read_is_asked_back():
    found = _through(
        PathAnswer(status="not_answerable", message="no rule", undefined=[GOOD]),
        PathAnswer(status="not_answerable", message="no threshold"),
    )
    assert found.status == "needs_clarification", found.message
    assert found.clarification is not None
    assert found.clarification.kind == "term"
    assert found.clarification.term == "good conditions"
    assert found.clarification.options == []
    assert found.message == GOOD.question
    assert found.refusal is None
    # Why each path did not answer is kept.
    assert [f.engine for f in found.fallthrough] == ["queryspec", "ontop", "direct"]


def test_refused_for_another_reason_it_is_still_refused():
    found = _through(
        PathAnswer(status="not_answerable", message="no column"),
        PathAnswer(status="not_answerable", message="no join"),
    )
    assert found.status == "not_answerable"
    assert found.clarification is None


def test_a_later_answer_wins_over_a_word_another_could_not_read():
    found = _through(
        PathAnswer(status="not_answerable", undefined=[GOOD]),
        PathAnswer(status="answered", sql="SELECT 1 AS n", columns=["n"], rows=[["1"]]),
    )
    assert found.status == "answered"
    assert found.engine == "direct"


def test_a_word_this_conversation_was_taught_is_not_asked_again():
    shot = _asked(CCS, SNQI)
    taught = TermKnowledge(
        term="Good Conditions",
        meaning="AOI above 0.8",
        source="conversation:c1",
        added_by="u",
        added_at="2026-12-03T00:00:00Z",
    )
    shot = shot.model_copy(update={"terms": [*shot.terms, taught]})
    shot._document_definitions = _asked(CCS, SNQI)._document_definitions
    found = _through(
        PathAnswer(status="not_answerable", undefined=[GOOD]),
        PathAnswer(status="not_answerable"),
        shot=shot,
    )
    assert found.status == "not_answerable"


def test_an_empty_word_or_question_is_not_asked():
    for said in (Undefined(term=" ", question="What?"), Undefined(term="x", question="")):
        found = _through(
            PathAnswer(status="not_answerable", undefined=[said]),
            PathAnswer(status="not_answerable"),
        )
        assert found.status == "not_answerable"


def test_both_writers_can_say_the_words_they_lack_and_default_to_none():
    for model in (WrittenSql, SparqlAnswer):
        assert "undefined" in model.model_json_schema()["properties"]
        assert model(answerable=False).undefined == []
    # Nothing said, nothing kept on the path's answer.
    assert "undefined" not in PathAnswer(status="not_answerable").model_dump()


def test_refused_after_a_shape_it_says_why_the_last_path_that_read_the_data_refused():
    found = _through(
        PathAnswer(status="failed", message="Ontop 502: mapping preparation was not confirmed"),
        PathAnswer(status="not_answerable", message="The plants table holds no installation date."),
    )
    assert found.status == "not_answerable"
    assert found.message == "The plants table holds no installation date."


def test_a_refusal_the_product_coded_is_never_said_in_place_of_the_writers_words():
    # Ontop proving the graph empty (paths._proved_empty) is the path's own mechanics: the
    # reader is told the SQL writer's reason, or the spec's own, never "[ontop.proved_empty]".
    proved = PathAnswer(
        status="not_answerable",
        message="[ontop.proved_empty] Ontop이 매핑만으로 빈 결과를 증명했습니다",
        failure_code="ontop.proved_empty",
    )
    reason = "The plants table holds no installation date."
    said = PathAnswer(status="not_answerable", message=reason)
    assert _through(said, proved).message == reason
    alone = _through(proved, PathAnswer(status="failed", message="Model SQL failed"))
    assert "ontop.proved_empty" not in alone.message


# A ranked subset asked with no size ("show the top signals", no n): the writer neither
# picks a number nor shows every row; it says the size is undefined and the person is
# asked how many, with no options (BIRD-Interact full1: 21 turns given every row, none
# asked). A size the conversation gave is the LIMIT, and every row asked is no ask.
HOW_MANY = Undefined(term="the top signals", question="How many of the top signals?")


def test_a_ranked_subset_asked_with_no_size_is_asked_how_many():
    found = _through(
        PathAnswer(status="not_answerable", undefined=[HOW_MANY]),
        PathAnswer(status="not_answerable", undefined=[HOW_MANY]),
    )
    assert found.status == "needs_clarification", found.message
    assert found.clarification is not None
    assert found.clarification.term == "the top signals"
    assert found.clarification.options == []
    assert found.message == HOW_MANY.question


def test_a_size_this_conversation_gave_is_not_asked_again():
    shot = _asked(CCS, SNQI)
    told = TermKnowledge(
        term="the top signals",
        meaning="10",
        source="conversation:c1",
        added_by="u",
        added_at="2026-12-05T00:00:00Z",
    )
    shot = shot.model_copy(update={"terms": [*shot.terms, told]})
    shot._document_definitions = _asked(CCS, SNQI)._document_definitions
    found = _through(
        PathAnswer(status="not_answerable", undefined=[HOW_MANY]),
        PathAnswer(status="not_answerable"),
        shot=shot,
    )
    assert found.status != "needs_clarification"


def test_the_writers_are_told_an_unsized_selection_is_asked_its_size():
    rule = " ".join(direct.system().split())
    assert "A ranked subset (the first or last rows by an order) asked with no size" in rule
    assert "A size given earlier is the LIMIT" in rule
    assert "every row ranked or sorted, has no LIMIT and asks nothing" in rule
    assert "explicitly asks for that selection" not in rule
    assert "The first or last of an order asked with no n" in " ".join(intent.system().split())
    # The field each SQL writer fills names the size as a piece it asks, never one it picks.
    assert "크기 없이 물은 상위·하위 선택의 행 수" in UNDEFINED_FIELD
    for model in (WrittenSql, SparqlAnswer):
        field = model.model_json_schema()["properties"]["undefined"]["description"]
        assert "크기 없이 물은 상위·하위 선택의 행 수" in field
