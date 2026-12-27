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
from core.query.answer import SPEC_ASIDE, SPEC_NARROW, SPEC_UNVERIFIED, answer, refused_by_doubt
from core.query.asked_words import READER, asked
from core.query.catalog_lacks import held, lacks_all
from core.query.engines import ReplayEngine
from core.query.path import DerivedWay, Fallthrough, Path, PathAnswer, Undefined
from core.query.plan_only import plan_only
from core.query.review import review
from core.query.sparql import REPAIR_FAILED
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


def _data_lacks(direct: PathAnswer, gap: Undefined, refused=REFUSED):
    return _through(
        _members(json_profile=True),
        Later(PathAnswer(status="not_answerable", message="undefined", undefined=[gap])),
        Later(direct),
        refused=refused,
    )


def test_what_two_paths_found_the_data_lacks_is_said_instead_of_asking_a_word_s_meaning():
    # A margin where no cost is kept: a formula told for it would read what is not there.
    margin = Undefined(term="margin", question="How is the margin calculated?")
    no_cost = PathAnswer(
        status="not_answerable",
        message="No table holds a cost.",
        refused_for="data",
        lacks=["what a member costs"],
    )
    found = _data_lacks(no_cost, margin)
    assert (found.status, found.clarification) == ("not_answerable", None)
    assert found.message == REFUSED["reason"]
    assert [f.engine for f in found.fallthrough] == ["queryspec", "ontop", "direct"]
    # Said by one of them alone, or of nothing it names, the word is asked.
    for direct in (
        no_cost.model_copy(update={"refused_for": "shape"}),
        no_cost.model_copy(update={"lacks": []}),
    ):
        assert _data_lacks(direct, margin).status == "needs_clarification"
    for less in ({"refused_for": "shape"}, {"lacks": []}):
        assert _data_lacks(no_cost, margin, REFUSED | less).status == "needs_clarification"


def test_a_word_whose_own_definition_is_what_they_lack_is_asked():
    top = Undefined(term="Top tier", question="What is the top tier?")
    for lacks in (["the definition of top tier"], ["tier"], ["a cost", "TOP TIER"]):
        direct = PathAnswer(status="not_answerable", refused_for="data", lacks=lacks)
        assert _data_lacks(direct, top).status == "needs_clarification", lacks
    # The spec's own word for what is missing says it as well.
    named = REFUSED | {"lacks": ["dw.members.tier", "top tier rule"]}
    direct = PathAnswer(status="not_answerable", refused_for="data", lacks=["a cost"])
    assert _data_lacks(direct, top, named).status == "needs_clarification"
    assert _data_lacks(direct, top).status == "not_answerable"


def test_ways_to_pick_from_and_numbers_only_the_person_has_are_asked_all_the_same():
    direct = PathAnswer(status="not_answerable", refused_for="data", lacks=["a cost"])
    ways = [DerivedWay(way=LATER, refers=[PROFILE]), DerivedWay(way=FIRST_AFTER, refers=[MEMBER])]
    for kind, options in (("derivable", ways), ("mapping", [])):
        gap = Undefined(term="ahead", kind=kind, question="Which?", options=options)
        found = _data_lacks(direct, gap)
        assert found.status == "needs_clarification", (kind, found.message)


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
        assert gap["kind"]["enum"] == ["meaning", "derivable", "mapping"]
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
    flat = _members(json_profile=False)
    # A table.column of a table holding no column a field could hide in, and no such
    # column: proven absent, by the table's id or its name.
    assert lacks_all(flat, ["dw.members.tier"])
    assert lacks_all(flat, ["members.tier", "MEMBERS.Rank"])
    assert not lacks_all(flat, [])
    assert not lacks_all(flat, [" "])
    # A bare phrase names nothing the code can look up; a table it does not hold, or one
    # name of several unproven, proves nothing either.
    assert not lacks_all(flat, ["tier"])
    assert not lacks_all(flat, ["POA irradiance"])
    assert not lacks_all(flat, ["dw.orders.amount"])
    assert not lacks_all(flat, ["dw.members.tier", "tier"])
    shot = _members(json_profile=True)
    # A table with a JSON column may hold it as a field its profile never listed.
    assert not lacks_all(shot, ["dw.members.tier"])
    # A JSON column's field, by its path or its last key, or any path into the column.
    assert not lacks_all(shot, ["level"])
    assert not lacks_all(shot, ["dw.members.profile.level"])
    assert not lacks_all(shot, ["members.profile.anything.below"])
    assert held(shot, "member_id") and not held(shot, "members")


def test_a_table_with_a_nested_column_proves_no_column_of_it_absent():
    for kind in ("array<double>", "map<varchar,double>", "row(a double)", "json"):
        shot = snapshot(
            [
                table(
                    "dw.panels",
                    [
                        column("panel_id", "string", "identifier"),
                        column("readings", kind, "dimension"),
                    ],
                    "dimension",
                )
            ]
        )
        assert not lacks_all(shot, ["dw.panels.poa_irradiance"]), kind
    flat = snapshot([table("dw.panels", [column("panel_id", "string", "identifier")])])
    assert lacks_all(flat, ["dw.panels.poa_irradiance"])


def test_a_refusal_naming_a_phrase_or_a_table_holding_json_goes_on():
    # BIRD-Interact s2g: "no column holds POA irradiance", a value the fourth element of a
    # JSON array held, stayed final on a name the code never looked up.
    for profiled, lacks in ((False, "POA irradiance"), (True, "dw.members.tier")):
        later = Later(ANSWERED)
        found = _through(
            _members(json_profile=profiled), later, refused={**REFUSED, "lacks": [lacks]}
        )
        assert later.asked == 1, lacks
        assert found.status == "answered"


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


SHAPE_REFUSED = {
    "answerable": False,
    "unsupported": "row-level arithmetic",
    "reason": "The formula is per row.",
    "dimensions": [
        {"table": "dw.members", "column": "member_id", "via": [ONE.id], "label": "Member"}
    ],
}


def _shape_refused(joins, engine=None):
    """A spec naming a relationship, refused for a shape no spec says: the plan never read
    it. The later path, and the answer. `engine`: who wrote the spec (the model's, unless
    a person's pick resumed it)."""
    later = Later(ANSWERED)
    found = answer(
        "Orders per member, by the score formula", snapshot([ORDERS, MEMBERS], joins),
        client=FakeModel(SHAPE_REFUSED), model_id="m", engine=engine,
        run_sql=lambda *a: QueryResult(["n"], [["1"]], 0), today=date(2026, 12, 4),
        later=[Path("direct", later)],
    )  # fmt: skip
    return later, found


def test_a_shape_refused_over_the_only_join_goes_on():
    later, found = _shape_refused([ONE])
    assert later.asked == 1
    assert found.status == "answered", found.message
    assert found.fallthrough[0].kind == "shape"


def test_a_shape_refused_over_a_relationship_the_model_chose_goes_on():
    # BIRD-Interact s2 (2026-12-06): a role the model chose among several, on a spec the
    # plan refused for its shape, held 46 refusals over eight runs from the later paths;
    # 13 of their 22 turns the model's SQL answered right in another run. The later path
    # reads the words the model read the role from (2026-12-05 ruling, extended).
    later, found = _shape_refused([ONE, OTHER])
    assert later.asked == 1
    assert found.status == "answered", found.message
    assert found.fallthrough[0].kind == "shape"


def test_a_shape_refused_over_a_route_a_person_picked_is_held():
    # The route picked from those offered resumes its spec as it was (join_selection): no
    # later path is told the pick, so the plan's refusal is the answer.
    spec = QuerySpec.model_validate(SHAPE_REFUSED)
    later, found = _shape_refused([ONE, OTHER], engine=ReplayEngine(spec))
    assert later.asked == 0
    assert found.status == "not_answerable"
    assert (found.fallthrough[0].kind, found.fallthrough[0].held_by) == ("plan_refused", "join.via")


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


def test_a_later_path_s_coded_note_reaches_its_review_as_words():
    # BIRD-Interact s2 icb01/icb02 (2026-12-06): a later path's notes held a note the code
    # made (PathAnswer.notes: its words, or coded notes); the review's payload could not be
    # written, and the review of 13 to 20 answers a run passed them unread.
    from core.query import answer as answer_module
    from core.query.notes import note

    model = FakeModel({"answers": True})
    coded = note("period.on", column="orders.day")
    got = PathAnswer(
        status="answered", sql="SELECT 1 AS n", columns=["n"], rows=[["1"]],
        notes=["its own words", coded],
    )  # fmt: skip
    doubt, _ = answer_module._later_doubt("q", Path("direct", Later(got)), got, [], [], model, "m")
    assert doubt is None
    assert len(model.calls) == 1
    sent = json.loads(model.calls[0]["messages"][0]["content"][0]["text"])
    assert sent["notes"] == ["its own words", coded.text]


FAILED = PathAnswer(status="failed", message="boom")


def _aside(*later: Later):
    model = FakeModel(REFUSED)
    found = answer(
        QUESTION, _members(json_profile=False), client=model, model_id="m",
        run_sql=lambda *a: QueryResult(["n"], [["1"]], 0), today=date(2026, 12, 4),
        later=[Path("direct", p) for p in later], spec_aside=True,
    )  # fmt: skip
    return model, found


def test_a_question_read_with_the_spec_set_aside_asks_no_spec_and_the_later_path_answers():
    # A choice the person answered in words, asked again (application question_runner):
    # the model's SQL reads it, the QuerySpec not asked a second time.
    later = Later(ANSWERED)
    model, found = _aside(later)
    assert (model.calls, later.asked) == ([], 1)
    assert (found.status, found.engine) == ("answered", "direct")
    assert [(f.kind, f.code) for f in found.fallthrough[:1]] == [(SPEC_ASIDE, SPEC_ASIDE)]


def test_a_question_read_with_the_spec_set_aside_no_path_answers_says_why_in_reader_words():
    # Failed: the choice not applied, said in the reader's language.
    _, found = _aside(Later(FAILED))
    assert found.status == "not_answerable"
    assert found.message == asked("choice_repeated", options="", language="en")
    # Refused by the path that read the data: its words.
    said = PathAnswer(status="not_answerable", message="No column holds a member's rank.")
    _, found = _aside(Later(said))
    assert found.message == "No column holds a member's rank."


def test_a_later_path_s_coded_failure_is_never_the_refusal_shown():
    # BIRD-Interact s2g: "[sparql.repair_failed] SPARQL을 고쳐 …" ended an English answer
    # the spec had stepped aside from; coded, the path's mechanics are never said.
    shape = {"answerable": False, "reason": "per row", "unsupported": "row-level arithmetic"}
    repair = PathAnswer(
        status="failed",
        message=f"[{REPAIR_FAILED}] SPARQL을 고쳐 달라는 요청이 반복됐습니다: 문법 오류",
        failure_code=REPAIR_FAILED,
    )
    found = _through(_members(json_profile=False), Later(repair), Later(FAILED), refused=shape)
    assert found.status == "not_answerable"
    # The spec's own words (no later path read the data and refused it).
    assert found.message == "per row"
    assert [(f.engine, f.kind, f.code) for f in found.fallthrough][1] == (
        "ontop",
        "failed",
        REPAIR_FAILED,
    )
    found = _through(_members(json_profile=False), Later(repair), Later(ANSWERED), refused=shape)
    assert (found.status, found.engine) == ("answered", "direct")


class _NoTool:
    """A model answering with no tool use: the spec's reading is not given."""

    def converse(self, **_):
        return {"output": {"message": {"content": [{"text": "?"}]}}, "usage": {}}


def test_a_spec_reading_not_given_is_said_failed_in_the_reader_s_language():
    # BIRD-Interact s2f: "모델이 질문을 해석하지 못했습니다." ended an English answer.
    for language, question in (("en", QUESTION), ("ko", "최상위 등급 회원은 몇 명인가요?")):
        found = answer(
            question, _members(json_profile=False), client=_NoTool(), model_id="m",
            run_sql=lambda *a: QueryResult(["n"], [["1"]], 0), today=date(2026, 12, 4),
            later=[Path("direct", Later(FAILED))],
        )  # fmt: skip
        assert found.status == "failed"
        assert found.message == asked("path_failed", options="", language=language)
        assert found.fallthrough[0].reason == "모델이 질문을 해석하지 못했습니다."


def test_a_review_doubt_written_in_another_language_is_said_in_the_reader_s():
    # BIRD-Interact s2f: a Korean doubt ended an English refusal. Written in the reader's
    # language (a value quoted in another script one word of it), it is said as written;
    # else the question's words it names, else the catalog's pointer to the query shown.
    def problem(reason: str, stated: str = "", language: str = "en") -> str:
        doubt = Fallthrough(
            engine="direct", kind="doubted", reason=reason, stated=stated,
            difference="condition_missing",
        )  # fmt: skip
        reading = READER.set(language)
        try:
            refusal = refused_by_doubt(doubt, None)
        finally:
            READER.reset(reading)
        assert refusal is not None and refusal.code == "review.condition_missing"
        return str(refusal.params["problem"])

    korean = "질문은 Stable이 아닌 사이트를 요구하지만 SQL은 stable인 사이트만 남깁니다."
    english = "The SQL keeps only sites whose state is 'stable', the opposite of the question."
    quoting = "The SQL keeps region '서울' only, which the question never asks."
    assert problem(english) == english
    assert problem(quoting) == quoting
    stated = "structural state does not contain Stable"
    assert problem(korean, stated) == stated
    assert problem(korean) == asked("doubt_unsaid", options="", language="en")
    assert problem(korean, language="ko") == korean
    assert problem(english, language="ja") == asked("doubt_unsaid", options="", language="ja")
