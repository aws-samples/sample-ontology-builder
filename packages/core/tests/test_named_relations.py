"""A question that names one of several relations to a table reads by it what it says of that
table and names none for (query/named_relations.py), where each has reached one row so far."""

import sys
from collections import Counter
from pathlib import Path

import pytest

from core.knowledge.model import Concept, ConceptBinding, SameRows
from core.query.named_relations import ways_beside
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.same_rows import reads
from core.query.route_rules import routed
from core.query.spec import (
    ColumnRef,
    ColumnsCompared,
    Condition,
    ConditionTree,
    Dimension,
    Expression,
    InnerQuery,
    Measure,
    QuerySpec,
    RecordSource,
    RowsIn,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, join, snapshot, table
from test_route_rules import (
    BY_COPY,
    BY_THE_STAFF,
    CITY,
    COPIES,
    COPYS,
    COUNT,
    ONE_STORE,
    ONLINE,
    STAFFS,
    TO_STAFF,
    TO_STORE,
    TWO_THINGS,
    by_the_store,
    rented,
    ruled,
)

# Each rental's store by the copy and by the staff (rented), with its channel.
STORES = [(i % 40, i % 40, i % 2) for i in range(400)] + [(2, 1, i % 5 == 0) for i in range(50)]
# The two relations a question may name to the store: the rental's, the column of the store's id
# on its way, which of STORES it is, and a store the later rentals are of by it.
WAYS = {
    "the copy's": (BY_COPY, "dw.inventory", 0, 2),
    "the staff's": (TO_STORE, "dw.staff", 1, 1),
}


def city(store):
    return f"city {store % 5}"


def store_is(n, *via, table="dw.store"):
    return Condition(table=table, column="store_id", op="=", value=str(n), via=list(via))


def city_is(name, *via):
    return Condition(table="dw.store", column="city", op="=", value=name, via=list(via))


def by_city(*via):
    return CITY.model_copy(update={"via": list(via)})


def asked(dimensions=(), filters=(), **more):
    said = {"measures": [COUNT], "dimensions": [*dimensions], "filters": [*filters]} | more
    return QuerySpec(answerable=True, limit=1000, **said)


# What is asked by one relation named, `way`, and the same table of none, of a store `n`: which
# stores are kept, and what they are counted by.
BESIDE = {
    "a store's, by store": lambda way, n: (
        [by_the_store()], [store_is(n, *way)], lambda s: s == n, lambda s: s,
    ),
    "by a store named, of one": lambda way, n: (
        [by_the_store(*way)], [store_is(n)], lambda s: s == n, lambda s: s,
    ),
    "a store's, by city": lambda way, n: (
        [by_city()], [store_is(n, *way)], lambda s: s == n, city,
    ),
    "a store's, of its city": lambda way, n: (
        [], [store_is(n, *way), city_is(city(n))], lambda s: s == n, None,
    ),
    "a city's, by city": lambda way, n: (
        [by_city()], [city_is(city(n), *way)], lambda s: city(s) == city(n), city,
    ),
    "a city's, by store": lambda way, n: (
        [by_the_store()], [city_is(city(n), *way)], lambda s: city(s) == city(n), lambda s: s,
    ),
    "a city's, of two stores": lambda way, n: (
        [],
        [
            city_is(city(n), *way),
            Condition(table="dw.store", column="store_id", op="in", value=["1", "2"]),
        ],
        lambda s: s == n,
        None,
    ),
    "a store's or a city's": lambda way, n: (
        [], [ConditionTree(any_of=[store_is(n, *way), city_is("city 4")])],
        lambda s: s == n or city(s) == "city 4", None,
    ),
}  # fmt: skip
# What a document says a rental's store is, if any does.
RULES = [None, *({**COPYS, "table": "dw.store", "via": way} for way in (TO_STORE, BY_COPY))]


def counted(stores, keep, by):
    kept = [s for s in stores if keep(s)]
    return sorted(Counter(map(by, kept)).items()) if by else [(len(kept),)]


def answered(known, spec):
    _, _, tables = rented()
    spec, _ = routed(known, spec)
    return sorted(_ran(tables, compile_plan(known, spec).sql))


@pytest.mark.parametrize("named", WAYS)
@pytest.mark.parametrize("beside", BESIDE)
def test_what_names_no_relation_beside_one_named_is_read_by_it(beside, named):
    """2026-12-25: "the rentals of the copy's store 2, by store" said 50 of store 1 and 10 of store
    2, where a document says a rental's store is the staff's; and with no document at all, where
    the one named was not the one the plan follows for them."""
    told, parted, _ = rented()
    way, _, side, n = WAYS[named]
    dimensions, filters, keep, by = BESIDE[beside](way, n)
    of_all = [s[side] for s in STORES]
    of_online = [s[side] for s in STORES if s[2]]
    online = Condition(**ONLINE)
    for read in RULES:
        for some, more, stores in (([], [], of_all), ([ONLINE], [online], of_online)):
            known = ruled(told, *([read] if read else []), conditions=some)
            spec = asked(dimensions, [*filters, *more])
            assert answered(known, spec) == counted(stores, keep, by), (read, some)
            # Once an analysis finds them two, which is meant is asked.
            known = ruled(parted, *([read] if read else []), conditions=some)
            with pytest.raises(PlanRefusal, match=r"path\.ambiguous"):
                answered(known, spec)


def of_store(n, *via):
    return COUNT.model_copy(update={"label": f"{n} {len(via)}", "filters": [store_is(n, *via)]})


def by_both(of):
    """The rentals counted by the staff's store and by the copy's."""
    pairs = Counter((of(staffs), of(copys)) for copys, staffs, _ in STORES)
    return sorted((*pair, n) for pair, n in pairs.items())


UNLIKE = ColumnsCompared(
    column=ColumnRef(table="dw.store", column="store_id", via=BY_COPY),
    op="!=",
    other=ColumnRef(table="dw.store", column="store_id"),
)
# Two things of the store, one by the copy named and one by none: the answer where a document
# says a rental's store is the staff's.
TOLD_APART = {
    "by each": (asked([by_the_store(), by_the_store(*BY_COPY)]), by_both(lambda store: store)),
    "by the city of each": (asked([by_city(), by_city(*BY_COPY)]), by_both(city)),
    "by one, and by the column that holds the other": (
        asked([by_the_store(), Dimension(table="dw.inventory", column="store_id", label="사본")]),
        by_both(lambda store: store),
    ),
    "a figure of each": (asked(measures=[of_store(1), of_store(1, *BY_COPY)]), [(60, 10)]),
    "of one's and of the other's": (asked(filters=[store_is(1), store_is(2, *BY_COPY)]), [(50,)]),
    "where the two differ": (asked(filters=[ConditionTree(columns=UNLIKE)]), [(50,)]),
}


@pytest.mark.parametrize("rule", BY_THE_STAFF)
@pytest.mark.parametrize("two", TOLD_APART)
def test_two_things_a_question_tells_apart_are_not_made_one_by_what_it_names(two, rule):
    told, _, _ = rented()
    spec, expected = TOLD_APART[two]
    assert answered(ruled(told, BY_THE_STAFF[rule]), spec) == expected


def test_a_word_that_would_say_one_of_two_things_twice_is_not_heard_of_the_other():
    """As where a document says which: a figure read by the word its own city names would be the one
    beside it again, and no store is 1 by its own column and 2."""
    told, _, _ = rented()
    there = city_is("city 1", *TO_STORE)
    ones, staffs = counting("지점 1", store_is(1), there), of_store(1, *TO_STORE)
    staffs = staffs.model_copy(update={"filters": [*staffs.filters, there]})
    assert answered(told, asked(measures=[ones, staffs])) == [(10, 60)]
    assert answered(told, asked(filters=[store_is(1, table="dw.staff"), store_is(2)])) == [(50,)]


def of_the_rental(read, *more):
    """What the rentals' analysis knows, with a payment of each rental, the region of each store,
    and the rule `read` of a document."""
    told, _, _ = rented()
    ends = [
        table("dw.payment", [column("payment_id", "bigint", "identifier")]),
        table(
            "dw.region",
            [column("region_id", "bigint", "identifier"), column("name", "string", "dimension")],
            role="dimension",
        ),
    ]
    joins = [
        join("dw.payment", "dw.rental", ("rental_id", "rental_id")),
        join("dw.store", "dw.region", ("region_id", "region_id")),
        *more,
    ]
    told = told.model_copy(update={"tables": [*told.tables, *ends], "joins": [*told.joins, *joins]})
    return ruled(told, *([read] if read else [])), [j.id for j in joins]


@pytest.mark.parametrize("read", RULES)
@pytest.mark.parametrize("named", WAYS)
def test_a_relation_named_to_a_table_on_the_way_is_gone_by_on_from_there_and_as_far(named, read):
    """The region of the store named, the store of the region named, and either of a payment's
    rental."""
    known, (paid, lies, *_) = of_the_rental(read)
    way, _, _, n = WAYS[named]
    pays = Measure(table="dw.payment", aggregation="count", label="결제")
    region = {"table": "dw.region", "column": "name"}
    for measure, to in ((COUNT, []), (pays, [paid])):
        to_store, to_region = (*to, *way), (*to, *way, lies)
        for named_, beside, expected in (
            (store_is(n, *to_store), Dimension(**region, label="지역"), to_region),
            (Condition(**region, op="=", value="north", via=[*to_region]), by_city(), to_store),
        ):
            spec = asked([beside], [named_], measures=[measure])
            assert ways_beside(known, spec) == {beside.table: expected}
            read_, _ = routed(known, spec)
            assert read_.dimensions[0].via == [*expected]


@pytest.mark.parametrize("named", WAYS)
def test_a_relation_another_rule_gives_no_way_to_is_not_what_the_question_names(named):
    """A document says a rental's store is the staff's, and its region that store's. The writer
    wrote the region by either, and the store by the copy's own column or by none: each is read
    as the document says."""
    known, (_, lies) = of_the_rental(None)
    bound = [
        ConceptBinding(table="dw.region", columns=["region_id"], identity=True),
        ConceptBinding(table="dw.store", columns=["region_id"]),
    ]
    known.concepts = [*known.concepts, Concept(name="region", label="지역", bindings=bound)]
    regions = {
        "rows": "dw.rental", "table": "dw.store", "column": "region_id", "name": "대여의 지역",
        "via": TO_STORE, "concept": "region",
    }  # fmt: skip
    way, _, _, _ = WAYS[named]
    written = Condition(table="dw.region", column="region_id", op="=", value="1", via=[*way, lies])
    for store in (by_the_store(), Dimension(table="dw.inventory", column="store_id", label="지점")):
        for rules in ([STAFFS, regions], [regions, STAFFS], [RULES[1], regions]):
            spec, _ = routed(ruled(known, *rules), asked([store], [written]))
            [region] = spec.filters
            assert (region.table, region.via) == ("dw.store", TO_STORE)
            assert spec.dimensions[0].via[:1] == [TO_STAFF.id]


@pytest.mark.parametrize("rule", BY_THE_STAFF)
def test_a_column_of_the_concept_that_is_no_key_is_the_documents_beside_the_copys_city(rule):
    """The store that the copy's store answers to, by its own word and by none, beside the city of
    the copy's store. The city was heard as the question's word for the store too, and is not
    since 2026-12-26: it took the rule off the rental's store (OF_THE_COPYS_CITY). The store itself
    named by the copy is, where the rule reads that column."""
    told, _, _ = rented()
    known = ruled(told, read := BY_THE_STAFF[rule])
    [concept] = known.concepts
    head = ConceptBinding(table="dw.store", columns=["head_id"])
    known.concepts = [concept.model_copy(update={"bindings": [*concept.bindings, head]})]
    by_head = Dimension(table="dw.store", column="head_id", label="본점")
    named = by_head.model_copy(update={"via": BY_COPY})
    for dimension in (by_head, named):
        spec, notes = routed(known, asked([dimension], beside := [city_is("city 2", *BY_COPY)]))
        assert (spec.dimensions[0].table, spec.dimensions[0].via) == (read["table"], read["via"])
        assert (spec.filters, [n.code for n in notes]) == (beside, ["document.route"])
        spec, _ = routed(known, asked([dimension], [store_is(2, *BY_COPY)]))
        assert (spec.dimensions == [named]) is (rule == "the store's")


# ---- what a question names of one thing there is not named of another ----------------------


def counting(label, *conditions):
    return COUNT.model_copy(update={"label": label, "filters": [*conditions]})


# A rental's store as the writer writes it, by the copy's own store_id: the document says it is
# the staff's. Beside it, the city of the copy's store.
THE_STORE = Dimension(table="dw.inventory", column="store_id", label="지점")
OF_STORES_1_AND_2 = Condition(table="dw.inventory", column="store_id", op="in", value=["1", "2"])
STORE_1, STORE_2 = (store_is(n, table="dw.inventory") for n in (1, 2))
COPYS_CITY_2 = city_is("city 2", *BY_COPY)
A_COPYS_CITY = Condition(table="dw.store", column="city", op="is not null", via=BY_COPY)
OF_THE_COPYS_CITY = {
    "store 1's, and those of a copy there": (
        asked(measures=[counting("지점 1", STORE_1), counting("사본의 도시 2", COPYS_CITY_2)]),
        [(60, 130)],
    ),
    "by store, and those of a copy there": (
        asked(
            [THE_STORE], [OF_STORES_1_AND_2],
            measures=[COUNT, counting("사본의 도시 2", COPYS_CITY_2)],
        ),
        [(1, 60, 50), (2, 10, 10)],
    ),
    "store 2's, by the copy's city": (asked([by_city(*BY_COPY)], [STORE_2]), [("city 2", 10)]),
    "of a copy whose city is known, by store": (
        asked([THE_STORE], [A_COPYS_CITY, OF_STORES_1_AND_2]),
        [(1, 60), (2, 10)],
    ),
    "store 1's, of a copy whose city is known": (asked([], [A_COPYS_CITY, STORE_1]), [(60,)]),
    # The number is the document's and the city what it says: what it is not told apart from is
    # "by the city of the copy's store, of store 1". The answer says both relations.
    "store 1's, by the copy's city": (
        asked([by_city(*BY_COPY)], [STORE_1]),
        [("city 1", 10), ("city 2", 50)],
    ),
}  # fmt: skip


@pytest.mark.parametrize("rule", BY_THE_STAFF)
@pytest.mark.parametrize("beside", OF_THE_COPYS_CITY)
def test_the_relation_a_city_is_named_by_does_not_say_whose_store_a_rentals_is(beside, rule):
    """2026-12-26: "the rentals of store 1, and those of a copy in city 2" said 10 of store 1's 60,
    with nothing said of the document: the copy named for the city, in the other figure, was heard
    as the question's word for the store."""
    told, parted, _ = rented()
    spec, expected = OF_THE_COPYS_CITY[beside]
    for known in (told, parted):
        known = ruled(known, BY_THE_STAFF[rule])
        assert answered(known, spec) == expected
        assert {n.code for n in routed(known, spec)[1]} == {"document.route"}


@pytest.mark.parametrize("rule", BY_THE_STAFF)
def test_a_store_one_figure_names_by_the_copy_is_that_figures_alone(rule):
    """ "Store 1's rentals, and those of the copy's store 2": the rule reads the first of either
    form. Named by each figure, or by the question, it is what the question calls a store."""
    _, parted, _ = rented()
    known = ruled(parted, BY_THE_STAFF[rule])
    copys, ones = counting("사본의 지점 2", store_is(2, *BY_COPY)), counting("지점 1", STORE_1)
    copys_1 = counting("사본의 지점 1", store_is(1, *BY_COPY))
    # A rule on the staff's own column reads every word on the store itself (route_rules.py).
    reads_it = rule == "the staff's"
    assert answered(known, asked(measures=[ones, copys])) == [(60, 10 if reads_it else 60)]
    by_store = [(1, 60, 0), (2, 0, 10)] if reads_it else [(1, 10, 0), (2, 0, 60)]
    spec = asked([THE_STORE], [OF_STORES_1_AND_2], measures=[copys_1, copys])
    assert answered(known, spec) == by_store
    spec = asked([], [store_is(2, *BY_COPY)], measures=[COUNT, counting("지점 2", STORE_2)])
    assert answered(known, spec) == [(10, 10) if reads_it else (60, 60)]


def test_what_every_figure_of_the_rentals_names_is_named_beside_one_of_other_rows():
    """ "By store, the rentals of the copy's store 2, and the copies": the copies name no store of a
    rental, and are not asked to."""
    spec = asked(
        [THE_STORE], [OF_STORES_1_AND_2],
        measures=[counting("사본의 지점 2", store_is(2, *BY_COPY)), COPIES],
    )  # fmt: skip
    for known in rented()[:2]:
        known = ruled(known, BY_THE_STAFF["the store's"])
        assert answered(known, spec) == [(1, 0, 2), (2, 60, 2)]


def of_each(rows, key, *figures):
    """The rentals of `rows` counted by `key`, those each of `figures` keeps."""
    found = {}
    for row in rows:
        counts = found.setdefault(key(row), [0] * len(figures))
        for i, keeps in enumerate(figures):
            counts[i] += keeps(row)
    return sorted((*k, *n) for k, n in found.items())


# A question of two figures, where a store or a city names the relation `way` in one of them, in
# both or in the question itself, and another names none; and what each counts, a rental's store
# by the one named and by the one followed otherwise: (named, other).
SCOPES = {
    "each figure names it": (
        lambda way: asked([by_city()], measures=[of_store(1, *way), of_store(2, *way)]),
        (lambda s: (city(s[0]),), lambda s: s[0] == 1, lambda s: s[0] == 2),
    ),
    "one figure names it": (
        lambda way: asked([by_city()], measures=[of_store(1, *way), COUNT]),
        (lambda s: (city(s[1]),), lambda s: s[0] == 1, lambda s: True),
    ),
    "one figure names it, and another says a store": (
        lambda way: asked(measures=[of_store(1, *way), of_store(2)]),
        (lambda s: (), lambda s: s[0] == 1, lambda s: s[1] == 2),
    ),
    "a figure names it for its own": (
        lambda way: asked(
            measures=[counting("도시도", store_is(1, *way), city_is("city 1")), COUNT]
        ),
        (lambda s: (), lambda s: s[0] == 1, lambda s: True),
    ),
    "the question names it": (
        lambda way: asked([by_city(*way)], measures=[of_store(1), of_store(2)]),
        (lambda s: (city(s[0]),), lambda s: s[0] == 1, lambda s: s[0] == 2),
    ),
}


@pytest.mark.parametrize("read", RULES)
@pytest.mark.parametrize("named", WAYS)
@pytest.mark.parametrize("scope", SCOPES)
def test_what_one_figure_names_is_its_own_and_what_each_does_the_questions(scope, named, read):
    told, _, _ = rented()
    way, _, side, _ = WAYS[named]
    asks, counts = SCOPES[scope]
    # By the document where one says, else by the one the plan follows every time.
    other = 1 if read is not None and read["via"] == TO_STORE else 0
    spec = asks(way)
    known = ruled(told, *([read] if read else []))
    rows = [(s[side], s[other]) for s in STORES]
    assert answered(known, spec) == of_each(rows, *counts)


def test_what_names_no_relation_beside_two_named_is_the_documents_to_say():
    """ "Of the copy's store 2, by the staff's store and by city"."""
    told, _, _ = rented()
    spec = asked([by_the_store(*TO_STORE), by_city()], [store_is(2, *BY_COPY)])
    _, by_staff, by_copy = (ruled(told, *([read] if read else [])) for read in RULES)
    assert answered(by_staff, spec) == [(1, "city 1", 50), (2, "city 2", 10)]
    assert answered(by_copy, spec) == [(1, "city 2", 50), (2, "city 2", 10)]


def test_a_relation_named_that_no_analysis_read_with_the_others_says_nothing_of_them():
    """A rental's own column of a store, one of three then: which is meant is asked. And a
    longer way there, which is none of the ways of what names none."""
    to_store = join("dw.rental", "dw.store", ("rental_id", "store_id"))
    known, _ = of_the_rental(None, to_store)
    spec = asked([by_city()], [store_is(1, to_store.id)])
    assert ways_beside(known, spec) == {} and routed(known, spec) == (spec, [])
    round_about = [
        join("dw.staff", "dw.inventory", ("inventory_id", "inventory_id")),
        join("dw.inventory", "dw.store", ("store_id", "store_id")),
    ]
    known, _ = of_the_rental(None, round_about[0])
    long = [TO_STAFF.id, *(j.id for j in round_about)]
    for named in ([store_is(1, *long)], [store_is(1, *long), store_is(2, *TO_STORE)]):
        spec = asked([by_city()], named)
        assert ways_beside(known, spec) == {}


def test_each_question_within_another_reads_its_own_and_a_list_as_a_count_does():
    told, _, _ = rented()
    known = ruled(told)
    each = InnerQuery(
        measures=[COUNT],
        dimensions=[by_the_store(), by_city()],
        filters=[store_is(1, *TO_STORE)],
    )
    spec = QuerySpec(
        answerable=True,
        over=each,
        measures=[Measure(table="over", aggregation="max", column="m0", label="최대")],
        dimensions=[Dimension(table="over", column="d1", label="도시")],
    )
    assert answered(known, spec) == [("city 1", 60)]
    listed = QuerySpec(
        answerable=True,
        records_from=RecordSource(table="dw.rental"),
        dimensions=[Dimension(table="dw.rental", column="rental_id", label="대여"), by_city()],
        filters=[store_is(1, *TO_STORE)],
        limit=1000,
    )
    assert Counter(name for _, name in answered(known, listed)) == {"city 1": 60}


def test_a_number_computed_of_the_rows_is_read_by_the_relation_named_beside_it():
    told, _, _ = rented()
    highest = Measure(
        table="dw.rental", aggregation="max", label="높은 번호",
        expression=Expression(column=ColumnRef(table="dw.store", column="store_id")),
    )  # fmt: skip
    spec = asked(measures=[highest], filters=[store_is(1, *TO_STORE)])
    assert answered(ruled(told), spec) == [(1,)]


def test_what_is_said_of_other_rows_names_nothing_of_these_and_is_read_by_none_of_them():
    told, _, _ = rented()
    known = ruled(told)
    # A condition of what other rows are required by.
    paid = RowsIn(table="dw.payment", subject="dw.rental", filters=[store_is(1, *TO_STORE)])
    spec = asked([by_city()], rows_in=[paid])
    assert routed(known, spec) == (spec, [])
    split = Dimension(table="", column="", label="결제", rows_in=paid)
    spec = asked([by_city(), split])
    assert routed(known, spec) == (spec, [])
    # Beside a figure of other rows, what is said is said of both.
    figure = COUNT.model_copy(update={"filters": [store_is(1, *TO_STORE)]})
    spec = asked([by_city()], measures=[figure, COPIES])
    assert routed(known, spec) == (spec, [])
    # Nor does a relation that does not lead to its own column.
    spec = asked([by_city()], [store_is(1, *BY_COPY[:1])])
    assert routed(known, spec) == (spec, [])


@pytest.mark.parametrize("named", WAYS)
def test_a_column_that_holds_the_store_names_the_way_on_to_it(named):
    """ "Of the staff's store 1, by city", where no document says whose store a rental's is."""
    told, _, _ = rented()
    way, held_in, _, n = WAYS[named]
    own = store_is(n, table=held_in)
    for spec in (asked([by_city()], [own]), asked([by_city()], [own], measures=[COUNT, COUNT])):
        read, notes = routed(ruled(told), spec)
        assert (read.dimensions[0].via, notes) == ([*way], [])
    # Another column of the same rows does not.
    known = ruled(told)
    of_id = Condition(table=held_in, column=f"{held_in[3:]}_id", op="=", value=str(n))
    spec = asked([by_city()], [of_id])
    assert routed(known, spec) == (spec, [])


# ---- what is read, read again -------------------------------------------------------------

# Every question of these tests, and of the rule's own (test_route_rules.py).
QUESTIONS = {
    **{(n, w): asked(*BESIDE[n](WAYS[w][0], WAYS[w][3])[:2]) for n in BESIDE for w in WAYS},
    **{(n, w): SCOPES[n][0](WAYS[w][0]) for n in SCOPES for w in WAYS},
    **{n: spec for table in (TOLD_APART, TWO_THINGS, ONE_STORE) for n, (spec, _) in table.items()},
    **{n: spec for n, (spec, _) in OF_THE_COPYS_CITY.items()},
    # One figure's store is told apart from another's, and a third's names no relation.
    "of the staff's store, the copy's and one's": asked(
        filters=[store_is(1, table="dw.staff")],
        measures=[counting("사본", STORE_1), counting("지점", store_is(1))],
    ),
}


@pytest.mark.parametrize("asks", QUESTIONS, ids=str)
def test_what_a_question_is_read_by_is_what_its_answer_is_read_by_again(asks):
    """The question after one is read from its answer's spec, by the rules once more. 2026-12-26:
    of 3,000 made at random, two were moved on by the second reading."""
    told, parted, _ = rented()
    rules = [(), *((rule,) for rule in (*BY_THE_STAFF.values(), COPYS))]
    for known in (told, parted):
        for rule in rules:
            known = ruled(known, *rule)
            read, _ = routed(known, QUESTIONS[asks])
            assert routed(known, read)[0] == read, rule


@pytest.mark.parametrize("last", ["the store", "the region"])
def test_a_column_one_rule_reads_from_is_not_read_as_another_concepts_by_the_next(last):
    """A store's region_id is bound to the store as well. What a document says is a rental's region
    is read from it, and was then read as the rental's store by the rule of that."""
    known, (_, lies) = of_the_rental(None)
    held = ConceptBinding(table="dw.store", columns=["region_id"])
    [store] = known.concepts
    store = store.model_copy(update={"bindings": [*store.bindings, held]})
    region = ConceptBinding(table="dw.region", columns=["region_id"], identity=True)
    region = Concept(name="region", label="지역", bindings=[region, held])
    known.concepts = [region, store] if last == "the store" else [store, region]
    regions = {
        "rows": "dw.rental", "table": "dw.store", "column": "region_id", "name": "대여의 지역",
        "via": TO_STORE, "concept": "region",
    }  # fmt: skip
    known = ruled(known, STAFFS, regions)
    of_region = Condition(table="dw.region", column="region_id", op="=", value="1")
    read, _ = routed(known, asked(filters=[of_region.model_copy(update={"via": [*BY_COPY, lies]})]))
    [condition] = read.filters
    assert (condition.table, condition.column, condition.via) == ("dw.store", "region_id", TO_STORE)
    assert routed(known, read)[0] == read


def test_a_relation_given_to_one_table_names_the_way_to_those_it_passes():
    """A loan's area is that of its branch or of its agent, each by two columns. The branch named by
    the second leaves the agent's way to the area, which says by which column the agent is."""
    loan, branch, agent, area = (f"dw.{name}" for name in ("loan", "branch", "agent", "area"))
    tables = [
        table(id_, [column("id", "bigint", "identifier"), column("name", "string", "dimension")])
        for id_ in (loan, branch, agent, area)
    ]

    def by_(id_, child, parent):
        return join(child, parent, (id_, "id")).model_copy(update={"id": id_})

    ways = {
        branch: [[by_("branch_1", loan, branch)], [by_("branch_2", loan, branch)]],
        agent: [[by_("agent_1", loan, agent)], [by_("agent_2", loan, agent)]],
    }
    on = {end: by_(f"{end[3:]}_area", end, area) for end in ways}
    ways[area] = [[*way, on[end]] for end in (agent, branch) for way in ways[end]]
    known = snapshot(tables, list({j.id: j for way in ways[area] for j in way}.values()))
    known.same_rows = [
        SameRows(
            table=loan, other_table=end, paths=[[j.id for j in way] for way in to],
            read=[reads(way) for way in to], rows=400, met=400,
        )
        for end, to in ways.items()
    ]  # fmt: skip
    named = Condition(table=branch, column="name", op="=", value="강남", via=["branch_2"])
    spec = asked(
        [Dimension(table=end, column="name", label=end) for end in (area, agent)], [named],
        measures=[Measure(table=loan, aggregation="count", label="대출")],
    )  # fmt: skip
    read, _ = routed(known, spec)
    assert [d.via for d in read.dimensions] == [["agent_1", "agent_area"], ["agent_1"]]
    assert routed(known, read)[0] == read
