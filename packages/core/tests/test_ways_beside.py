"""A column asked of the rows of several counted tables, its way named from one of them
(plan/resolve._said_of, _onward; definition table across.via), and what the answer says of how it
was read (join_choice.selected_notes). A parcel names who sent it and who it is for: by the grade of
who sent it, a scan of the parcel is of who sent the parcel, whoever scanned it. By hand, and by the
interpreter. Synthetic data."""

from datetime import UTC, datetime

import pytest
from oracle.engine import differ
from test_held_ways import (
    CALL_COUNT,
    CALLED,
    CALLS,
    FOR,
    GOLD,
    HEARD,
    HEARD_AT,
    NAMED,
    OF_OFFICE,
    OFFICES,
    PARCELS,
    PEOPLE,
    PEOPLE_COUNT,
    ROWS,
    SENT,
    SENT_COUNT,
    TAKEN_AT,
    T,
    answered,
    asked,
    regular,
    way,
    written,
)
from test_query_semantics import _ran, column, loaded, snapshot, table

from core.knowledge.model import (
    JoinKnowledge,
    MetricKnowledge,
    SameRows,
    TermKnowledge,
    TermRef,
)
from core.query.join_choice import selected_notes
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.same_rows import reads

SCANS = table(
    "mail.scans",
    [column(c, "string", "identifier") for c in ("scan_id", "parcel_id", "before", "person_id")],
    key_columns=["scan_id"],
    key_verified=True,
)
OF_PARCEL = way("of-parcel", SCANS, PARCELS, "parcel_id", "parcel_id")
AFTER = way("after", SCANS, PARCELS, "before", "parcel_id")
BY_PERSON = way("by-person", SCANS, PEOPLE, "person_id", "person_id")
SCANNED = {"table": SCANS.id, "aggregation": "count", "label": "scans"}
# s1 and s2 of the parcel p1 sent p2, s4 of the one p3 sent p1, s5 of one no one sent, s6 of none.
SEEN = [
    ("s1", "k1", "k6", "p3"),
    ("s2", "k1", "k6", "p3"),
    ("s3", "k3", "k6", "p1"),
    ("s4", "k4", "k6", "p2"),
    ("s5", "k5", "k6", "p3"),
    ("s6", None, "k6", "p1"),
]
DATA = {**ROWS, SCANS.id: SEEN, CALLS.id: HEARD}


def post(*joins, **more):
    return snapshot([PARCELS, PEOPLE, OFFICES, SCANS, CALLS], [*joins], **more)


def by(name: str, *via: str, of=PEOPLE) -> dict:
    return {"table": of.id, "column": name, "label": name, "via": [*via]}


def told(known, spec) -> list[tuple[str, str]]:
    """What the answer says each column was read by."""
    return [
        (n.params["reference"], n.params["relationship"])
        for n in selected_notes(known, spec)
        if n.code == "join.selected"
    ]


def ours(*refers: tuple) -> TermKnowledge:
    """What is the asker's own unless the question says otherwise: a table's column at a value."""
    return TermKnowledge(
        term="ours", meaning="What our team handles.", default_filter=True, source="user",
        added_by="u", added_at=datetime(2026, 7, 1, tzinfo=UTC),
        refers=[TermRef(table=t.id, column=name, values=[value]) for t, name, value in refers],
    )  # fmt: skip


def refused(known, spec) -> tuple[str, str]:
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, spec, today_is=T)
    assert differ(known, spec, DATA).kind == "refused_both"
    return error.value.code, error.value.params["start"]


OF_BOTH = {
    # Who sent k1, k2, k3 and k6 is of the gold grade, and who k1 to k4 and k6 are for.
    "sent": [("gold", 4, 3), ("plain", 1, 1), (None, 1, 2)],
    "for": [("gold", 5, 4), (None, 1, 2)],
}


@pytest.mark.parametrize("own", [[], [BY_PERSON]], ids=["no one", "who scanned it"])
@pytest.mark.parametrize("name", ["sent", "for"])
def test_the_person_named_of_a_parcel_is_that_of_its_scans(name, own):
    known = post(SENT, FOR, OF_PARCEL, *own)
    spec = asked(SENT_COUNT, SCANNED, dimensions=[by("grade", name)])
    assert answered(known, spec, DATA) == OF_BOTH[name]
    whose = "sender" if name == "sent" else "receiver"
    assert told(known, spec) == [("grade", f"parcels · {whose} → people")]
    # In whichever order they are counted, and named from the scans as well.
    turned = asked(SCANNED, SENT_COUNT, dimensions=[by("grade", "of-parcel", name)])
    assert answered(known, turned, DATA) == [(g, scans, sent) for g, sent, scans in OF_BOTH[name]]
    assert told(known, turned) == [
        ("grade", f"scans · parcel_id → parcels · {whose} → people"),
    ]


@pytest.mark.parametrize("own", [[], [BY_PERSON]], ids=["no one", "who scanned it"])
def test_so_is_what_a_condition_or_a_label_reads_of_that_person(own):
    known = post(SENT, FOR, OF_PARCEL, *own)
    gold = {"table": PEOPLE.id, "column": "grade", "op": "=", "value": "gold", "via": ["sent"]}
    assert answered(known, asked(SENT_COUNT, SCANNED, filters=[gold]), DATA) == [(4, 3)]
    either = {"any_of": [gold, {**gold, "value": "plain", "via": ["for"]}]}
    assert answered(known, asked(SENT_COUNT, SCANNED, filters=[either]), DATA) == [(4, 3)]
    labels = {"branches": [{"when": gold, "label": "gold"}], "otherwise": "other"}
    kinds = [{"table": PARCELS.id, "label": "kind", "labels": labels}]
    spec = asked(SENT_COUNT, SCANNED, dimensions=kinds)
    assert answered(known, spec, DATA) == [("gold", 4, 3), ("other", 2, 3)]
    assert told(known, spec) == [("people · grade", "parcels · sender → people")]
    # Of each person first, and then how many there are.
    inner = {"measures": [SENT_COUNT, SCANNED], "dimensions": [by("person_id", "sent")]}
    most = [{"table": "over", "column": m, "aggregation": "max", "label": m} for m in ("m0", "m1")]
    spec = asked(*most, over=inner)
    assert answered(known, spec, DATA) == [(2, 2)]
    assert told(known, spec) == [("person_id", "parcels · sender → people")]


def test_the_one_way_a_parcel_has_says_nothing_of_who_scanned_it():
    """A parcel that names one person is by them with nothing named: naming the way says no more,
    and the scans are by the person each names. The answer says how both were read."""
    known = post(SENT, OF_PARCEL, BY_PERSON)
    spec = asked(SENT_COUNT, SCANNED, dimensions=[by("grade", "sent")])
    assert answered(known, spec, DATA) == [("gold", 4, 3), ("plain", 1, 3), (None, 1, 0)]
    assert told(known, spec) == [
        ("grade", "parcels · sender → people"),
        ("grade", "scans · person_id → people"),
    ]
    # Of scans that name no one of their own it is the parcel's all the same, and said once.
    known = post(SENT, OF_PARCEL)
    assert answered(known, spec, DATA) == OF_BOTH["sent"]
    assert told(known, spec) == [("grade", "parcels · sender → people")]
    # So it is of an inner question's rows, and of a condition beside.
    known = post(SENT, OF_PARCEL, BY_PERSON)
    inner = {"measures": [SENT_COUNT, SCANNED], "dimensions": [by("grade", "sent")]}
    most = {"table": "over", "column": "m1", "aggregation": "max", "label": "most"}
    gold = {"table": PEOPLE.id, "column": "grade", "op": "=", "value": "gold", "via": ["sent"]}
    spec = asked(most, over={**inner, "filters": [gold]})
    assert answered(known, spec, DATA) == [(3,)]
    assert told(known, spec) == [
        ("grade, people · grade", "parcels · sender → people"),
        ("grade, people · grade", "scans · person_id → people"),
    ]


SENDER = by("sender", of=PARCELS)
# By who sent a parcel, their code and their grade: the parcels, and the scans of each's parcels.
OF_SENDERS = [("p1", "gold", 2, 2), ("p2", "gold", 2, 1), ("p3", "plain", 1, 1), (None, None, 1, 2)]


@pytest.mark.parametrize(
    ("code", "start"),
    [
        (SENDER, []),
        (SENDER, ["of-parcel"]),
        ({**SENDER, "via": ["of-parcel"]}, ["of-parcel"]),
    ],
    ids=["of a parcel", "of a scan", "and so its code"],
)
def test_the_grade_beside_a_person_s_code_is_that_person_s_whoever_scanned_it(code, start):
    """The parcel names one person, and the way to them says nothing of who scanned it: but asked
    by their code as the parcel holds it, the grade beside it is theirs (2026-12-30: of a table
    that names two of its own, it was refused, the name of a code it had read)."""
    known = post(SENT, OF_PARCEL, BY_PERSON)
    grade = by("grade", *start, "sent")
    spec = asked(SENT_COUNT, SCANNED, dimensions=[code, grade])
    assert answered(known, spec, DATA) == OF_SENDERS
    turned = answered(known, asked(SCANNED, SENT_COUNT, dimensions=[grade, code]), DATA)
    assert {(person, g, sent, scans) for g, person, scans, sent in turned} == {*OF_SENDERS}
    [(_, relationship)] = [t for t in told(known, spec) if t[0] == "grade"]
    assert relationship.endswith("parcels · sender → people")


def test_so_it_is_where_the_code_is_what_the_question_keeps_its_rows_by():
    known = post(SENT, OF_PARCEL, BY_PERSON)
    of_two = {"table": PARCELS.id, "column": "sender", "op": "in", "value": ["p1", "p3"]}
    grade = by("grade", "sent")
    spec = asked(SENT_COUNT, SCANNED, dimensions=[grade], filters=[of_two])
    assert answered(known, spec, DATA) == [("gold", 2, 2), ("plain", 1, 1)]
    also = {"all_of": [of_two, {**GOLD, "via": ["sent"]}]}
    spec = asked(SENT_COUNT, SCANNED, dimensions=[grade], filters=[also])
    assert answered(known, spec, DATA) == [("gold", 2, 2)]
    # One that some of the rows are kept by says nothing of the others: each by its own.
    either = {
        "any_of": [of_two, {"table": PARCELS.id, "column": "weight", "op": ">", "value": "0"}]
    }
    spec = asked(SENT_COUNT, SCANNED, dimensions=[grade], filters=[either])
    assert answered(known, spec, DATA) == [("gold", 4, 2), ("plain", 1, 3), (None, 1, 0)]


def test_a_condition_on_the_person_of_a_code_is_on_them_too():
    known = post(SENT, OF_PARCEL, BY_PERSON)
    plain = {**GOLD, "value": "plain", "via": ["sent"]}
    spec = asked(SENT_COUNT, SCANNED, dimensions=[SENDER], filters=[plain])
    assert answered(known, spec, DATA) == [("p3", 1, 1)]


def test_figures_that_are_neither_of_the_table_the_code_is_of_are_read_by_it_as_well():
    """Scans and calls about a parcel by its sender, their code and their grade, the way named from
    the scans: a call is by the sender of the parcel it is about, whoever called."""
    about = way("about", CALLS, PARCELS, "call_id", "parcel_id")
    data = {**DATA, CALLS.id: [("k1", "p3", None), ("k4", "p1", None), ("k4", "p1", None)]}
    known = post(SENT, OF_PARCEL, about, CALLED)
    spec = asked(SCANNED, CALL_COUNT, dimensions=[SENDER, by("grade", "of-parcel", "sent")])
    assert answered(known, spec, data) == [
        ("p1", "gold", 2, 1),
        ("p2", "gold", 1, 0),
        ("p3", "plain", 1, 2),
        (None, None, 2, 0),
    ]
    assert len(told(known, spec)) == 1


LABELS = table(
    "mail.labels",
    [column(c, "string", "identifier") for c in ("label_id", "parcel_id", "kind", "was_on")],
    key_columns=["label_id"],
    key_verified=True,
    unique_sets=[["parcel_id"]],
)
ON_PARCEL = way("on-parcel", LABELS, PARCELS, "parcel_id", "parcel_id")
LABELLED = way("labelled", PARCELS, LABELS, "parcel_id", "parcel_id")
LABEL_COUNT = {"table": LABELS.id, "aggregation": "count", "label": "labels"}
# k1's and k3's, one of a parcel no row holds and one of none.
PRINTED = [
    ("l1", "k1", "fragile", "k3"),
    ("l3", "k3", "plain", "k1"),
    ("l8", "k8", "fragile", "k2"),
    ("l0", None, "plain", None),
]
STUCK = {**DATA, LABELS.id: PRINTED}
PARCEL, KIND = by("parcel_id", of=PARCELS), by("kind", "labelled", of=LABELS)


def labelled(*joins):
    return snapshot([PARCELS, PEOPLE, OFFICES, SCANS, CALLS, LABELS], [*joins])


def test_a_row_the_way_comes_back_to_is_of_its_own_value():
    """By a parcel and the kind of its label, the labels counted: each is of the kind it is itself,
    those of a parcel no row holds too (2026-12-30: read again by the parcel, they were of none)."""
    known = labelled(ON_PARCEL, LABELLED)
    spec = asked(SENT_COUNT, LABEL_COUNT, dimensions=[PARCEL, KIND])
    assert [r for r in answered(known, spec, STUCK) if r[3]] == [
        ("k1", "fragile", 1, 1),
        ("k3", "plain", 1, 1),
        (None, "fragile", 0, 1),
        (None, "plain", 0, 1),
    ]
    fragile = {"table": LABELS.id, "column": "kind", "op": "=", "value": "fragile"}
    kept = asked(
        SENT_COUNT, LABEL_COUNT, dimensions=[PARCEL], filters=[{**fragile, "via": ["labelled"]}]
    )
    assert answered(known, kept, STUCK) == [("k1", 1, 1), (None, 0, 1)]


def test_so_is_one_it_comes_back_to_by_several_joins():
    """By the parcel a scan is of and the kind of that parcel's label: a label comes to the scan by
    way of its parcel, and back to itself the same way."""
    last = way("last", PARCELS, SCANS, "parcel_id", "parcel_id")
    known = labelled(OF_PARCEL, last, ON_PARCEL, LABELLED)
    one_each = [("s1", "k1", None, None), ("s3", "k3", None, None), ("s7", "k7", None, None)]
    data = {**STUCK, SCANS.id: one_each}
    dims = [by("parcel_id", of=SCANS), by("kind", "of-parcel", "labelled", of=LABELS)]
    spec = asked(SCANNED, LABEL_COUNT, dimensions=dims)
    assert answered(known, spec, data) == [
        ("k1", "fragile", 1, 1),
        ("k3", "plain", 1, 1),
        ("k7", None, 1, 0),
        (None, "fragile", 0, 1),
        (None, "plain", 0, 1),
    ]


def test_rows_that_hold_the_code_themselves_are_of_what_it_names_for_them():
    """A scan holds the number of its parcel, and by it finds the parcel's label itself: it is of
    that kind though no row holds the parcel. Where it names another label as well, which of the
    two is its kind only the parcel says."""
    direct = way("direct", SCANS, LABELS, "parcel_id", "parcel_id")
    seen = [*DATA[SCANS.id], ("s8", "k8", None, None)]
    known = labelled(OF_PARCEL, ON_PARCEL, LABELLED, direct)
    spec = asked(SENT_COUNT, SCANNED, dimensions=[PARCEL, KIND])
    found = answered(known, spec, {**STUCK, SCANS.id: seen})
    assert [r for r in found if r[1]] == [
        ("k1", "fragile", 1, 2),
        ("k3", "plain", 1, 1),
        (None, "fragile", 0, 1),
    ]
    before = way("before", SCANS, LABELS, "before", "was_on")
    known = labelled(OF_PARCEL, ON_PARCEL, LABELLED, direct, before)
    found = answered(known, spec, {**STUCK, SCANS.id: seen})
    assert [r for r in found if r[1]] == [("k1", "fragile", 1, 2), ("k3", "plain", 1, 1)]


def led(child: str, parent: str, *pairs: tuple[str, str], group=(), day=None) -> JoinKnowledge:
    """A join from one table to another by columns of each, to the rows of a group of codes, of
    one day of both."""
    return JoinKnowledge(
        id=f"{child}>{parent}", child_table=child, parent_table=parent, pairs=[*pairs],
        cardinality="N:1", inner_safe=False, parent_conditions=[*group], aligned_on=day,
    )  # fmt: skip


IN_GROUP = [("kind", "size")]


@pytest.mark.parametrize(
    ("chain", "goes_by"),
    [
        ([led("a", "b", ("x", "k"))], ["a.x b.k"]),
        # A row left by what it was come to by only passes that on.
        ([led("a", "b", ("x", "k")), led("b", "c", ("k", "m"))], ["a.x c.m"]),
        ([led("a", "b", ("x", "k")), led("b", "c", ("y", "m"))], ["a.x b.k", "b.y c.m"]),
        ([led("a", "b", ("x", "k"), ("y", "l")), led("b", "c", ("l", "m"))], ["a.y c.m"]),
        (
            [led("a", "b", ("x", "k")), led("b", "c", ("k", "m"), ("n", "o"))],
            ["a.x b.k", "b.k c.m b.n c.o"],
        ),
        # Back to itself, or to another row of its table.
        ([led("a", "b", ("x", "k")), led("b", "a", ("k", "x"))], []),
        ([led("a", "b", ("x", "k")), led("b", "a", ("k", "z"))], ["a.x a.z"]),
        (
            [led("p", "a", ("y", "i")), led("a", "b", ("x", "k")), led("b", "a", ("k", "x"))],
            ["p.y a.i"],
        ),
        # A code is one of its group's, which the value alone does not say.
        (
            [led("a", "b", ("x", "k"), group=IN_GROUP), led("b", "c", ("k", "m"))],
            ["a.x b.k kind=size", "b.k c.m"],
        ),
        (
            [led("a", "b", ("x", "k")), led("b", "c", ("k", "m"), group=IN_GROUP)],
            ["a.x c.m kind=size"],
        ),
        # Of the same day there and back, or of whichever is the newest.
        (
            [led("a", "b", ("x", "k"), day=("d", "e")), led("b", "a", ("k", "x"), day=("e", "d"))],
            [],
        ),
        (
            [led("a", "b", ("x", "k")), led("b", "a", ("k", "x"), day=("e", "d"))],
            ["a.x b.k", "b.e a.d b.k a.x"],
        ),
    ],
)
def test_by_which_columns_a_chain_comes_to_a_row(chain, goes_by):
    from core.query.plan.resolve import _hops

    said = [
        " ".join(
            [f"{child}.{ours} {parent}.{theirs}" for ours, theirs in sorted(pairs)]
            + [f"{name}={value}" for name, value in group]
        )
        for child, parent, pairs, group in _hops(chain)
    ]
    assert said == goes_by


def test_a_way_that_goes_on_by_a_relationship_there_is_not_is_none():
    known = labelled(ON_PARCEL, LABELLED)
    kind = by("kind", "labelled", "gone", of=LABELS)
    spec = asked(SENT_COUNT, LABEL_COUNT, dimensions=[PARCEL, kind])
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, spec, today_is=T)
    assert error.value.code == "path.invalid"
    assert differ(known, spec, STUCK).kind == "refused_both"


def test_every_person_is_shown_by_their_code_and_their_grade():
    known = post(SENT, OF_PARCEL, BY_PERSON)
    data = {**DATA, PEOPLE.id: [*DATA[PEOPLE.id], ("p4", "plain", None)]}
    for every in ([True, True], [True, False], [False, True]):
        dims = [{**d, "fill": f} for d, f in zip([SENDER, by("grade", "sent")], every, strict=True)]
        spec = asked(SENT_COUNT, SCANNED, dimensions=dims)
        assert answered(known, spec, data) == [
            *OF_SENDERS[:3],
            ("p4", "plain", 0, 0),
            OF_SENDERS[3],
        ]


def test_rows_that_hold_no_such_code_keep_the_person_they_name_themselves():
    """A call is of no parcel: the person who sent one is, of a call, the one who called."""
    known = post(SENT, CALLED)
    spec = asked(SENT_COUNT, CALL_COUNT, dimensions=[SENDER, by("grade", "sent")])
    assert answered(known, spec, DATA) == [
        ("p1", "gold", 2, 2),
        ("p2", "gold", 2, 1),
        ("p3", "plain", 1, 1),
        (None, None, 1, 0),
    ]


def test_a_code_of_another_person_of_the_parcel_is_not_the_one_the_way_goes_by():
    """By who it is for, and by the grade of who sent it: two people, each of the parcel's."""
    known = post(SENT, FOR, OF_PARCEL, BY_PERSON)
    spec = asked(SENT_COUNT, SCANNED, dimensions=[by("receiver", of=PARCELS), by("grade", "sent")])
    assert answered(known, spec, DATA) == [
        ("p1", "gold", 2, 1),
        ("p1", "plain", 1, 1),
        ("p2", "gold", 2, 2),
        (None, None, 1, 2),
    ]


def test_a_scan_of_two_parcels_holds_neither_s_code():
    known = post(SENT, OF_PARCEL, AFTER, BY_PERSON)
    spec = asked(SENT_COUNT, SCANNED, dimensions=[SENDER, by("grade", "sent")])
    assert refused(known, spec) == ("path.ambiguous", SCANS.id)


def test_a_way_longer_than_the_nearest_is_that_of_the_scans_too():
    """The office of who sent a parcel, not the one that took it in: a scan of the parcel, which
    comes to that one first, is by the sender's too."""
    known = post(SENT, OF_OFFICE, TAKEN_AT, OF_PARCEL)
    senders = asked(SENT_COUNT, SCANNED, dimensions=[by("side", "sent", "of-office", of=OFFICES)])
    assert answered(known, senders, DATA) == [("east", 2, 1), ("west", 3, 3), (None, 1, 2)]
    assert len(told(known, senders)) == 1
    taken = asked(SENT_COUNT, SCANNED, dimensions=[by("side", "taken-at", of=OFFICES)])
    assert answered(known, taken, DATA) == [("east", 1, 2), ("west", 5, 3), (None, 0, 1)]
    assert len(told(known, taken)) == 1


def test_what_is_of_a_parcel_and_of_no_scan_is_by_the_parcel_the_scans_are_of():
    """Calls about a parcel, beside the scans of parcels by who sent the parcel: the way is named
    from the scans, no call is of one, and what is left of it from the parcel is the calls'."""
    about = way("about", CALLS, PARCELS, "call_id", "parcel_id")
    data = {**DATA, CALLS.id: [("k1", "p3", None), ("k4", "p1", None), ("k4", "p1", None)]}
    spec = asked(SCANNED, CALL_COUNT, dimensions=[by("grade", "of-parcel", "sent")])
    for own in ([], [CALLED]):
        known = post(SENT, FOR, OF_PARCEL, about, *own)
        assert answered(known, spec, data) == [("gold", 3, 1), ("plain", 1, 2), (None, 2, 0)]
        assert [way for _, way in told(known, spec)] == [
            "scans · parcel_id → parcels · sender → people"
        ]


def test_scans_of_two_parcels_are_by_whoever_they_name_themselves():
    """A scan that names a parcel and the one before it is of neither's sender: which of them is
    meant no one said. It is by who scanned it, and said to be, or asked where it names no one."""
    spec = asked(SENT_COUNT, SCANNED, dimensions=[by("grade", "sent")])
    known = post(SENT, FOR, OF_PARCEL, AFTER, BY_PERSON)
    assert answered(known, spec, DATA) == [("gold", 4, 3), ("plain", 1, 3), (None, 1, 0)]
    assert told(known, spec) == [
        ("grade", "parcels · sender → people"),
        ("grade", "scans · person_id → people"),
    ]
    assert refused(post(SENT, FOR, OF_PARCEL, AFTER), spec) == ("path.ambiguous", SCANS.id)
    # Named from the scans, it is said of both: the parcels are on that way.
    named = asked(SENT_COUNT, SCANNED, dimensions=[by("grade", "after", "sent")])
    assert answered(post(SENT, FOR, OF_PARCEL, AFTER), named, DATA) == [
        ("gold", 4, 6),
        ("plain", 1, 0),
        (None, 1, 0),
    ]


def test_calls_come_to_a_parcel_by_way_of_their_caller_and_are_by_the_caller():
    """A person's last parcel leads their calls to a parcel: not to be by who sent that one."""
    last = way("last", PEOPLE, PARCELS, "office_id", "parcel_id")
    known = post(SENT, FOR, CALLED, last)
    spec = asked(SENT_COUNT, CALL_COUNT, dimensions=[by("grade", "for")])
    assert answered(known, spec, DATA) == [("gold", 5, 3), ("plain", 0, 1), (None, 1, 0)]
    assert told(known, spec) == [
        ("grade", "parcels · receiver → people"),
        ("grade", "calls · caller → people"),
    ]
    # The people themselves are by their own grade: no relationship is said of it.
    spec = asked(SENT_COUNT, PEOPLE_COUNT, dimensions=[by("grade", "for")])
    assert answered(known, spec, DATA) == [("gold", 5, 2), ("plain", 0, 1), (None, 1, 0)]
    assert told(known, spec) == [("grade", "parcels · receiver → people")]


def test_the_leader_of_who_sent_a_parcel_is_that_of_the_people_beside_them():
    """Each person has a leader, a person too. By the grade of the sender's leader, the people
    counted beside the parcels are by their own leader's, and so are the parcels where the people
    name the way."""
    led = way("led-by", PEOPLE, PEOPLE, "office_id", "person_id")
    people = [("p1", "gold", "p3"), ("p2", "gold", "p1"), ("p3", "plain", None)]
    data = {**DATA, PEOPLE.id: people}
    known = post(SENT, OF_PARCEL, led)
    leaders = [("gold", 2, 1, 1), ("plain", 2, 1, 2), (None, 2, 1, 3)]
    for via in (["sent", "led-by"], ["led-by"], ["of-parcel", "sent", "led-by"]):
        spec = asked(SENT_COUNT, PEOPLE_COUNT, SCANNED, dimensions=[by("grade", *via)])
        assert answered(known, spec, data) == leaders
        assert len(told(known, spec)) == 1


def test_the_rows_a_ratio_is_over_are_counted_too():
    """Scans for each parcel: whose parcel it is was named of the rows it is over."""
    parcels = MetricKnowledge(
        id="mail.parcels.count", name="parcels", label="parcels", table=PARCELS.id,
        aggregation="count", target_column=None, time_column=None,
    )  # fmt: skip
    scans = parcels.model_copy(
        update={"id": "mail.scans.each", "table": SCANS.id, "divide_by": parcels.id}
    )
    each = asked({"metric": scans.id, "label": "each"}, dimensions=[by("grade", "sent")])
    known = post(SENT, FOR, OF_PARCEL, BY_PERSON, metrics=[parcels, scans])
    assert answered(known, each, DATA) == [("gold", 0.75), ("plain", 1.0), (None, 2.0)]
    assert told(known, each) == [("grade", "parcels · sender → people")]
    known = post(SENT, OF_PARCEL, BY_PERSON, metrics=[parcels, scans])
    assert answered(known, each, DATA) == [("gold", 0.75), ("plain", 3.0), (None, 0.0)]
    assert [way for _, way in told(known, each)] == [
        "parcels · sender → people",
        "scans · person_id → people",
    ]


def test_what_a_definition_reads_of_its_own_things_is_said_as_it_is_read():
    """A regular's office is theirs of a parcel they sent too: the office that took it in is no
    way it was read by. Of calls that name no one, it is the office that heard them."""
    held = regular(post(SENT, OF_OFFICE), NAMED, words="a person whose office has 20 desks or more")
    spec = asked(PEOPLE_COUNT, SENT_COUNT, filters=[{"definition": held.id}])
    known = post(SENT, OF_OFFICE, TAKEN_AT)
    spec = written(known, spec, held)
    assert answered(known, spec, DATA) == [(2, 3)]
    assert told(known, spec) == [("offices · desks", "people · office_id → offices")]
    known = post(OF_OFFICE, HEARD_AT)
    spec = spec.model_copy(update={"measures": asked(PEOPLE_COUNT, CALL_COUNT).measures})
    assert answered(known, spec, DATA) == [(2, 3)]
    assert told(known, spec) == [
        ("offices · desks", "people · office_id → offices"),
        ("offices · desks", "calls · office → offices"),
    ]


def test_a_definition_that_says_the_asker_s_scope_too_is_read_of_its_own_things():
    """The gold people are the asker's own, and a regular is one whose office has 20 desks or more:
    of the parcels, those that p1 sent. By the office each was taken in at they would be k2, k3 and
    k6."""
    known = post(SENT, OF_OFFICE, TAKEN_AT, terms=[ours((PEOPLE, "grade", "gold"))])
    held = regular(known, GOLD, NAMED)
    spec = asked(PEOPLE_COUNT, SENT_COUNT, filters=[{"definition": held.id}], defaulted=["ours"])
    assert answered(known, written(known, spec, held), DATA) == [(1, 2)]


def test_a_scope_that_rows_hold_on_a_column_of_their_own_is_read_by_no_relationship():
    """What is the asker's own is the parcels gold people sent and the calls the big office heard:
    a call is asked nothing of its caller, and nothing is said of one."""
    both = ours((PEOPLE, "grade", "gold"), (CALLS, "office", "big"))
    known = post(SENT, CALLED, terms=[both])
    gold = {"table": PEOPLE.id, "column": "grade", "op": "=", "value": "gold", "via": ["sent"]}
    big = {"table": CALLS.id, "column": "office", "op": "=", "value": "big"}
    spec = asked(SENT_COUNT, CALL_COUNT, filters=[gold, big], defaulted=["ours"])
    planned = compile_plan(known, spec, today_is=T)
    rows, _ = answer_rows(planned, _ran(loaded(known, DATA), planned.sql))
    assert [tuple(r) for r in rows] == [(4, 3)]
    assert told(known, spec) == [("people · grade", "parcels · sender → people")]
    # Asked by the question itself it is of the calls as well, by who called.
    spec = asked(SENT_COUNT, CALL_COUNT, filters=[gold])
    assert answered(known, spec, DATA) == [(4, 3)]
    assert [way for _, way in told(known, spec)] == [
        "parcels · sender → people",
        "calls · caller → people",
    ]


def test_what_several_relationships_that_are_one_are_read_by_is_said_once():
    """Both of a scan's parcels were measured to be one (join.same_rows): the note that says so
    says which was followed, and no other is said beside the parcels'."""
    joins = [SENT, FOR, OF_PARCEL, AFTER]
    one = SameRows(
        table=SCANS.id,
        other_table=PARCELS.id,
        paths=[["of-parcel"], ["after"]],
        read=[reads((OF_PARCEL,)), reads((AFTER,))],
        rows=6,
        met=6,
    )
    data = {**DATA, SCANS.id: [(s, p, p, who) for s, p, _, who in SEEN]}
    known = post(*joins, same_rows=[one])
    spec = asked(SENT_COUNT, SCANNED, dimensions=[by("grade", "sent")])
    assert answered(known, spec, data) == OF_BOTH["sent"]
    assert told(known, spec) == [("grade", "parcels · sender → people")]
    # Where the parcels' one way is named, the scans' own one is two of them.
    two = [BY_PERSON, way("seen-by", SCANS, PEOPLE, "before", "person_id")]
    alike = one.model_copy(
        update={
            "other_table": PEOPLE.id,
            "paths": [["by-person"], ["seen-by"]],
            "read": [reads((j,)) for j in two],
        }
    )
    data = {**DATA, SCANS.id: [(s, p, who, who) for s, p, _, who in SEEN]}
    known = post(SENT, OF_PARCEL, *two, same_rows=[alike])
    assert answered(known, spec, data) == [("gold", 4, 3), ("plain", 1, 3), (None, 1, 0)]
    assert told(known, spec) == [("grade", "parcels · sender → people")]
