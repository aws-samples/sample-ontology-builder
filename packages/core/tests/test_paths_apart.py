"""A column read by no named relationship, of a table the same rows are read to by a named one, is
read by the nearest: other rows (query/paths_apart.py). Its writer is told so once, before it runs,
and writes which it means; what it writes then is what is computed. The one named may be in the
answer a follow-up edits."""

import sys
from dataclasses import replace
from pathlib import Path as FilePath

import pytest

from core.knowledge.model import Concept, ConceptBinding, MetricKnowledge, SameRows
from core.query.path import Path
from core.query.paths_apart import Apart, paths_apart
from core.query.plan.same_rows import reads
from core.query.previous_answer import PreviousAnswer, following
from core.query.spec import (
    ColumnRef,
    ConditionTree,
    Dimension,
    Membership,
    MembershipBridge,
    Narrowed,
    OneRow,
    QuerySpec,
)
from core.query.spec_edit import SpecEdit

sys.path.insert(0, str(FilePath(__file__).parent))
from test_left_empty_told import Reviews, Writes, by_spec, codes
from test_query_semantics import column, join, on_duck, snapshot, table

# Trips of cars, each car its owner's, each trip driven by someone.
PEOPLE = table(
    "ride.people",
    [
        column("id", "string", "identifier", label="Person"),
        column("name", "string", "attribute", label="Name"),
        column("joined", "date", "time", label="Joined"),
        column("left_on", "date", "time", label="Left"),
    ],
    role="dimension", key_columns=["id"], key_verified=True, label="People",
)  # fmt: skip
CARS = table(
    "ride.cars",
    [
        column("id", "string", "identifier", label="Car"),
        column("owner", "string", "identifier", label="Owner"),
        column("kind", "string", "attribute", label="Kind"),
    ],
    role="dimension", key_columns=["id"], key_verified=True, label="Cars",
)  # fmt: skip
TRIPS = table(
    "ride.trips",
    [
        column("id", "string", "identifier", label="Trip"),
        column("driver", "string", "identifier", label="Driver"),
        column("car", "string", "identifier", label="Car"),
        column("day", "date", "time", label="Day"),
        column("miles", "bigint", "measure", label="Miles"),
    ],
    key_columns=["id"], key_verified=True, label="Trips",
)  # fmt: skip


def named(ident, child, parent, *pairs):
    return join(child.id, parent.id, *pairs).model_copy(update={"id": ident, "coverage": 1.0})


DRIVER = named("driver", TRIPS, PEOPLE, ("driver", "id"))
CAR = named("car", TRIPS, CARS, ("car", "id"))
OWNER = named("owner", CARS, PEOPLE, ("owner", "id"))
KNOWN = snapshot([PEOPLE, CARS, TRIPS], [DRIVER, CAR, OWNER])
ROWS = {
    PEOPLE.id: [
        ("p1", "Ann", "2026-01-05", None),
        ("p2", "Bo", "2026-05-01", None),
        ("p3", "Cy", "2026-02-01", None),
    ],
    CARS.id: [("c1", "p1", "van"), ("c2", "p2", "bus")],
    TRIPS.id: [
        ("t1", "p2", "c1", "2026-06-01", 5),
        ("t2", "p1", "c1", "2026-06-01", 7),
        ("t3", "p3", "c2", "2026-06-02", 9),
        ("t4", "p1", "c2", "2026-06-03", 4),
    ],
}
ASKED = "How many trips did the cars of each owner make, of owners who joined before 2026-03-01?"
BY_OWNER, BY_DRIVER = ["car", "owner"], ["driver"]
COUNT = {"table": TRIPS.id, "aggregation": "count", "label": "Trips"}


def person(name, *via, **more):
    return {"table": PEOPLE.id, "column": name, "via": [*via], **more}


def early(*via):
    return person("joined", *via, op="<", value="2026-03-01")


def trips(*via, **fields) -> dict:
    """The trips of each car's owner, of those who joined before March: the day read by `via`."""
    owner = person("name", *BY_OWNER, label="Owner")
    given = {"answerable": True, "measures": [COUNT], "dimensions": [owner]}
    return given | {"filters": [early(*via)]} | fields


def asked(engine, **options):
    return by_spec(engine, known=KNOWN, run=on_duck(KNOWN, ROWS), asked=ASKED, **options)


def test_the_writer_is_told_how_each_is_read_and_the_relationship_it_means_is_computed():
    engine = Writes(trips(), trips(*BY_OWNER))
    found = asked(engine)
    assert (found.status, found.engine, found.rows) == ("answered", "queryspec", [["Ann", "2"]])
    [told] = engine.told
    # Each by its columns, its path and what that path is.
    assert "ride.people.joined(Joined)" in told and "ride.people.name(Name)" in told
    assert '["driver"](Trips · Driver → People)' in told
    assert '["car", "owner"](Trips · Car → Cars · Owner → People)' in told
    assert codes(found) == ["answer.retried_sent_back"]


@pytest.mark.parametrize("again", [trips(*BY_DRIVER), trips()], ids=["said", "left as it was"])
def test_it_is_told_once_and_what_it_writes_then_stands(again):
    engine = Writes(trips(), again)
    found = asked(engine)
    assert found.status == "answered" and len(engine.asked) == 2
    assert sorted(found.rows) == [["Ann", "1"], ["Bo", "2"]]


def test_whichever_reading_says_it_is_told_and_takes_no_other_check_s_turn():
    unread = trips(measures=[COUNT | {"table": TRIPS.id, "aggregation": "sum", "column": "tolls"}])
    unread["dimensions"], unread["filters"] = [], []  # a column no table has: told so
    engine = Writes(unread, trips(), trips(*BY_OWNER))
    found = asked(engine)
    assert (found.status, found.rows, len(engine.asked)) == ("answered", [["Ann", "2"]], 3)


def test_the_relationship_chosen_is_kept_as_it_is_mended():
    """Told of the day, its writer takes the owner for the driver: another question."""
    by_driver = trips() | {"dimensions": [person("name", *BY_DRIVER, label="Owner")]}
    engine = Writes(trips(), by_driver)
    found = asked(engine, later=[Path("direct", lambda *_: pytest.fail("no path is told which"))])
    assert (found.status, found.rows) == ("not_answerable", [])
    assert found.refusal.code == "spec.relationship_unkept"
    assert [fell.code for fell in found.fallthrough] == ["path.unsaid"]


def apart(known=KNOWN, before=None, **fields) -> list[Apart]:
    edited = QuerySpec.model_validate(trips(**before)) if before is not None else None
    return paths_apart(known, QuerySpec.model_validate(trips(**fields)), edited)


ONE = Apart(PEOPLE.id, ("joined",), ("driver",), ("name",), ("car", "owner"))
MILES = {"table": TRIPS.id, "aggregation": "sum", "column": "miles", "label": "Miles"}
OF_CARS = {"table": CARS.id, "aggregation": "count", "label": "Cars"}
OWNED = person("name", *BY_OWNER, label="Owner")
AMONG_EARLY = {"table": PEOPLE.id, "filters": [early()]}
AFTER_JOINED = {
    "column": {"table": TRIPS.id, "column": "day"},
    "anchor": person("joined"),
    "anchor_filters": [early()],
    "start_days": 0,
    "end_days": 30,
}
GROUPED = Dimension(
    table=PEOPLE.id, column="joined", label="Group",
    membership=Membership(
        version=1, entity=ColumnRef(table=TRIPS.id, column="driver"),
        bridge=MembershipBridge(table=CARS.id, entity_join="owner", category_join="owner"),
        time_basis="current", null_policy="keep",
    ),
)  # fmt: skip


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"measures": [COUNT, MILES]},
        # In a condition of a figure, of a class of it, or within a tree; of a list of records.
        {"filters": [], "measures": [COUNT | {"filters": [early()]}]},
        {"filters": [{"any_of": [early(), {"none_of": [early()]}]}]},
        {
            "filters": [],
            "measures": [
                COUNT,
                {
                    "table": TRIPS.id,
                    "aggregation": "sum",
                    "label": "Early",
                    "expression": {
                        "case": {
                            "branches": [{"when": early(), "then": {"number": 1}}],
                            "otherwise": {"number": 0},
                        }
                    },
                },
            ],
        },
        # A column whose values are read as numbers.
        {
            "filters": [],
            "measures": [
                {
                    "table": TRIPS.id,
                    "aggregation": "sum",
                    "label": "Points",
                    "expression": {
                        "mapped": {
                            "table": PEOPLE.id,
                            "column": "joined",
                            "numbers": [{"value": "2026-01-05", "number": 1}],
                        }
                    },
                }
            ],
        },
        {"measures": [], "records_from": {"table": TRIPS.id}},
        # The days the question is of.
        {
            "filters": [],
            "period": {
                "start": "2026-01-01",
                "end": "2026-02-28",
                "column": {"table": PEOPLE.id, "column": "joined"},
            },
        },
        # Of the rows an inner question counts.
        {
            "dimensions": [],
            "filters": [],
            "measures": [{"table": "over", "aggregation": "avg", "column": "m0", "label": "Mean"}],
            "over": {"measures": [COUNT], "dimensions": [OWNED], "filters": [early()]},
        },
        # The figures of another table read the owner by their own relationship.
        {"measures": [COUNT, OF_CARS]},
    ],
)
def test_a_column_on_the_nearest_relationship_beside_a_named_one_is_found(fields):
    assert set(apart(**fields)) == {ONE}


def test_each_column_and_what_is_beside_it_is_said_once():
    left = person("left_on", op="is null")
    [found] = apart(filters=[early(), left, early()], dimensions=[OWNED, OWNED | {"label": "x"}])
    assert (found.unsaid, found.said) == (("joined", "left_on"), ("name",))


@pytest.mark.parametrize(
    "fields",
    [
        # Each said; none said; two roles of one column, told apart by what is said of one.
        {"filters": [early(*BY_OWNER)]},
        {"filters": [early(*BY_DRIVER)]},
        {"dimensions": [person("name", label="Driver")]},
        {"dimensions": [OWNED, person("name", label="Driver")]},
        # The nearest one named: the column with none is read by it too.
        {"dimensions": [person("name", *BY_DRIVER, label="Driver")]},
        # Another table's column.
        {"filters": [{"table": CARS.id, "column": "kind", "op": "=", "value": "van"}]},
        # Rows of their own: those of a condition of rows, a window's, the ends of a span of
        # time, the one kept of each; of the question, of a figure or of a breakdown.
        {"filters": [], "rows_in": [AMONG_EARLY]},
        {"filters": [], "windows": [AFTER_JOINED]},
        {"filters": [], "measures": [COUNT | {"rows_in": [AMONG_EARLY]}]},
        {"filters": [], "measures": [COUNT | {"window": AFTER_JOINED}]},
        {
            "filters": [],
            "measures": [
                {
                    "table": TRIPS.id,
                    "aggregation": "avg",
                    "label": "Days",
                    "between": {
                        "start": {
                            "table": PEOPLE.id,
                            "column": "joined",
                            "pick": "earliest",
                            "filters": [early()],
                        },
                        "end": {"table": TRIPS.id, "column": "day"},
                    },
                }
            ],
        },
        {
            "filters": [],
            "dimensions": [OWNED, {"table": TRIPS.id, "label": "Early", "rows_in": AMONG_EARLY}],
        },
        {
            "filters": [
                ConditionTree(
                    one_row=OneRow(
                        table=PEOPLE.id,
                        each=["name"],
                        by="joined",
                        among=[ConditionTree.model_validate({"all_of": [early()]})],
                    )
                )
            ]
        },
        # The categories of each one's memberships, reached by their bridge.
        {"filters": [], "dimensions": [OWNED, GROUPED]},
        # A path from other rows than the figures count: the compiler's to refuse.
        {"measures": [OF_CARS]},
        {"measures": [], "records_from": {"table": CARS.id}},
        # A figure's own condition is of its own rows alone.
        {
            "filters": [],
            "dimensions": [],
            "measures": [
                COUNT | {"filters": [person("name", *BY_OWNER, op="=", value="Ann")]},
                OF_CARS | {"filters": [early()]},
            ],
        },
    ],
)
def test_what_is_said_or_read_from_other_rows_is_not(fields):
    assert apart(**fields) == []


def test_a_metric_is_read_from_its_own_table_and_a_table_by_its_other_names():
    counted = MetricKnowledge(
        id="ride.trips.n", name="n", label="Trips", table=TRIPS.id, aggregation="count",
        target_column=None, time_column=None, synonyms=[],
    )  # fmt: skip
    known = KNOWN.model_copy(update={"metrics": [counted], "table_aliases": {"people": PEOPLE.id}})
    of_metric = {"measures": [{"metric": counted.id, "table": CARS.id, "label": "Trips"}]}
    assert apart(known, **of_metric) == [ONE]
    assert apart(known, filters=[early() | {"table": "people"}]) == [ONE]


def test_what_a_definition_placed_reads_is_no_one_else_s_to_say_and_others_are_read_beside_it():
    """Its owner said how it is read, and the writer, who named it, writes no path there. Beside
    the one it names, a column of the writer's own on the nearest is told of all the same."""
    tag = "early@1a2b"

    def within(*via):
        tree = ConditionTree.model_validate({"all_of": [early(*via)], "held": tag})
        case = {"branches": [{"when": early(*via), "then": {"number": 1}}]}
        made = {"table": TRIPS.id, "aggregation": "sum", "label": "Early"}
        kinds = {"branches": [{"when": early(*via), "label": "early"}], "otherwise": "late"}
        counted = COUNT | {"filters": [early(*via)]}
        yield {"filters": [tree]}
        yield {"measures": [COUNT, made | {"expression": {"case": case, "held": tag}}]}
        yield {"measures": [counted | {"held": tag}]}
        yield {"measures": [counted | {"narrowed": Narrowed(tag=tag)}]}
        yield {"by": {"table": TRIPS.id, "label": "Kind", "labels": kinds, "held": tag}}

    def read(breakdown, given):
        dimensions = [breakdown, *([given.pop("by")] if "by" in given else [])]
        return apart(**{"filters": [], "dimensions": dimensions} | given)

    for given in within():
        assert read(OWNED, given) == []
    on_the_nearest = person("name", label="Owner")
    beside = Apart(PEOPLE.id, ("name",), ("driver",), ("joined",), ("car", "owner"))
    for given in within(*BY_OWNER):
        assert read(on_the_nearest, given) == [beside]
    # The query of each thing a definition is, and the same one the writer's.
    counted = COUNT | {"filters": [early()]}
    inner = {"measures": [counted], "dimensions": [OWNED], "filters": [early()]}
    mean = {"table": "over", "aggregation": "avg", "column": "m0", "label": "Mean"}
    outer = {"filters": [], "dimensions": [], "measures": [mean]}
    assert apart(**outer, over=inner) == [ONE]
    assert apart(**outer, over=inner | {"narrowed": Narrowed(tag=tag)}) == []


def test_two_ways_to_one_row_are_one_relationship():

    def fact(*chains):
        return SameRows(
            table=TRIPS.id, other_table=PEOPLE.id, paths=[[j.id for j in c] for c in chains],
            read=[reads(c) for c in chains], rows=60, met=60,
        )  # fmt: skip

    alike = fact([DRIVER], [CAR, OWNER])
    assert apart(KNOWN.model_copy(update={"same_rows": [alike]})) == []
    # Of two longer ways that reach one row, neither known to be the nearest's.
    guide = named("guide", CARS, PEOPLE, ("kind", "id"))
    known = {"joins": [*KNOWN.joins, guide], "same_rows": [fact([CAR, OWNER], [CAR, guide])]}
    assert apart(KNOWN.model_copy(update=known)) == [ONE]


# Each trip's guide, as near as its driver: the compiler asks which.
GUIDE = DRIVER.model_copy(update={"id": "guide", "pairs": [("car", "id")]})
GUIDED = KNOWN.model_copy(update={"joins": [*KNOWN.joins, GUIDE]})
BY_GUIDE = ["guide"]
HELD_EARLY = {"all_of": [early(*BY_DRIVER)], "held": "early@1a2b"}


@pytest.mark.parametrize(
    ("fields", "told"),
    [
        ({}, replace(ONE, nearest=())),
        # One of the two, named once or again.
        (
            {"dimensions": [person("name", *BY_DRIVER, label=label) for label in ("Name", "Too")]},
            replace(ONE, nearest=(), named=("driver",)),
        ),
        # A definition's, beside the writer's own.
        (
            {"dimensions": [person("name", label="Name")], "filters": [HELD_EARLY]},
            Apart(PEOPLE.id, ("name",), (), ("joined",), ("driver",)),
        ),
        # Of one figure alone, beside another table's that is not held to it, or is to a column
        # of its own of that name.
        (
            {"filters": [], "measures": [COUNT | {"filters": [early()]}, OF_CARS]},
            replace(ONE, nearest=()),
        ),
        (
            {
                "filters": [],
                "measures": [
                    COUNT | {"filters": [person("id", op="is not null")]},
                    OF_CARS
                    | {"filters": [{"table": CARS.id, "column": "id", "op": "is not null"}]},
                ],
            },
            replace(ONE, nearest=(), unsaid=("id",)),
        ),
    ],
)
def test_the_one_named_beside_several_as_near_is_told(fields, told):
    assert apart(GUIDED, **fields) == [told]


@pytest.mark.parametrize(
    "fields",
    [
        # None named, two named, and one column read both ways.
        {"dimensions": [person("name", label="Name")]},
        {"dimensions": [person("name", *way, label=way[0]) for way in (BY_DRIVER, BY_GUIDE)]},
        {"dimensions": [OWNED, person("left_on", *BY_GUIDE, label="Left")]},
        {"dimensions": [OWNED, person("name", label="Name")], "filters": []},
        # The cars of those who joined early too: the plan may know whose by a code of each.
        {"measures": [COUNT, OF_CARS]},
        # What a definition reads is its owner's to say.
        {"filters": [{"all_of": [early()], "held": "early@1a2b"}]},
    ],
)
def test_which_of_several_is_meant_is_asked_where_the_question_does_not_say_one(fields):
    assert apart(GUIDED, **fields) == []


def test_one_each_counted_table_names_by_its_own_code_is_read_so_with_nothing_told():
    """The trips each drove who joined early, beside the cars each has: whose is no question, a
    trip's by its driver's code and a car's by its owner's, though the path is said once alone."""
    bound = [
        ConceptBinding(table=PEOPLE.id, columns=["id"], identity=True),
        ConceptBinding(table=TRIPS.id, columns=["driver"]),
        ConceptBinding(table=CARS.id, columns=["owner"]),
    ]
    person_ = Concept(name="person", label="Person", bindings=bound)
    known = GUIDED.model_copy(update={"concepts": [person_]})
    both = [COUNT | {"filters": [early(*BY_DRIVER)]}, OF_CARS]
    each = trips(dimensions=[person("id", label="Person")], filters=[], measures=both)
    engine = Writes(each)
    found = by_spec(engine, known=known, run=on_duck(known, ROWS), asked="Trips and cars of each?")
    assert (found.status, len(engine.asked)) == ("answered", 1)
    assert sorted(found.rows) == [["p1", "2", "1"], ["p2", "0", "1"], ["p3", "1", "0"]]


def test_a_follow_up_that_names_another_of_them_is_told_of_that_one():
    of_guides = {"dimensions": [person("name", *BY_GUIDE, label="Guide")]}
    before = {"dimensions": [person("name", *BY_DRIVER, label="Driver")], "filters": []}
    [told] = apart(GUIDED, before=before, **of_guides)
    assert (told.named, told.before) == (("guide",), False)
    # And of the answer it edits where it reads by the same one.
    [told] = apart(GUIDED, before=before, **before | {"filters": [early()]})
    assert (told.named, told.before) == (("driver",), True)


BY_NAME = {"filters": []}  # the trips of each car's owner
DAYS = {"dimensions": [person("joined", label="Day")], "filters": []}
OF_KIND = {"table": CARS.id, "column": "kind", "via": ["car"], "label": "Kind"}
SAID_BEFORE = replace(ONE, before=True)


def test_one_a_follow_up_puts_in_the_place_of_what_its_answer_read_by_a_named_one_is_told_too():
    """By the day each joined, in the place of the owner's name: the nearest is the driver's."""
    owners_days = DAYS | {"dimensions": [person("joined", *BY_OWNER, label="Day")]}
    before = asked(Writes(trips(**BY_NAME)))
    shown = PreviousAnswer(question="", engine="queryspec", sql=before.sql, spec=before.spec)
    engine = Writes(trips(**DAYS), trips(**owners_days), edit=SpecEdit(edits_previous=True))
    with following(shown):
        found = asked(engine)
    assert (found.status, len(engine.asked)) == ("answered", 2)
    assert found.rows == [["2026-01-05", "2"], ["2026-05-01", "2"]]
    [told] = engine.told
    assert '가장 가까운 관계 ["driver"](Trips · Driver → People)로 읽힙니다' in told
    assert "이 질문이 고치는 앞 답은 같은 표의 ride.people.name(Name)은 via" in told
    assert apart(before=BY_NAME, **DAYS) == [SAID_BEFORE]


@pytest.mark.parametrize(
    "fields",
    [
        {"filters": [], "dimensions": [], "measures": [COUNT | {"filters": [early()]}]},
        {"measures": [], "dimensions": [], "records_from": {"table": TRIPS.id}},
        # Another figure of the same rows beside it, and one of rows elsewhere.
        DAYS | {"measures": [COUNT, MILES, OF_CARS]},
        # Of what an inner question counts.
        {
            "dimensions": [],
            "filters": [],
            "measures": [{"table": "over", "aggregation": "avg", "column": "m0", "label": "Mean"}],
            "over": {"measures": [COUNT], "dimensions": [person("joined", label="Day")]},
        },
    ],
)
def test_wherever_a_follow_up_reads_that_table_it_is_told(fields):
    assert set(apart(before=BY_NAME, **fields)) == {SAID_BEFORE}


def test_a_follow_up_is_told_of_the_one_beside_it_first_and_of_each_once():
    assert apart(before=BY_NAME) == [ONE]


def test_a_follow_up_is_told_of_no_relationship_where_there_is_none_to_go_by():
    """The compiler says that no relationship reaches that table: none is offered in its place."""
    many = [j.model_copy(update={"cardinality": "N:M"}) for j in (CAR, OWNER)]
    assert apart(KNOWN.model_copy(update={"joins": many}), before=BY_NAME, **DAYS) == []


@pytest.mark.parametrize(
    ("before", "fields"),
    [
        # Before: by none, by the nearest, by two; of other rows, or of another table.
        ({"dimensions": [person("name", label="Driver")], "filters": []}, DAYS),
        ({"dimensions": [person("name", *BY_DRIVER, label="Driver")], "filters": []}, DAYS),
        ({"dimensions": [OWNED, person("name", *BY_DRIVER, label="Driver")], "filters": []}, DAYS),
        ({"dimensions": [person("name", *BY_DRIVER, label="Driver"), OWNED], "filters": []}, DAYS),
        ({"dimensions": [OWNED, person("name", label="Driver")], "filters": []}, DAYS),
        ({"measures": [OF_CARS], "dimensions": [OWNED | {"via": ["owner"]}], "filters": []}, DAYS),
        ({"dimensions": [OF_KIND], "filters": []}, DAYS),
        # Here: each said; the same column both ways, two roles; another named for the table.
        (BY_NAME, {"filters": [early(*BY_OWNER)]}),
        (BY_NAME, {"dimensions": [OWNED, person("name", label="Driver")], "filters": []}),
        (BY_NAME, {"dimensions": [person("name", *BY_DRIVER, label="Driver")]}),
        # What a definition placed reads is as it was told.
        (
            BY_NAME,
            {"dimensions": [], "filters": [{"all_of": [early()], "held": "early@1a2b"}]},
        ),
    ],
)
def test_what_a_follow_up_or_its_answer_said_otherwise_or_not_at_all_is_not_told(before, fields):
    assert apart(before=before, **fields) == []


STAFF = table(
    "firm.staff",
    [
        column("id", "string", "identifier", label="Person"),
        column("boss", "string", "identifier", label="Boss"),
        column("name", "string", "attribute", label="Name"),
        column("grade", "string", "code", label="Grade", values=["A", "B"]),
    ],
    key_columns=["id"], key_verified=True, label="Staff",
)  # fmt: skip
BOSS = named("boss", STAFF, STAFF, ("boss", "id"))


@pytest.mark.parametrize(
    "question",
    [
        "등급 A 직원 수를 상사의 이름별로 보여줘",
        "How many grade A staff are there, by their boss's name?",
        "等級Aの職員数を上司の名前別に教えて",
    ],
)
def test_a_row_s_own_column_is_read_by_no_relationship_beside_another_row_of_its_table(question):
    """Staff of one grade by their boss's name: the grade is each one's own. Taken for one the
    writer named no relationship for, it was told of a relationship there is none of, and the
    question failed."""
    known = snapshot([STAFF], [BOSS])
    rows = {STAFF.id: [("1", None, "Ann", "A"), ("2", "1", "Bo", "A"), ("3", "1", "Cy", "B")]}
    spec = {
        "answerable": True,
        "measures": [{"table": STAFF.id, "aggregation": "count", "label": "Staff"}],
        "dimensions": [{"table": STAFF.id, "column": "name", "via": ["boss"], "label": "Boss"}],
        "filters": [{"table": STAFF.id, "column": "grade", "op": "=", "value": "A"}],
    }
    engine = Writes(spec)
    found = by_spec(engine, known=known, run=on_duck(known, rows), asked=question)
    assert (found.status, len(engine.asked)) == ("answered", 1)
    assert found.rows[0] == ["Ann", "1"] and [row[1] for row in found.rows] == ["1", "1"]
    # Nor after an answer that read the boss's.
    own = QuerySpec.model_validate(spec | {"dimensions": []})
    assert paths_apart(known, own, QuerySpec.model_validate(spec | {"filters": []})) == []


def test_a_doubt_of_it_after_that_is_mended_too():
    engine = Writes(trips(), trips(), trips(*BY_OWNER))
    found = asked(engine, client=Reviews(False, True), check=True)
    assert (found.status, found.engine, found.rows) == ("answered", "queryspec", [["Ann", "2"]])
    assert codes(found) == ["answer.retried_doubted"]


def test_the_relationship_to_keep_is_told_where_one_is_chosen_and_no_other_time():
    """Doubted, a reading over the one way there is keeps none: it may be written anew."""
    kept = "고른 관계(via)와 세는 대상은 그대로 두고"
    for via, told in ((BY_OWNER, True), (BY_DRIVER, False)):
        by = {"dimensions": [person("name", *via, label="Name")]}
        engine = Writes(trips(*via, **by), trips(*via, **by, filters=[]))
        found = asked(engine, client=Reviews(False, True), check=True)
        assert (found.status, len(engine.asked)) == ("answered", 2)
        assert ("Not that." in engine.told[0], kept in engine.told[0]) == (True, told)
