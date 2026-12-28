"""A definition of the things of one table asked of the rows of another (plan/held._from_its_own,
resolve_tables._join_path; definition table path.from_elsewhere): a regular is a person of the gold
grade whose office has 20 desks or more. Of a parcel, that office is its sender's, whichever office
took the parcel in, and where a parcel names two people the person asking says whose it is. By hand,
and by the interpreter. Synthetic data."""

import json
from datetime import date

import pytest
from oracle.engine import differ
from test_left_empty_told import Writes
from test_query_semantics import _ran, column, join, loaded, on_duck, snapshot, table

from core.knowledge.model import MetricKnowledge, TermKnowledge
from core.query.answer import answer
from core.query.engines import ReplayEngine
from core.query.held import HeldDefinition, class_id, held_id
from core.query.join_choice import apply, offer, placed_as_chosen, signature
from core.query.plan import PlanRefusal, Unsupported, answer_rows, compile_plan
from core.query.plan.held import minted, placed, tagged
from core.query.previous_answer import PreviousAnswer, following
from core.query.spec import ConditionTree, Expression, JoinPathChoice, Labels, QuerySpec
from core.query.spec_edit import SpecEdit

T = date(2026, 7, 31)
PARCELS = table(
    "mail.parcels",
    [
        *(column(c, "string", "identifier") for c in ("parcel_id", "sender", "receiver", "office")),
        column("weight", "bigint", "measure"),
    ],
    key_columns=["parcel_id"],
    key_verified=True,
)
PEOPLE = table(
    "mail.people",
    [
        column("person_id", "string", "identifier"),
        column("grade", "string", "code", values=["gold", "plain"]),
        column("office_id", "string", "identifier"),
    ],
    role="dimension",
    key_columns=["person_id"],
    key_verified=True,
)
OFFICES = table(
    "mail.offices",
    [
        column("office_id", "string", "identifier"),
        column("desks", "bigint", "measure"),
        column("side", "string", "code", values=["east", "west"]),
    ],
    role="dimension",
    key_columns=["office_id"],
    key_verified=True,
)


def way(name: str, child, parent, *pair: str):
    return join(child.id, parent.id, pair).model_copy(update={"id": name})


SENT = way("sent", PARCELS, PEOPLE, "sender", "person_id")
FOR = way("for", PARCELS, PEOPLE, "receiver", "person_id")
OF_OFFICE = way("of-office", PEOPLE, OFFICES, "office_id", "office_id")
TAKEN_AT = way("taken-at", PARCELS, OFFICES, "office", "office_id")
CALLS = table(
    "mail.calls",
    [column(c, "string", "identifier") for c in ("call_id", "caller", "office")],
    key_columns=["call_id"],
    key_verified=True,
)
CALLED = way("called", CALLS, PEOPLE, "caller", "person_id")
HEARD_AT = way("heard-at", CALLS, OFFICES, "office", "office_id")
CALL_COUNT = {"table": CALLS.id, "aggregation": "count", "label": "calls"}
HEARD = [("c1", "p1", "small"), ("c2", "p2", "big"), ("c3", "p1", "big"), ("c4", "p3", "big")]
ROWS = {
    OFFICES.id: [("small", 10, "east"), ("big", 30, "west")],
    PEOPLE.id: [("p1", "gold", "big"), ("p2", "gold", "small"), ("p3", "plain", "big")],
    # p1, the one regular, sent k1 and k2, and is sent k2, k3 and k4.
    PARCELS.id: [
        ("k1", "p1", "p2", "small", 1),
        ("k2", "p1", "p1", "big", 2),
        ("k3", "p2", "p1", "big", 4),
        ("k4", "p3", "p1", "big", 8),
        ("k5", None, None, "big", 16),
        ("k6", "p2", "p2", "big", 32),
    ],
}
GOLD = {"table": PEOPLE.id, "column": "grade", "op": "=", "value": "gold"}
DESKS = {"table": OFFICES.id, "column": "desks", "op": ">=", "value": "20"}
NAMED = {**DESKS, "via": [OF_OFFICE.id]}
WORDS = "a person of the gold grade whose office has 20 desks or more"
SENT_COUNT = {"table": PARCELS.id, "aggregation": "count", "label": "parcels"}
PEOPLE_COUNT = {"table": PEOPLE.id, "aggregation": "count", "label": "people"}
# The office of a person: of a parcel, the one way there, with or without an office of its own.
ONE_WAY = [[SENT, OF_OFFICE], [SENT, OF_OFFICE, TAKEN_AT]]


def world(*joins):
    return snapshot([PARCELS, PEOPLE, OFFICES], list(joins))


def regular(known, *conditions, figure=None, others=(), words=WORDS) -> HeldDefinition:
    held = minted(
        known,
        term="regular" if figure is None else "standing",
        source="conversation:c1",
        words=words,
        table=PEOPLE.id,
        figure=Expression.model_validate(figure) if figure is not None else None,
        condition=ConditionTree.model_validate({"all_of": [*conditions]}) if conditions else None,
        others={d.id: d for d in others},
    )
    assert held is not None and held.whole
    return held


def asked(*measures: dict, **more) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, "measures": list(measures), **more})


def written(known, spec: QuerySpec, *held: HeldDefinition) -> QuerySpec:
    return placed(spec, {d.id: d for d in held}, snapshot=known).spec


def answered(known, spec: QuerySpec, data=ROWS) -> list[tuple]:
    """The rows, once the interpreter counts them so."""
    told = differ(known, spec, data)
    assert told.kind == "match", (told.kind, told.detail)
    planned = compile_plan(known, spec, today_is=T)
    rows, _ = answer_rows(planned, _ran(loaded(known, data), planned.sql))
    return sorted((tuple(r) for r in rows), key=repr)


def refused(known, spec: QuerySpec) -> tuple[str, dict]:
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, spec, today_is=T)
    assert differ(known, spec, ROWS).kind == "refused_both"
    return error.value.code, error.value.params


@pytest.mark.parametrize("joins", ONE_WAY, ids=["one office", "an office of its own"])
@pytest.mark.parametrize("office", [NAMED, DESKS], ids=["named", "unnamed"])
def test_a_definition_is_read_from_its_own_things_whichever_rows_are_counted(joins, office):
    known = world(*joins)
    held = regular(known, GOLD, office)
    its = [{"definition": held.id}]
    # k1 and k2 are a regular's. By the office a parcel was taken in at, k2, k3 and k6 would be.
    assert answered(known, written(known, asked(SENT_COUNT, filters=its), held)) == [(2,)]
    both = written(known, asked(SENT_COUNT, PEOPLE_COUNT, filters=its), held)
    assert answered(known, both) == [(2, 1)]
    alone = {**SENT_COUNT, "filters": its}
    assert answered(known, written(known, asked(alone, PEOPLE_COUNT), held)) == [(2, 3)]
    side = [{"table": OFFICES.id, "column": "side", "label": "side", "via": [OF_OFFICE.id]}]
    by_side = asked(SENT_COUNT, dimensions=side, filters=its)
    assert answered(known, written(known, by_side, held)) == [("west", 2)]


def test_a_definition_is_read_so_of_the_rows_a_metric_counts():
    """A measure that names a metric names no table: the rows are those of the metric's own."""
    of_the_catalog = [
        MetricKnowledge(
            id=i,
            name=i,
            label=i,
            table=t.id,
            aggregation="count",
            target_column=None,
            time_column=None,
            status="valid",
        )
        for i, t in (("taken-in", PARCELS), ("known-people", PEOPLE))
    ]
    known = world(SENT, OF_OFFICE, TAKEN_AT).model_copy(update={"metrics": of_the_catalog})
    held = regular(known, GOLD, DESKS)
    its = [{"definition": held.id}]
    parcels, people = ({"metric": m.id, "label": m.label} for m in of_the_catalog)
    # k1 and k2 are a regular's, by the office of who sent them, not by the one that took them in.
    assert answered(known, written(known, asked(parcels, filters=its), held)) == [(2,)]
    alone = {**parcels, "filters": its}
    assert answered(known, written(known, asked(alone, people), held)) == [(2, 3)]
    # Of its own table's metric it is placed as it was.
    spec = asked(people, filters=its)
    assert written(known, spec, held) == placed(spec, {held.id: held}).spec
    assert answered(known, written(known, spec, held)) == [(1,)]


def test_a_definition_counted_on_its_own_table_is_placed_as_it_was():
    known = world(SENT, OF_OFFICE, TAKEN_AT)
    held = regular(known, GOLD, DESKS)
    spec = asked(PEOPLE_COUNT, filters=[{"definition": held.id}])
    assert written(known, spec, held) == placed(spec, {held.id: held}).spec
    assert answered(known, written(known, spec, held)) == [(1,)]
    # So is one asked of its own table's figure alone, beside another table's.
    alone = asked({**PEOPLE_COUNT, "filters": [{"definition": held.id}]}, SENT_COUNT)
    assert written(known, alone, held) == placed(alone, {held.id: held}).spec
    assert answered(known, written(known, alone, held)) == [(1, 6)]


def test_a_definition_that_names_a_way_from_between_is_read_along_its_own():
    """A parcel "of an office with 20 desks", its office named as a person's: of a parcel's scan it
    is the office of the parcel's sender, whoever scanned it."""
    scans = table(
        "mail.scans",
        [column(c, "string", "identifier") for c in ("scan_id", "parcel_id", "person_id")],
        key_columns=["scan_id"],
        key_verified=True,
    )
    of_parcel = way("of-parcel", scans, PARCELS, "parcel_id", "parcel_id")
    by_person = way("by-person", scans, PEOPLE, "person_id", "person_id")
    joins = [of_parcel, by_person, SENT, OF_OFFICE]
    known = snapshot([scans, PARCELS, PEOPLE, OFFICES], joins)
    words = "a parcel whose sender's office has 20 desks or more"
    held = HeldDefinition(
        id=held_id("conversation:c1", words),
        term="large",
        kind="condition",
        table=PARCELS.id,
        condition=ConditionTree.model_validate({"all_of": [NAMED]}),
        words=words,
        whole=True,
    )
    seen = [("s1", "k1", "p2"), ("s2", "k1", "p2"), ("s3", "k3", "p1"), ("s4", "k4", "p2")]
    count = {"table": scans.id, "aggregation": "count", "label": "scans"}
    spec = written(known, asked(count, filters=[{"definition": held.id}]), held)
    # s1 and s2 of k1, and s4 of k4: sent by p1 and p3. By who scanned them it would be s3.
    assert answered(known, spec, {**ROWS, scans.id: seen}) == [(3,)]


def test_a_definition_says_nothing_of_rows_that_lead_to_none_of_its_own():
    """A person "whose office has 20 desks" says nothing of the offices themselves: another path
    answers. One whose offices are led by people is asked of each one's leader."""
    known = world(SENT, OF_OFFICE, TAKEN_AT)
    words = "a person whose office has 20 desks or more"
    offices = {"table": OFFICES.id, "aggregation": "count", "label": "offices"}
    for held in (regular(known, NAMED, words=words), regular(known, DESKS, words=words)):
        its = [{"definition": held.id}]
        for figures in ([offices], [SENT_COUNT, offices], [PEOPLE_COUNT, offices]):
            with pytest.raises(Unsupported) as error:
                written(known, asked(*figures, filters=its), held)
            assert error.value.params == {"field": "definition"}
    # Of the person's own column alone, no office leads to it, and it is refused as any is.
    gold = regular(known, GOLD, words="a person of the gold grade")
    alone = asked(offices, filters=[{"definition": gold.id}])
    with pytest.raises(PlanRefusal) as said:
        compile_plan(known, written(known, alone, gold), today_is=T)
    assert said.value.code == "path.none"
    # No office's own number is the leader's: none of the two is led by a person at all.
    led = world(OF_OFFICE, way("led-by", OFFICES, PEOPLE, "office_id", "person_id"))
    both = asked(PEOPLE_COUNT, offices, filters=its)
    assert answered(led, written(led, both, held)) == [(2, 0)]


def test_a_way_chosen_for_the_parcels_leaves_the_people_beside_them_their_own():
    second = way("second-office", PEOPLE, OFFICES, "person_id", "office_id")
    known = world(SENT, FOR, OF_OFFICE, second)
    held = regular(known, GOLD, NAMED)
    first = written(known, asked(SENT_COUNT, PEOPLE_COUNT, filters=[{"definition": held.id}]), held)
    where = {"start": PARCELS.id, "goal": PEOPLE.id, "field": "filters.0.all_of.0"}
    asking = offer(known, first, where)
    assert asking is not None and asking.options[0].join_path.via == ["for"]
    chosen = written(known, apply(known, first, asking.options[0].join_path), held)
    assert answered(known, chosen) == [(3, 1)]


def test_a_way_chosen_for_the_parcels_leads_the_calls_beside_them_on_from_their_own_person():
    """Chosen of the parcels, the way goes on from the person to the office. A call comes to its
    caller by the one way it has, and on to that person's office: not the one that took the call."""
    joins = [SENT, FOR, OF_OFFICE, TAKEN_AT, CALLED, HEARD_AT]
    known = snapshot([PARCELS, PEOPLE, OFFICES, CALLS], joins)
    held = regular(known, GOLD, DESKS)
    first = written(known, asked(SENT_COUNT, CALL_COUNT, filters=[{"definition": held.id}]), held)
    where = {"start": PARCELS.id, "goal": PEOPLE.id, "field": "filters.0.all_of.0"}
    asking = offer(known, first, where)
    assert asking is not None and asking.options[0].join_path.via == ["for"]
    chosen = written(known, apply(known, first, asking.options[0].join_path), held)
    assert answered(known, chosen, {**ROWS, CALLS.id: HEARD}) == [(3, 2)]


def test_a_definition_with_no_one_way_to_its_own_things_is_left_to_another_path():
    held = regular(world(SENT, OF_OFFICE, TAKEN_AT), GOLD, DESKS)
    its = asked(SENT_COUNT, filters=[{"definition": held.id}])
    second = way("second-office", PEOPLE, OFFICES, "person_id", "office_id")
    for joins in ([SENT, OF_OFFICE, second, TAKEN_AT], [SENT, TAKEN_AT]):
        with pytest.raises(Unsupported) as error:
            written(world(*joins), its, held)
        assert error.value.params == {"field": "definition"}


def test_a_placed_definition_is_placed_again_unless_a_person_chose_its_way():
    known = world(SENT, FOR, OF_OFFICE)
    held = regular(known, GOLD, DESKS)
    its = [{"definition": held.id}]
    first = written(known, asked(SENT_COUNT, filters=its), held)
    # Placed where parcels were counted, and its own table is now.
    people = written(known, asked(PEOPLE_COUNT, filters=its), held)
    assert first.filters != people.filters
    counted = first.model_copy(update={"measures": people.measures})
    assert written(known, counted, held) == people
    where = {"start": PARCELS.id, "goal": PEOPLE.id, "field": "filters.0.all_of.0"}
    asking = offer(known, first, where)
    assert asking is not None
    chosen = apply(known, first, asking.options[0].join_path)
    assert chosen != first and written(known, chosen, held) == chosen
    # What it computes is the definition's all the same.
    other = chosen.model_dump()
    other["filters"][0]["all_of"][0]["value"] = "plain"
    assert written(known, QuerySpec.model_validate(other), held) == first


def test_a_way_chosen_for_a_definition_made_of_another_is_that_of_both():
    known = world(SENT, FOR, OF_OFFICE)
    desks = {"column": {"table": OFFICES.id, "column": "desks"}}
    standing = regular(known, figure=desks, words="the desks of the person's office")
    line = {"compared": {"expression": {"definition": standing.id}, "op": ">=", "value": 20}}
    held = regular(known, GOLD, line, others=[standing])
    spec = asked(SENT_COUNT, filters=[{"definition": held.id}])
    first = written(known, spec, held, standing)
    where = {"start": PARCELS.id, "goal": PEOPLE.id, "field": "filters.0.all_of.0"}
    asking = offer(known, first, where)
    assert asking is not None and asking.options[0].join_path.via == ["for"]
    chosen = apply(known, first, asking.options[0].join_path)
    assert written(known, chosen, held, standing) == chosen
    assert answered(known, chosen) == [(3,)]


def test_a_way_chosen_for_a_definition_is_that_of_its_own_columns():
    known = world(SENT, FOR, OF_OFFICE)
    tag = regular(known, GOLD, DESKS).tag()
    # The one row kept of each office is found as its table is: what it is kept among is its own.
    kept = {"table": PEOPLE.id, "each": ["office_id"], "by": "person_id", "among": [GOLD]}
    told = {"held": tag, "all_of": [GOLD, {"one_row": kept}, NAMED]}
    spec = asked(SENT_COUNT, filters=[told, GOLD])
    where = {"start": PARCELS.id, "goal": PEOPLE.id, "field": "filters.0.all_of.0"}
    asking = offer(known, spec, where)
    assert asking is not None and asking.options[0].join_path.via == ["for"]
    held, beside = apply(known, spec, asking.options[0].join_path).filters
    grade, row, desks = held.all_of
    assert (grade.via, row.one_row.via, row.one_row.among[0].via) == (["for"], ["for"], [])
    assert desks.via == ["for", "of-office"]
    # What the question says of the person beside it was asked of with it.
    assert beside.via == ["for"]
    # Chosen for the office, the rest is of the same person.
    where = {"start": PARCELS.id, "goal": OFFICES.id, "field": "filters.0.all_of.2"}
    asking = offer(known, spec, where)
    assert asking is not None and asking.options[1].join_path.via == ["sent", "of-office"]
    held, beside = apply(known, spec, asking.options[1].join_path).filters
    grade, row, desks = held.all_of
    assert (grade.via, row.one_row.via, desks.via) == (["sent"], ["sent"], ["sent", "of-office"])
    assert beside.via == ["sent"]
    # A way that was wrong is replaced, and says nothing of the others.
    wrong = {"held": tag, "all_of": [GOLD, {**DESKS, "via": ["nowhere"]}]}
    spec = asked(SENT_COUNT, filters=[wrong])
    where = {"start": PARCELS.id, "goal": OFFICES.id, "field": "filters.0.all_of.1"}
    asking = offer(known, spec, where, replace_invalid=True)
    assert asking is not None
    grade, desks = apply(known, spec, asking.options[0].join_path).filters[0].all_of
    assert (grade.via, desks.via) == ([], ["for", "of-office"])
    # Nor does it where the wrong one starts from the definition's own things.
    wrong = {"held": tag, "all_of": [{**GOLD, "via": ["of-office"]}, NAMED]}
    spec, via = asked(SENT_COUNT, filters=[wrong]), ["for", "of-office", "led-by"]
    led = known.model_copy(
        update={"joins": [*known.joins, way("led-by", OFFICES, PEOPLE, "office_id", "person_id")]}
    )
    chosen = JoinPathChoice(
        start=PARCELS.id,
        table=PEOPLE.id,
        field="filters.0.all_of.0",
        via=via,
        signature=signature(led, via),
    )
    grade, desks = apply(led, spec, chosen).filters[0].all_of
    assert (grade.via, desks.via) == (via, ["of-office"])
    # One already named from the rows counted stays.
    known_way = {"held": tag, "all_of": [{**GOLD, "via": ["sent"]}, NAMED]}
    spec = asked(SENT_COUNT, filters=[known_way])
    asking = offer(known, spec, where)
    assert asking is not None
    grade, desks = apply(known, spec, asking.options[0].join_path).filters[0].all_of
    assert (grade.via, desks.via) == (["sent"], ["for", "of-office"])


def test_a_number_and_the_classes_of_a_definition_are_its_own_things_too():
    known = world(SENT, OF_OFFICE, TAKEN_AT)
    desks = {"column": {"table": OFFICES.id, "column": "desks"}}
    standing = regular(known, figure=desks, words="the desks of the person's office")
    each = {"table": PARCELS.id, "aggregation": "sum", "label": "desks"}
    of_sender = asked({**each, "expression": {"definition": standing.id}})
    # The desks of the senders' offices: p1 30 twice, p2 10 twice, p3 30.
    assert answered(known, written(known, of_sender, standing)) == [(110,)]
    # The same number held to a line, in the condition of another definition.
    line = {"compared": {"expression": {"definition": standing.id}, "op": ">=", "value": 20}}
    of_line = regular(known, GOLD, line, others=[standing])
    its = asked(SENT_COUNT, filters=[{"definition": of_line.id}])
    assert answered(known, written(known, its, of_line, standing)) == [(2,)]
    big = {"branches": [{"when": DESKS, "label": "big"}], "otherwise": "small"}
    classes = HeldDefinition(
        id=class_id(of_line.id, "size"),
        term="size",
        kind="classes",
        table=PEOPLE.id,
        labels=Labels.model_validate(big),
        words="by the desks of the person's office",
        whole=True,
    )
    by_size = [{"table": PARCELS.id, "label": "size", "definition": classes.id}]
    sizes = written(known, asked(SENT_COUNT, dimensions=by_size), classes)
    # Of no sender's office, k5 is of the others.
    assert answered(known, sizes) == [("big", 3), ("small", 3)]
    # Beside the people, the parcels are by their senders' offices still.
    beside = asked(PEOPLE_COUNT, SENT_COUNT, dimensions=[{**by_size[0], "table": PEOPLE.id}])
    assert answered(known, written(known, beside, classes)) == [("big", 2, 3), ("small", 1, 3)]
    inner = {"measures": [SENT_COUNT], "dimensions": by_size}
    of_each = {"table": "over", "column": "m0", "aggregation": "max", "label": "most"}
    assert answered(known, written(known, asked(of_each, over=inner), classes)) == [(3,)]
    # On its own table's rows alone a class is as it was placed, and a label the question writes
    # by a definition's condition is read as that definition is.
    own = asked(PEOPLE_COUNT, dimensions=[{**by_size[0], "table": PEOPLE.id}])
    assert answered(known, written(known, own, classes)) == [("big", 2), ("small", 1)]
    whose = {"branches": [{"when": {"definition": of_line.id}, "label": "regular"}]}
    by_whose = {"table": PARCELS.id, "label": "whose", "labels": {**whose, "otherwise": "other"}}
    spec = written(known, asked(SENT_COUNT, dimensions=[by_whose]), of_line, standing)
    assert answered(known, spec) == [("other", 4), ("regular", 2)]


def test_a_way_named_from_another_table_s_rows_comes_after_the_one_way_there():
    known = world(SENT, OF_OFFICE, TAKEN_AT)

    def by(*via: str, of: str = OFFICES.id, name: str = "side") -> QuerySpec:
        side = {"table": of, "column": name, "label": name, "via": [*via]}
        return asked(SENT_COUNT, dimensions=[side])

    assert answered(known, by("of-office")) == [("east", 2), ("west", 3), (None, 1)]
    assert answered(known, by("sent", "of-office")) == answered(known, by("of-office"))
    assert answered(known, by("taken-at")) == [("east", 1), ("west", 5)]
    # One that ends elsewhere than the column's table, or goes on from nowhere.
    assert refused(known, by("of-office", of=PEOPLE.id, name="grade"))[0] == "path.invalid"
    assert refused(known, by("of-office", "sent"))[0] == "path.invalid"
    # No relationship leads from a parcel to the people.
    assert refused(world(OF_OFFICE, TAKEN_AT), by("of-office"))[0] == "path.invalid"
    # Two of them: whose office is meant is asked.
    code, params = refused(world(SENT, FOR, OF_OFFICE), by("of-office"))
    assert (code, params["start"], params["goal"]) == ("path.ambiguous", PARCELS.id, OFFICES.id)
    assert params["via_options"] == '[["for", "of-office"], ["sent", "of-office"]]'
    assert params["field"] == "dimensions.0"


def conversation(known, held: HeldDefinition):
    """The knowledge of a conversation that told what the word means."""
    told = TermKnowledge(
        term=held.term,
        meaning=WORDS,
        source="conversation:c1",
        added_by="someone",
        added_at="2026-07-01T00:00:00Z",
        held=held.model_dump(mode="json"),
    )
    return known.model_copy(update={"terms": [told]})


def replayed(known, spec: QuerySpec | None = None, engine=None, question="parcels of regulars"):
    return answer(
        question,
        known,
        client=None,
        model_id="unused",
        engine=engine or ReplayEngine(spec),
        run_sql=on_duck(known, ROWS),
        today=T,
        check=False,
        later=[],
    )


@pytest.mark.parametrize(
    ("conditions", "sent", "received"),
    [([GOLD, NAMED], "2", "3"), ([GOLD, DESKS], "2", "3"), ([NAMED], "3", "3"), ([GOLD], "4", "5")],
    ids=["named", "unnamed", "the office alone", "the grade alone"],
)
def test_whose_definition_it_is_of_two_people_is_asked_once(conditions, sent, received):
    """A parcel names its sender and its receiver: which of them is the regular is asked once, and
    every part of what a regular is is then of that one."""
    known = world(SENT, FOR, OF_OFFICE, TAKEN_AT)
    words = "a person of the gold grade" if conditions == [GOLD] else WORDS
    held = regular(known, *conditions, words=words)
    said = conversation(known, held)
    first = replayed(said, asked(SENT_COUNT, filters=[{"definition": held.id}]))
    assert first.status == "needs_clarification" and first.clarification is not None
    ways = {o.join_path.via[0]: o.join_path for o in first.clarification.options}
    assert sorted(ways) == ["for", "sent"]
    for name, count in (("sent", sent), ("for", received)):
        then = replayed(said, apply(said, first.spec, ways[name]))
        assert (then.status, then.rows) == ("answered", [[count]])
        assert "held.applied" in [n.code for n in then.notes]
        chosen = [n.params["relationship"] for n in then.notes if n.code == "join.selected"]
        own = "sender" if name == "sent" else "receiver"
        assert len(chosen) == len(conditions) and all(own in c for c in chosen)
    # Told otherwise since, the word is the new definition's, and whose it is is asked again.
    other = regular(known, {**GOLD, "value": "plain"}, words="a person of the plain grade")
    again = replayed(conversation(known, other), apply(said, first.spec, ways["sent"]))
    assert again.status == "needs_clarification"


def test_whose_grade_and_whose_office_is_asked_once():
    """The grade of a person and the side their office is on, of a parcel that names two people:
    which of them is asked once, by whichever of the two columns it is asked, and is of both."""
    known = world(SENT, FOR, OF_OFFICE)
    grade = {"table": PEOPLE.id, "column": "grade", "label": "grade"}
    side = {"table": OFFICES.id, "column": "side", "label": "side", "via": ["of-office"]}
    spec = asked(SENT_COUNT, dimensions=[grade, side])
    where = {"start": PARCELS.id, "goal": OFFICES.id, "field": "dimensions.1"}
    by_office = offer(known, spec, where)
    by_grade = offer(known, spec, {**where, "goal": PEOPLE.id, "field": "dimensions.0"})
    assert by_office is not None and by_office.term == "side, grade"
    assert by_grade is not None and by_grade.term == "grade, side"
    assert [o.join_path.via for o in by_office.options] == [
        ["for", "of-office"],
        ["sent", "of-office"],
    ]
    assert [o.join_path.via for o in by_grade.options] == [["for"], ["sent"]]
    received = [("gold", "east", 2), ("gold", "west", 3), (None, None, 1)]
    sent = [("gold", "east", 2), ("gold", "west", 2), ("plain", "west", 1), (None, None, 1)]
    for asking in (by_office, by_grade):
        of_whom = (("for", received), ("sent", sent))
        for option, (name, rows) in zip(asking.options, of_whom, strict=True):
            chosen = apply(known, spec, option.join_path)
            assert [d.via for d in chosen.dimensions] == [[name], [name, "of-office"]]
            assert answered(known, chosen) == rows
            assert apply(known, chosen, option.join_path) == chosen
    # Two of a kind are two people's, each asked of by itself; the office of one is no other's.
    sides = asked(SENT_COUNT, dimensions=[side, {**side, "label": "other side"}, grade])
    alone = offer(known, sides, {**where, "field": "dimensions.0"})
    assert alone is not None and alone.term == "side"
    chosen = apply(known, sides, alone.options[0].join_path)
    assert [d.via for d in chosen.dimensions] == [["for", "of-office"], ["of-office"], []]
    east = {"table": OFFICES.id, "column": "side", "op": "=", "value": "east", "via": ["of-office"]}
    held = asked(SENT_COUNT, dimensions=[grade, side], filters=[east])
    for goal, field, word in (
        (PEOPLE.id, "dimensions.0", "grade"),
        (OFFICES.id, "dimensions.1", "side"),
    ):
        alone = offer(known, held, {**where, "goal": goal, "field": field})
        assert alone is not None and alone.term == word
    # A path that leads nowhere is replaced, and what is read on from that person is theirs too.
    astray = asked(SENT_COUNT, dimensions=[{**grade, "via": ["nowhere"]}, side])
    mended = {"start": PARCELS.id, "goal": PEOPLE.id, "field": "dimensions.0"}
    asking = offer(known, astray, mended, replace_invalid=True)
    assert asking is not None and asking.term == "grade, side"
    chosen = apply(known, astray, asking.options[0].join_path)
    assert [d.via for d in chosen.dimensions] == [["for"], ["for", "of-office"]]


def test_a_way_chosen_for_the_parcels_is_not_one_of_the_people_counted_beside_them():
    """What the question names on from the people is theirs where they are counted too, and is asked
    of no parcel (definition table across.via). A definition's is of its own person in both."""
    known = world(SENT, FOR, OF_OFFICE, TAKEN_AT)
    held = regular(known, GOLD, NAMED)
    side = {"table": OFFICES.id, "column": "side", "label": "side", "via": ["of-office"]}
    office = {"table": PEOPLE.id, "column": "office_id", "label": "office"}
    figures = [SENT_COUNT, PEOPLE_COUNT]
    spec = asked(*figures, dimensions=[side, office], filters=[{"definition": held.id}])
    spec = written(known, spec, held)
    where = {"start": PARCELS.id, "goal": PEOPLE.id, "field": "filters.0.all_of.0"}
    asking = offer(known, spec, where)
    assert asking is not None and asking.term == "people · grade, office, offices · desks"
    chosen = apply(known, spec, asking.options[1].join_path)
    assert [d.via for d in chosen.dimensions] == [["of-office"], ["sent"]]
    assert [c.via for c in chosen.filters[0].all_of] == [["sent"], ["sent", "of-office"]]
    # Nor is it by the office alone that the definition reads.
    large = regular(known, NAMED, words="a person whose office has 20 desks or more")
    spec = asked(*figures, dimensions=[side], filters=[{"definition": large.id}])
    spec = written(known, spec, large)
    where = {"start": PARCELS.id, "goal": OFFICES.id, "field": "filters.0.all_of.0"}
    asking = offer(known, spec, where)
    assert asking is not None and asking.term == "offices"
    chosen = apply(known, spec, asking.options[1].join_path)
    assert chosen.dimensions[0].via == ["of-office"]
    assert chosen.filters[0].all_of[0].via == ["sent", "of-office"]


@pytest.mark.parametrize(
    "conditions", [[GOLD, NAMED], [GOLD, DESKS], [NAMED]], ids=["named", "unnamed", "the office"]
)
def test_whose_definition_it_is_stays_chosen_in_the_question_after(conditions):
    """A follow-up that edits the answer writes the definition again by its name alone, and the
    person whose it is was chosen: every part of it stays that one's."""
    known = world(SENT, FOR, OF_OFFICE, TAKEN_AT)
    held = regular(known, *conditions)
    its = [{"definition": held.id}]
    first = written(known, asked(SENT_COUNT, filters=its), held)
    goal = PEOPLE.id if len(conditions) > 1 else OFFICES.id
    where = {"start": PARCELS.id, "goal": goal, "field": "filters.0.all_of.0"}
    asking = offer(known, first, where)
    assert asking is not None
    chosen = apply(known, first, asking.options[1].join_path)
    heavy = {"table": PARCELS.id, "column": "weight", "op": ">", "value": "1"}
    after = written(known, asked(SENT_COUNT, filters=[*its, heavy]), held)
    assert after.filters[0] == first.filters[0] != chosen.filters[0]
    assert placed_as_chosen(known, chosen, after).filters[0] == chosen.filters[0]
    # Of the people counted themselves it is their own office.
    people = written(known, asked(PEOPLE_COUNT, filters=its), held)
    assert placed_as_chosen(known, chosen, people) == people
    # Where it was never chosen, nothing is; nor of an office reached another way since.
    assert placed_as_chosen(known, first, after) is after
    moved = after.model_copy(deep=True)
    moved.filters[0].all_of[-1].via = ["second-office"]
    assert placed_as_chosen(known, chosen, moved).filters[0].all_of[-1].via == ["second-office"]


def test_a_definition_told_otherwise_since_keeps_the_way_chosen_for_the_one_in_it():
    known = world(SENT, FOR, OF_OFFICE, TAKEN_AT)

    def told(desks: str) -> tuple[HeldDefinition, HeldDefinition]:
        gold = regular(known, GOLD, words="a person of the gold grade")
        words = f"a person of the gold grade whose office has {desks} desks or more"
        inner = {"definition": gold.id}
        large = minted(
            known,
            term="mainstay",
            source="conversation:c1",
            words=words,
            table=PEOPLE.id,
            figure=None,
            condition=ConditionTree.model_validate({"all_of": [inner, {**NAMED, "value": desks}]}),
            others={gold.id: gold},
        )
        assert large is not None and large.whole
        return gold, large

    def said(desks: str):
        gold, large = told(desks)
        terms = [conversation(known, d).terms[0] for d in (gold, large)]
        return known.model_copy(update={"terms": terms})

    spec = asked(SENT_COUNT, filters=[{"definition": told("20")[1].id}])
    first = replayed(said("20"), spec)
    assert first.clarification is not None
    assert first.clarification.term == "people · grade, offices · desks"
    chosen = apply(known, first.spec, first.clarification.options[1].join_path)
    assert replayed(said("20"), chosen).rows == [["2"]]
    # Of the desks, told otherwise, it is asked again whose; the grade stays the one chosen.
    again = replayed(said("10"), chosen)
    assert again.status == "needs_clarification" and again.clarification is not None
    assert again.clarification.term == "offices"


@pytest.mark.parametrize(("way", "count", "heavy"), [("sent", "2", "1"), ("for", "3", "3")])
def test_the_question_after_is_not_asked_again_whose_definition_it_is(way, count, heavy):
    known = world(SENT, FOR, OF_OFFICE, TAKEN_AT)
    held = regular(known, GOLD, NAMED)
    said = conversation(known, held)
    its = [{"definition": held.id}]
    asking = replayed(said, asked(SENT_COUNT, filters=its)).clarification
    assert asking is not None
    option = next(o for o in asking.options if o.join_path.via[0] == way)
    first = written(known, asked(SENT_COUNT, filters=its), held)
    found = replayed(said, apply(said, first, option.join_path))
    assert (found.status, found.rows) == ("answered", [[count]])
    over_one = {"table": PARCELS.id, "column": "weight", "op": ">", "value": "1"}
    writer = Writes(
        asked(SENT_COUNT, filters=[*its, over_one]).model_dump(), edit=SpecEdit(edits_previous=True)
    )
    with following(PreviousAnswer(question="", engine="queryspec", sql=found.sql, spec=found.spec)):
        after = replayed(said, engine=writer, question="only those heavier than 1")
    assert (after.status, after.rows, len(writer.asked)) == ("answered", [[heavy]], 1)


def test_a_way_named_from_the_rows_counted_is_none_to_choose():
    known = world(SENT, FOR, OF_OFFICE)
    grade = {"table": PEOPLE.id, "column": "grade", "label": "grade"}
    side = {"table": OFFICES.id, "column": "side", "label": "side", "via": ["of-office"]}
    spec = asked(SENT_COUNT, dimensions=[grade, side])
    told = asked(SENT_COUNT, dimensions=[{**side, "via": ["sent", "of-office"]}])
    where = {"start": PARCELS.id, "goal": OFFICES.id}
    assert offer(known, told, {**where, "field": "dimensions.0"}) is None
    # Nor is there one of another place than the one asked for.
    assert offer(known, spec, {**where, "field": "dimensions.0"}) is None
    # Nor does one so named keep the other from being asked of.
    two = asked(SENT_COUNT, dimensions=[told.dimensions[0].model_dump(), {**side, "via": []}])
    asking = offer(known, two, where)
    assert asking is not None and asking.options[0].join_path.field == "dimensions.1"


def test_a_way_the_question_names_from_another_counted_table_is_that_table_s():
    """The people and the parcels by the side of a person's office: whoever writes so says nothing
    of the parcels, which are by the one office they have."""
    side = {"table": OFFICES.id, "column": "side", "label": "side", "via": ["of-office"]}
    both = asked(PEOPLE_COUNT, SENT_COUNT, dimensions=[side])
    for joins in (
        [SENT, OF_OFFICE, TAKEN_AT],
        [SENT, FOR, OF_OFFICE, TAKEN_AT],
        [OF_OFFICE, TAKEN_AT],
    ):
        assert answered(world(*joins), both) == [("east", 1, 1), ("west", 2, 5)]
    # Nor does one of a label written out.
    known = world(SENT, OF_OFFICE, TAKEN_AT)
    size = {"branches": [{"when": NAMED, "label": "big"}], "otherwise": "small"}
    sizes = asked(
        PEOPLE_COUNT, SENT_COUNT, dimensions=[{"table": PEOPLE.id, "label": "size", "labels": size}]
    )
    assert answered(known, sizes) == [("big", 2, 5), ("small", 1, 1)]
    # Neither a definition placed nor what stands beside one in a tree takes the other's reading.
    held = regular(known, NAMED, words="a person whose office has 20 desks or more")
    east = {"table": OFFICES.id, "column": "side", "op": "=", "value": "east", "via": ["of-office"]}
    either = [{"any_of": [{"definition": held.id}, east]}]
    spec = written(known, asked(PEOPLE_COUNT, SENT_COUNT, filters=either), held)
    # Every person; k1, k2 and k4 by whom they are from, k1 by the office that took it in too.
    assert answered(known, spec) == [(3, 3)]


def test_a_way_named_for_two_tables_figures_is_of_the_rows_it_starts_from():
    grade = {"table": PEOPLE.id, "column": "grade", "label": "grade", "via": ["for"]}
    by_grade = asked(SENT_COUNT, PEOPLE_COUNT, dimensions=[grade])
    received = [("gold", 5, 2), ("plain", 0, 1), (None, 1, 0)]
    assert answered(world(SENT, FOR, OF_OFFICE), by_grade) == received
    # From a table neither counts: after the way each has there, whichever office took it in.
    side = {"table": OFFICES.id, "column": "side", "label": "side", "via": ["of-office"]}
    joins = [SENT, OF_OFFICE, TAKEN_AT, CALLED, HEARD_AT]
    known = snapshot([PARCELS, PEOPLE, OFFICES, CALLS], joins)
    by_side = asked(SENT_COUNT, CALL_COUNT, dimensions=[side])
    of_persons = [("east", 2, 1), ("west", 3, 3), (None, 1, 0)]
    assert answered(known, by_side, {**ROWS, CALLS.id: HEARD}) == of_persons
    # One through a relationship that is not there is of no table's rows.
    wrong = asked(PEOPLE_COUNT, SENT_COUNT, dimensions=[{**side, "via": ["nowhere", "of-office"]}])
    with pytest.raises(PlanRefusal) as said:
        compile_plan(world(SENT, OF_OFFICE, TAKEN_AT), wrong, today_is=T)
    assert said.value.code == "path.invalid"


def test_the_ways_to_choose_from_go_on_as_the_path_named_does():
    side = {"table": OFFICES.id, "column": "side", "label": "side"}
    for via in (["of-office"], ["of-office", "nowhere"]):
        spec = asked(SENT_COUNT, dimensions=[{**side, "via": via}])
        with pytest.raises(PlanRefusal) as said:
            compile_plan(world(SENT, FOR, OF_OFFICE), spec, today_is=T)
        assert said.value.code == "path.ambiguous"
        ways = said.value.params
        assert [len(ways[k].split(", ")) for k in ("chains", "routes")] == [2, 2]
        assert sorted(json.loads(ways["via_options"])) == [
            ["for", "of-office"],
            ["sent", "of-office"],
        ]


def test_a_definition_s_tag_stands_whatever_way_it_is_read_by():
    known = world(SENT, OF_OFFICE)
    held = regular(known, GOLD, DESKS)
    spec = written(known, asked(SENT_COUNT, filters=[{"definition": held.id}]), held)
    assert tagged(spec) == [held.tag()]
    assert written(known, spec, held) == spec
    # A replayed one, which no session holds, stays as it was stored.
    assert placed(spec, {}, snapshot=known).spec == spec
