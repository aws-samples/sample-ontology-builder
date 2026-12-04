"""A refusal ends the cascade only when no later path could do better (BIRD-Interact s2b,
2026-12-04: 15 of 16 refusals came from the QuerySpec and none fell through).

- The QuerySpec's own refusal for want of something, over a catalog narrower than a later
  path reads (a JSON text column, a cut or linked catalog), goes on, coded
  spec.narrow_view; over the whole catalog it stays final.
- The QuerySpec's refusal whose writer says the data holds every input and no field says
  the calculation (refused_for shape) goes on over the whole catalog too.
- A later path missing a value the data could give in ways the person picks asks for that
  piece, the ways it named as the options, each kept only as it reads the catalog's
  columns; a word's meaning (a formula) is asked with no options.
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
from core.knowledge.model import TermRef
from core.query.answer import SPEC_NARROW, SPEC_UNVERIFIED, answer
from core.query.asked_words import READER
from core.query.catalog_lacks import held, lacks_all
from core.query.path import DerivedWay, Path, PathAnswer, Undefined
from core.query.plan_only import plan_only
from core.query.review import review
from core.query.spec import Dimension, QuerySpec

QUESTION = "How many members hold the top tier?"
# Refused for want of a column it names, which the catalog lacks: final (catalog_lacks).
REFUSED = {
    "answerable": False,
    "reason": "No column holds a member's tier.",
    "refused_for": "data",
    "lacks": ["dw.members.tier"],
}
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


def _through(shot, *later: Later, refused=REFUSED):
    paths = [Path(e, p) for e, p in zip(("ontop", "direct"), later, strict=False)]
    return answer(
        QUESTION, shot, client=FakeModel(refused), model_id="m",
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


LATER = "The level four rows later in time order, per member"
FIRST_AFTER = "The level at the first snapshot four hours or more later"
PROFILE = TermRef(table="dw.members", column="profile")
MEMBER = TermRef(table="dw.members", column="member_id")


def _asked_for(gap: Undefined):
    return _through(
        _members(json_profile=True),
        Later(PathAnswer(status="not_answerable", message="no ahead level", undefined=[gap])),
        Later(PathAnswer(status="not_answerable", message="no ahead level")),
    )


def test_a_missing_value_the_data_could_give_is_asked_with_its_ways():
    ahead = Undefined(
        term="level four hours ahead",
        kind="derivable",
        question="How should the level four hours ahead be read?",
        options=[
            DerivedWay(way=LATER, refers=[PROFILE, MEMBER]),
            DerivedWay(way=FIRST_AFTER, refers=[PROFILE]),
            DerivedWay(way=" ", refers=[PROFILE]),
        ],
    )
    found = _asked_for(ahead)
    assert found.status == "needs_clarification", found.message
    asked = found.clarification
    assert asked is not None and asked.term == "level four hours ahead"
    assert found.message == ahead.question
    assert [o.label for o in asked.options] == [LATER, FIRST_AFTER]
    assert [o.meaning for o in asked.options] == [LATER, FIRST_AFTER]
    # Each said with the catalog's columns it reads, and pointing at them.
    assert asked.options[0].description == "dw.members.profile, dw.members.member_id"
    assert asked.options[1].refers == [PROFILE]


def test_a_word_s_meaning_is_asked_with_no_options_whatever_the_writer_offered():
    # A formula the writer made up over real columns is no option for the person to pick:
    # they tell the word's meaning (2026-12-04: "Data Size / Duration" offered and picked).
    rate = Undefined(
        term="profile rate",
        kind="meaning",
        question="How is the profile rate calculated?",
        options=[
            DerivedWay(way="profile / member_id", refers=[PROFILE, MEMBER]),
            DerivedWay(way="profile per member", refers=[PROFILE]),
        ],
    )
    found = _asked_for(rate)
    assert found.status == "needs_clarification", found.message
    assert found.clarification is not None and found.clarification.options == []
    assert found.message == rate.question
    # Said without a kind, a gap is a meaning.
    assert Undefined(term="x", question="What is x?").kind == "meaning"


def test_a_way_reading_a_column_the_catalog_lacks_is_dropped_and_one_way_is_no_choice():
    gone = TermRef(table="dw.members", column="level_ahead")
    elsewhere = TermRef(table="dw.gone", column="profile")
    for ways in (
        [DerivedWay(way=LATER, refers=[PROFILE]), DerivedWay(way=FIRST_AFTER, refers=[gone])],
        [DerivedWay(way=LATER, refers=[PROFILE]), DerivedWay(way=FIRST_AFTER, refers=[elsewhere])],
        [DerivedWay(way=LATER, refers=[PROFILE]), DerivedWay(way=FIRST_AFTER)],
        [DerivedWay(way=LATER, refers=[PROFILE]), DerivedWay(way=LATER, refers=[MEMBER])],
    ):
        gap = Undefined(term="level ahead", kind="derivable", question="Which?", options=ways)
        found = _asked_for(gap)
        assert found.status == "needs_clarification", found.message
        assert found.clarification is not None and found.clarification.options == [], ways


def test_both_writers_say_each_gap_s_kind_and_ways_with_their_columns():
    from core.query.direct import WrittenSql
    from core.query.sparql import SparqlAnswer

    for model in (WrittenSql, SparqlAnswer):
        gap = model.model_json_schema()["$defs"]["Undefined"]["properties"]
        assert gap["kind"]["enum"] == ["meaning", "derivable"]
        assert gap["options"]["items"]["$ref"].endswith("/DerivedWay")


def test_a_spec_refused_for_a_shape_over_the_whole_catalog_goes_on():
    # Its writer says the data holds every input and no field says the calculation: a
    # later path, writing its own query, tries, though nothing of the catalog was cut.
    refused = {**REFUSED, "refused_for": "shape"}
    later = Later(ANSWERED)
    found = answer(
        QUESTION, _members(json_profile=False), client=FakeModel(refused), model_id="m",
        run_sql=lambda *a: QueryResult(["n"], [["1"]], 0), today=date(2026, 12, 4),
        later=[Path("direct", later)],
    )  # fmt: skip
    assert later.asked == 1
    assert found.status == "answered", found.message
    assert found.fallthrough[0].kind == "shape"


def test_a_spec_refused_for_missing_data_over_the_whole_catalog_stays_final():
    for said in ("data", ""):
        later = Later(ANSWERED)
        found = answer(
            QUESTION, _members(json_profile=False),
            client=FakeModel({**REFUSED, "refused_for": said}), model_id="m",
            run_sql=lambda *a: QueryResult(["n"], [["1"]], 0), today=date(2026, 12, 4),
            later=[Path("direct", later)],
        )  # fmt: skip
        assert later.asked == 0, said
        assert found.status == "not_answerable"
        assert found.message.strip()


def test_a_spec_refusal_the_code_does_not_find_absent_goes_on():
    # Of no kind and naming nothing, or naming what the catalog holds (a column, a path
    # into one, a name in another case): a claim the code does not verify, so a later
    # path tries (BIRD-Interact s2d: a bare refusal, fields a JSON column held).
    bare = {"answerable": False, "reason": "This cannot be answered."}
    for refused in (
        bare,
        {**bare, "refused_for": "data"},
        {**REFUSED, "lacks": ["dw.members.profile"]},
        {**REFUSED, "lacks": ["dw.members.profile.level.top"]},
        {**REFUSED, "lacks": ["MEMBERS.Member_ID"]},
        {**REFUSED, "lacks": ["dw.members.tier", "profile"]},
    ):
        later = Later(ANSWERED)
        found = _through(_members(json_profile=False), later, refused=refused)
        assert later.asked == 1, refused
        assert found.status == "answered", found.message
        assert found.fallthrough[0].code == SPEC_UNVERIFIED


def test_what_a_refusal_names_is_looked_up_in_the_catalog():
    shot = _members(json_profile=True)
    assert lacks_all(shot, ["dw.members.tier"])
    assert lacks_all(shot, ["tier", "dw.orders.amount"])
    assert not lacks_all(shot, [])
    assert not lacks_all(shot, [" "])
    # A JSON column's field, by its path or its last key, or any path into the column.
    assert not lacks_all(shot, ["level"])
    assert not lacks_all(shot, ["dw.members.profile.level"])
    assert not lacks_all(shot, ["members.profile.anything.below"])
    assert held(shot, "member_id") and not held(shot, "members")


def test_why_a_spec_refused_is_no_field_a_spec_dumps_unsaid():
    # Stored specs, and any digest of one, are as they were when it is not said.
    assert "refused_for" not in QuerySpec(answerable=False).model_dump()
    assert QuerySpec(answerable=False, refused_for="shape").model_dump()["refused_for"] == "shape"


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
