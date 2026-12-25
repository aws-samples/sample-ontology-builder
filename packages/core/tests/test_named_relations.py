"""A question that names one of several relations to a table reads by it what it says of that
table and names none for (query/named_relations.py), where each has reached one row so far."""

import sys
from collections import Counter
from pathlib import Path

import pytest

from core.knowledge.model import Concept, ConceptBinding
from core.query.named_relations import ways_beside
from core.query.plan import PlanRefusal, compile_plan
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
from test_query_semantics import _ran, column, join, table
from test_route_rules import (
    BY_COPY,
    BY_THE_STAFF,
    CITY,
    COPIES,
    COPYS,
    COUNT,
    ONLINE,
    STAFFS,
    TO_STAFF,
    TO_STORE,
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


def test_a_column_of_the_concept_that_is_no_key_goes_by_the_relation_named_beside_it_too():
    """The store that the copy's store answers to, by its own word and by none, beside the city of
    the copy's store: the question's, whichever of them it wrote."""
    told, _, _ = rented()
    known = ruled(told, STAFFS)
    [concept] = known.concepts
    head = ConceptBinding(table="dw.store", columns=["head_id"])
    known.concepts = [concept.model_copy(update={"bindings": [*concept.bindings, head]})]
    by_head = Dimension(table="dw.store", column="head_id", label="본점")
    read = [by_head.model_copy(update={"via": BY_COPY})]
    beside = [city_is("city 2", *BY_COPY)]
    for dimensions in ([by_head], read):
        spec, notes = routed(known, asked(dimensions, beside))
        assert (spec.dimensions, spec.filters, notes) == (read, beside, [])
    # Beside none it is the document's to say.
    assert routed(known, asked(read))[0].dimensions[0].via == [TO_STAFF.id]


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
