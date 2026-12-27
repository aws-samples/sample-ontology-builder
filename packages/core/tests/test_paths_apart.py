"""A column read by no named relationship, of a table the same rows are read to by a named one, is
read by the nearest: other rows (query/paths_apart.py). Its writer is told so once, before it runs,
and writes which it means; what it writes then is what is computed."""

import sys
from pathlib import Path as FilePath

import pytest

from core.knowledge.model import MetricKnowledge, SameRows
from core.query.path import Path
from core.query.paths_apart import Apart, paths_apart
from core.query.plan.same_rows import reads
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


def apart(known=KNOWN, **fields) -> list[Apart]:
    return paths_apart(known, QuerySpec.model_validate(trips(**fields)))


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


def test_one_relationship_and_one_of_several_as_near_are_none():
    """Where both reach one row from every row, or the compiler asks which."""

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
    second = DRIVER.model_copy(update={"id": "guide", "pairs": [("car", "id")]})
    two = KNOWN.model_copy(update={"joins": [*KNOWN.joins, second]})
    assert apart(two) == []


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
