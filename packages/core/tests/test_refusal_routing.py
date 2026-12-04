"""A refusal ends the cascade only when no later path could do better (BIRD-Interact s2b,
2026-12-04: 15 of 16 refusals came from the QuerySpec and none fell through).

- The QuerySpec's own refusal for want of something, over a catalog narrower than a later
  path reads (a JSON text column, a cut or linked catalog), goes on, coded
  spec.narrow_view; over the whole catalog it stays final.
- A later path missing a value the data could give in ways the person picks asks for that
  piece, the ways it named as the options.
- A selected relationship that is the one shortest join between its tables holds the
  question from no later path; one of several does.
- The review reads the question as the dialogue settled it (the person's told answers) and
  writes its doubt in the reader's language.

Synthetic tables only."""

import json
from datetime import date

from test_query import FakeModel
from test_query_semantics import column, join, snapshot, table

from core.analysis.athena import QueryResult
from core.analysis.json_text import JsonField
from core.query.answer import SPEC_NARROW, answer
from core.query.asked_words import READER
from core.query.path import Path, PathAnswer, Undefined
from core.query.plan_only import plan_only
from core.query.review import review
from core.query.spec import Dimension, QuerySpec

QUESTION = "How many members hold the top tier?"
REFUSED = {"answerable": False, "reason": "No column holds a member's tier."}
ANSWERED = PathAnswer(status="answered", sql="SELECT 1 AS n", columns=["n"], rows=[["1"]])


def _members(*, json_profile: bool):
    profile = column(
        "profile",
        "string",
        "dimension",
        **(
            {"json_fields": [JsonField(path=["level"], kind="text", seen=5, values=["a"])]}
            if json_profile
            else {}
        ),
    )
    return snapshot(
        [table("dw.members", [column("member_id", "string", "identifier"), profile], "dimension")]
    )


class Later:
    def __init__(self, given: PathAnswer):
        self.given, self.asked = given, 0

    def __call__(self, question, seen, periods):
        self.asked += 1
        return self.given


def _through(shot, *later: Later):
    paths = [Path(e, p) for e, p in zip(("ontop", "direct"), later, strict=False)]
    return answer(
        QUESTION, shot, client=FakeModel(REFUSED), model_id="m",
        run_sql=lambda *a: QueryResult(["n"], [["1"]], 0), today=date(2026, 12, 4),
        later=paths,
    )  # fmt: skip


def test_a_spec_refusal_over_a_json_column_goes_on_to_a_later_path():
    later = Later(ANSWERED)
    found = _through(_members(json_profile=True), later)
    assert later.asked == 1
    assert found.status == "answered", found.message
    assert found.engine == "ontop"
    spec_fell = found.fallthrough[0]
    assert (spec_fell.engine, spec_fell.kind, spec_fell.code) == (
        "queryspec",
        "not_answerable",
        SPEC_NARROW,
    )


def test_a_spec_refusal_over_the_whole_catalog_stays_final():
    later = Later(ANSWERED)
    found = _through(_members(json_profile=False), later)
    assert later.asked == 0
    assert found.status == "not_answerable"
    assert [f.code for f in found.fallthrough] == [""]


def test_a_missing_value_the_data_could_give_is_asked_with_its_ways():
    ahead = Undefined(
        term="price four hours ahead",
        question="How should the price four hours ahead be read?",
        options=[
            "The mid price four rows later in time order, per market pair",
            "The mid price at the first snapshot four hours or more later",
            " ",
        ],
    )
    found = _through(
        _members(json_profile=True),
        Later(PathAnswer(status="not_answerable", message="no ahead price", undefined=[ahead])),
        Later(PathAnswer(status="not_answerable", message="no ahead price")),
    )
    assert found.status == "needs_clarification", found.message
    asked = found.clarification
    assert asked is not None and asked.term == "price four hours ahead"
    assert found.message == ahead.question
    assert [o.label for o in asked.options] == ahead.options[:2]
    assert [o.meaning for o in asked.options] == ahead.options[:2]


ORDERS = table("dw.orders", [column("member_id", "string", "identifier")])
MEMBERS = table("dw.members", [column("member_id", "string", "identifier")], "dimension")
ONE = join("dw.orders", "dw.members", ("member_id", "member_id"))
OTHER = join("dw.orders", "dw.members", ("referrer_id", "member_id")).model_copy(
    update={"id": "dw.orders->dw.members#referrer"}
)


def _by_member(via: list[str]) -> QuerySpec:
    dimension = Dimension(table="dw.members", column="member_id", via=via, label="Member")
    return QuerySpec(answerable=True, dimensions=[dimension])


def test_a_relationship_that_is_the_only_join_is_no_plan_only_choice():
    only = snapshot([ORDERS, MEMBERS], [ONE])
    spec = _by_member([ONE.id])
    assert plan_only(spec) == "join.via"  # found, as before
    assert plan_only(spec, only) is None  # but no later path reads it otherwise


def test_a_relationship_among_several_or_unknown_is_held():
    both = snapshot([ORDERS, MEMBERS], [ONE, OTHER])
    assert plan_only(_by_member([ONE.id]), both) == "join.via"
    assert plan_only(_by_member(["dw.gone"]), snapshot([ORDERS, MEMBERS], [ONE])) == "join.via"


def _shape_refused(joins):
    """A spec naming a relationship, refused for a shape no spec says: the plan never read
    it. The later path, and the answer."""
    refused = {
        "answerable": False,
        "unsupported": "row-level arithmetic",
        "reason": "The formula is per row.",
        "dimensions": [
            {"table": "dw.members", "column": "member_id", "via": [ONE.id], "label": "Member"}
        ],
    }
    later = Later(ANSWERED)
    found = answer(
        "Orders per member, by the score formula", snapshot([ORDERS, MEMBERS], joins),
        client=FakeModel(refused), model_id="m",
        run_sql=lambda *a: QueryResult(["n"], [["1"]], 0), today=date(2026, 12, 4),
        later=[Path("direct", later)],
    )  # fmt: skip
    return later, found


def test_a_shape_refused_over_the_only_join_goes_on():
    later, found = _shape_refused([ONE])
    assert later.asked == 1
    assert found.status == "answered", found.message
    assert found.fallthrough[0].kind == "shape"


def test_a_shape_refused_over_a_chosen_relationship_is_held():
    later, found = _shape_refused([ONE, OTHER])
    assert later.asked == 0
    assert found.status == "not_answerable"
    assert found.fallthrough[0].kind == "plan_refused"


def test_the_review_reads_the_told_answers_in_the_reader_s_language():
    model = FakeModel({"answers": True})
    told = [{"term": "equity value", "meaning": "the staffing ratio of red operations"}]
    reading = READER.set("en")
    try:
        verdict, _ = review(
            "List each beneficiary's equity value.", {}, "SELECT 1", [], ["n"], [["1"]],
            client=model, model_id="m", told=told,
        )  # fmt: skip
    finally:
        READER.reset(reading)
    assert verdict.answers
    sent = json.loads(model.calls[0]["messages"][0]["content"][0]["text"])
    assert sent["told"] == told
    assert sent["reader_language"]["language"]
    # Nothing told, nothing said of it; a Korean reader is told no language.
    review("q", {}, "SELECT 1", [], [], [], client=model, model_id="m")
    assert {"told", "reader_language"}.isdisjoint(
        json.loads(model.calls[1]["messages"][0]["content"][0]["text"])
    )
