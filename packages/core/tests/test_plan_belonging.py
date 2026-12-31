"""What a question asks of a table's rows by the rows that belong to them (definition table
across.belonging, D80): the donors, the gifts and the appraisals of the coins given. A made-up
museum, every answer held against the interpreter's."""

import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from core.knowledge.model import TermKnowledge, TermRef
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.belonging import Belonging, belonging
from core.query.plan.resolve import resolve
from core.query.spec import Condition, ConditionTree, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from test_query_semantics import _plain, _ran, column, join, loaded, snapshot, table

DONORS, GIFTS, LOOKS, VISITS = "m.donors", "m.gifts", "m.looks", "m.visits"


def _keyed(name: str, *columns, role: str = "event", **extra):
    key = [column("id", "bigint", "identifier"), *columns]
    return table(
        name, key, role=role, key_columns=["id"], key_verified=True, label=name[2:], **extra
    )


GIVEN = [
    column("donor_id", "bigint", "identifier"),
    column("kind", "varchar", "code", values=["coin", "book"]),
    column("worth", "double", "measure"),
    column("void", "varchar", "code", excludes_rows_when="Y"),
    column("given_on", "date", "time"),
]
TABLES = [
    _keyed(
        DONORS,
        column("region", "varchar", "attribute"),
        column("pledge", "double", "measure"),
        role="dimension",
    ),
    _keyed(GIFTS, *GIVEN),
    _keyed(
        LOOKS,
        column("gift_id", "bigint", "identifier"),
        column("grade", "varchar", "code", values=["A", "B", "C"]),
    ),
    _keyed(
        VISITS,
        column("donor_id", "bigint", "identifier"),
        column("purpose", "varchar", "attribute"),
    ),
]
OF_DONOR = join(GIFTS, DONORS, ("donor_id", "id"))
JOINS = [
    OF_DONOR,
    join(LOOKS, GIFTS, ("gift_id", "id")),
    join(VISITS, DONORS, ("donor_id", "id")),
]
KNOWN = snapshot(TABLES, JOINS)
DAY = date(2026, 3, 1)
ROWS = {
    # The last of them never gave anything.
    DONORS: [
        (1, "north", 100.0),
        (2, "north", 200.0),
        (3, "south", 400.0),
        (4, "south", 800.0),
    ],
    GIFTS: [
        (11, 1, "coin", 10.0, "N", DAY),
        (12, 1, "coin", 30.0, "N", DAY),
        (13, 2, "book", 30.0, "N", DAY),
        (14, 3, "coin", 50.0, "Y", DAY),  # taken back: no gift of theirs
        (15, 3, "book", 5.0, "N", DAY),
        (16, None, "coin", 70.0, "N", DAY),  # nobody's
        (17, 99, "coin", 90.0, "N", DAY),  # of a donor no row registers
        (18, 1, "book", 5.0, "N", DAY),
    ],
    LOOKS: [(21, 12, "A"), (22, 12, "B"), (23, 13, "A"), (24, 15, "C"), (25, 16, "A")],
    VISITS: [(31, 1, "tour"), (32, 4, "tour"), (33, 2, "talk")],
}


def where(of: str, name: str, value: str, op: str = "=") -> dict:
    return {"table": of, "column": name, "op": op, "value": value}


def number(of: str, **extra) -> dict:
    return {"table": of, "aggregation": "count", "label": of[2:]} | extra


def spec(*measures: dict, **extra) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, "measures": [*measures]} | extra)


THREE = number(DONORS), number(GIFTS), number(LOOKS)
COIN = where(GIFTS, "kind", "coin")


def answered(asked: QuerySpec, known=KNOWN, rows=ROWS) -> list[tuple]:
    compiled = compile_plan(known, asked, today_is=date(2026, 12, 3))
    assert differ(known, asked, rows).kind == "match"
    return [tuple(_plain(v) for v in r) for r in _ran(loaded(known, rows), compiled.sql)]


def not_answered(asked: QuerySpec, known=KNOWN, rows=ROWS) -> PlanRefusal:
    with pytest.raises(PlanRefusal) as caught:
        compile_plan(known, asked, today_is=date(2026, 12, 3))
    assert differ(known, asked, rows).kind in {"uncovered", "refused", "both_refused"}
    return caught.value


def refused(asked: QuerySpec, known=KNOWN, rows=ROWS) -> str:
    return not_answered(asked, known, rows).code


def compared(left: dict, op: str, value: float) -> dict:
    return {"compared": {"expression": left, "op": op, "value": value}}


SHARE = {
    "op": "/",
    "left": {"column": {"table": GIFTS, "column": "worth"}},
    "right": {"column": {"table": DONORS, "column": "pledge"}},
}


def test_a_donor_is_counted_who_has_such_a_gift():
    """As the gift's own table counts it: not one taken back, whosever it was."""
    assert answered(spec(*THREE, filters=[COIN])) == [(1, 4, 3)]
    assert answered(spec(*THREE, filters=[where(GIFTS, "kind", "book")])) == [(3, 3, 2)]
    # In whichever order the figures stand, and of the donors by their key.
    keys = number(DONORS, aggregation="count_distinct", column="id")
    assert answered(spec(THREE[1], keys, filters=[COIN])) == [(4, 1)]


def test_one_gift_holds_all_that_is_asked_of_it():
    """The donor of a book of little worth and a coin of more gave no book of more."""
    more = where(GIFTS, "worth", "20", ">")
    book = where(GIFTS, "kind", "book")
    assert answered(spec(*THREE[:2], filters=[book, more])) == [(1, 1)]
    assert answered(spec(*THREE[:2], filters=[{"all_of": [book, more]}])) == [(1, 1)]


def test_a_donor_of_two_such_gifts_is_one():
    pledged = number(DONORS, aggregation="sum", column="pledge", label="pledged")
    worth = number(GIFTS, aggregation="sum", column="worth", label="worth")
    average = pledged | {"aggregation": "avg", "label": "average"}
    found = answered(spec(pledged, average, worth, filters=[COIN]))
    assert found == [(100.0, 100.0, 200.0)]


def test_by_what_the_donors_are():
    by = [{"table": DONORS, "column": "region", "label": "region"}]
    found = answered(spec(*THREE[:2], dimensions=by, filters=[where(GIFTS, "kind", "book")]))
    assert sorted(found) == [("north", 2, 2), ("south", 1, 1)]
    # A condition of the donors' own is theirs, beside the one that is not.
    south = where(DONORS, "region", "south")
    asked = spec(*THREE[:2], filters=[where(GIFTS, "kind", "book"), south])
    assert answered(asked) == [(1, 1)]
    whole = spec(*THREE[:2], filters=[{"all_of": [where(GIFTS, "kind", "book"), south]}])
    assert answered(whole) == [(1, 1)]


def test_what_no_counted_table_holds_is_asked_of_the_rows_that_belong_to_each():
    """The donors and the clubs they are of: a gift is of a club by its donor."""
    clubs = table(
        "m.clubs",
        [column("code", "varchar", "identifier"), column("town", "varchar", "attribute")],
        role="dimension",
        key_columns=["code"],
        key_verified=True,
        label="clubs",
    )
    of_club = column("club", "varchar", "identifier")
    [donors] = [t for t in TABLES if t.id == DONORS]
    donors = donors.model_copy(update={"columns": [*donors.columns, of_club]})
    known = snapshot(
        [donors, *(t for t in TABLES if t.id != DONORS), clubs],
        [*JOINS, join(DONORS, "m.clubs", ("club", "code"))],
    )
    members = [(*r, club) for r, club in zip(ROWS[DONORS], "xxyy", strict=True)]
    rows = ROWS | {DONORS: members, "m.clubs": [("x", "t1"), ("y", "t2"), ("z", "t3")]}
    two = number(DONORS), number("m.clubs")
    assert answered(spec(*two, filters=[COIN]), known, rows) == [(1, 1)]
    assert answered(spec(*two, filters=[where(GIFTS, "kind", "book")]), known, rows) == [(3, 2)]
    assert answered(spec(*two, filters=[where(LOOKS, "grade", "A")]), known, rows) == [(2, 1)]
    assert answered(spec(THREE[1], two[1], filters=[COIN]), known, rows) == [(4, 1)]


def test_a_number_of_a_gift_and_its_donor_is_read_of_the_gift():
    """A gift of a tenth of what its donor pledged, or a coin of that much."""
    tenth = compared(SHARE, ">=", 0.1)
    assert answered(spec(*THREE[:2], filters=[tenth])) == [(2, 3)]
    either = {"any_of": [COIN, tenth]}
    assert answered(spec(*THREE[:2], filters=[either])) == [(2, 5)]
    assert answered(spec(*THREE[:2], filters=[either, tenth])) == [(2, 3)]
    neither = {"none_of": [COIN, tenth]}
    assert answered(spec(*THREE[:2], filters=[neither])) == [(2, 2)]


def test_what_is_asked_of_rows_further_down_is_asked_of_every_row_above_them():
    """The looks graded A: each gift that has one, and each donor of such a gift."""
    best = where(LOOKS, "grade", "A")
    assert answered(spec(*THREE, filters=[best])) == [(2, 3, 3)]
    # Of one look, its grade and what was looked at.
    assert answered(spec(*THREE, filters=[where(LOOKS, "grade", "B"), COIN])) == [(1, 1, 1)]
    assert answered(spec(*THREE, filters=[where(LOOKS, "grade", "C"), COIN])) == [(0, 0, 0)]
    # The table they are of need not be counted.
    assert answered(spec(THREE[0], THREE[2], filters=[COIN])) == [(1, 3)]


def test_it_is_said_whose_rows_were_asked_for():
    compiled = compile_plan(KNOWN, spec(*THREE, filters=[COIN]), today_is=date(2026, 12, 3))
    said = {n.code: n.params for n in compiled.notes}
    assert said["membership.has"] == {"other": "gifts", "subject": "donors", "later": ""}
    assert "across.met" in said


def test_a_choice_that_a_donor_could_meet_alone_is_not_answered():
    """The donors of a coin or of the south: one of the south who gave none is of them, or not."""
    south, more = where(DONORS, "region", "south"), where(GIFTS, "worth", "20", ">")
    pledge = compared({"column": {"table": DONORS, "column": "pledge"}}, "<", 300)
    for choice in (
        {"any_of": [COIN, south]},
        {"any_of": [south, COIN]},
        {"any_of": [COIN, pledge]},
        {"none_of": [COIN, south]},
        {"all_of": [COIN, {"any_of": [more, south]}]},
        {"any_of": [COIN, {"all_of": [more, south]}]},
        {"any_of": [COIN, {"any_of": [more, south]}]},
        {"any_of": [COIN, {"none_of": [south]}]},
    ):
        assert refused(spec(*THREE[:2], filters=[choice])) == "across.unreachable"
        assert refused(spec(*THREE[:2], filters=[more, choice])) == "across.unreachable"
    # What the donor meets beside the choice is no part of it.
    assert answered(spec(*THREE[:2], filters=[{"all_of": [COIN, pledge]}])) == [(1, 2)]
    # Of the gifts alone it is a condition as any other.
    assert answered(spec(THREE[1], filters=[{"any_of": [COIN, south]}])) == [(5,)]


def test_rows_of_two_tables_that_belong_to_a_donor_are_no_one_row():
    tour = where(VISITS, "purpose", "tour")
    assert refused(spec(*THREE[:2], filters=[COIN, tour])) == "across.unreachable"
    # One of them is told of the donors, and the other table is not asked of at all.
    assert refused(spec(number(VISITS), *THREE[:2], filters=[COIN])) == "across.unreachable"
    assert answered(spec(number(DONORS), number(VISITS), filters=[tour])) == [(2, 2)]


def test_the_first_that_could_not_be_read_is_the_one_it_is_refused_for():
    tour = where(VISITS, "purpose", "tour")
    for first, then in (
        (tour, COIN),
        (tour, {"none_of": [COIN]}),
        ({"none_of": [tour]}, COIN),
        ({"none_of": [tour]}, {"none_of": [COIN]}),
    ):
        said = not_answered(spec(*THREE[:2], filters=[first, then]))
        purpose = {"what": "m.visits.purpose", "table": DONORS, "table_label": "donors"}
        assert (said.code, said.params) == ("across.unreachable", purpose)


def test_the_rows_read_are_those_their_table_counts():
    bound = resolve(KNOWN, spec(*THREE, filters=[COIN]), today=DAY)
    donors, gifts, _ = bound.parts
    assert donors.rules_of(GIFTS) and donors.rules_of(GIFTS) == gifts.rules_of(GIFTS)
    [there] = donors.rows_in
    assert there.rules == gifts.rules_of(GIFTS)


def test_the_rows_counted_keep_the_rules_of_their_own_table():
    """A donor who asked to be forgotten is no donor, whatever they gave."""
    forgotten = column("forgotten", "varchar", "code", excludes_rows_when="Y")
    known = snapshot(
        [
            t.model_copy(update={"columns": [*t.columns, forgotten]}) if t.id == DONORS else t
            for t in TABLES
        ],
        JOINS,
    )
    rows = ROWS | {DONORS: [(*r, "Y" if r[0] == 2 else "N") for r in ROWS[DONORS]]}
    books = [where(GIFTS, "kind", "book")]
    # Three gave a book, and the second is forgotten: a gift of theirs is not counted either (D3).
    assert answered(spec(*THREE[:2], filters=books), known, rows) == [(2, 2)]
    donors, _ = resolve(known, spec(*THREE[:2], filters=books), today=DAY).parts
    assert donors.rules_of(DONORS) and donors.rules_of(GIFTS)


def test_a_question_of_the_donors_alone_is_left_to_say_what_it_asks():
    assert refused(spec(THREE[0], filters=[COIN])) == "path.none"


def test_the_relationship_is_the_only_one_there_is():
    """A gift is of its donor and of whom it was given for: whose gift is meant is not known."""
    twice = [
        t if t.id != GIFTS else _keyed(GIFTS, *GIVEN, column("given_for", "bigint", "identifier"))
        for t in TABLES
    ]
    known = snapshot(twice, [*JOINS, join(GIFTS, DONORS, ("given_for", "id"))])
    rows = ROWS | {GIFTS: [(*r, r[1]) for r in ROWS[GIFTS]]}
    assert refused(spec(*THREE[:2], filters=[COIN]), known, rows) == "across.unreachable"


def test_nor_is_one_under_a_condition_that_leads_back():
    """Of the coins, each donor is named once, and "the coin of a donor" would be read as one."""
    coin = join(DONORS, GIFTS, ("id", "donor_id"))
    coin = coin.model_copy(update={"id": "coin", "parent_conditions": [("kind", "coin")]})
    known = snapshot(TABLES, [*JOINS, coin])
    assert answered(spec(*THREE, filters=[COIN]), known) == [(1, 4, 3)]
    assert answered(spec(*THREE[:2], filters=[where(GIFTS, "kind", "book")]), known) == [(3, 3)]


FIRST = {"table": GIFTS, "column": "given_on"}
REGION = {"table": DONORS, "column": "region", "label": "region"}
EVER = {"table": VISITS, "subject": DONORS, "within": "ever"}


@pytest.mark.parametrize(
    "more",
    [
        # In March the donors who joined, or those of a gift of March.
        {"period": {"start": "2026-03-01", "end": "2026-03-31", "quote": "March 2026"}},
        {"dimensions": [{**FIRST, "time_grain": "month", "label": "month"}]},
        {"windows": [{"column": FIRST, "anchor": FIRST, "start_days": 0, "end_days": 7}]},
        {"during": {"column": FIRST, "table": "m.fairs", "start": "opens", "end": "closes"}},
        {"near": [{"table": DONORS, "target": "m.fairs", "within_m": 100.0}]},
        # Of the donors who ever came, or by whether they did.
        {"rows_in": [EVER]},
        {"dimensions": [{"table": VISITS, "label": "came", "rows_in": EVER}]},
        # Every registered donor, those of no such gift too.
        {"dimensions": [REGION | {"fill": True}]},
        {"defaulted": ["ours"]},
    ],
)
def test_what_else_is_asked_of_the_rows_leaves_them_as_they_were(more):
    coin = Condition.model_validate(COIN)

    def found(asked: QuerySpec) -> Belonging | None:
        """Whose rows hold the coin, where the donors' do not and the gifts' do."""
        conditions = [(coin, "filters[0]", False)]
        return belonging(
            KNOWN, asked, DONORS, conditions, lambda n, told: False, lambda of, c, told: c
        )

    assert found(spec(*THREE[:2])) == Belonging(GIFTS, (("filters[0]", coin),))
    assert found(spec(*THREE[:2], dimensions=[REGION])) is not None
    assert found(spec(*THREE[:2], **more)) is None


def test_a_month_of_two_dates_is_not_one():
    """The donors who joined in a month and the gifts given in it: which month a donor of a coin
    is of is not said."""
    [donors] = [t for t in TABLES if t.id == DONORS]
    joined = donors.model_copy(
        update={"columns": [*donors.columns, column("joined_on", "date", "time")]}
    )
    known = snapshot([joined, *(t for t in TABLES if t.id != DONORS)], JOINS)
    rows = ROWS | {DONORS: [(*r, DAY) for r in ROWS[DONORS]]}
    month = [{**FIRST, "time_grain": "month", "label": "month"}]
    assert answered(spec(*THREE[:2], dimensions=month), known, rows) == [(DAY, 4, 7)]
    asked = spec(*THREE[:2], dimensions=month, filters=[COIN])
    assert refused(asked, known, rows) == "across.unreachable"


def test_rows_kept_a_day_at_a_time_are_left_as_they_were():
    daily = [
        t
        if t.id != GIFTS
        else _keyed(
            GIFTS,
            *GIVEN,
            column("dt", "date", "time", partition_key=True),
            role="snapshot",
            temporal_partition_keys=["dt"],
            latest_partition={"dt": "2026-03-02"},
        )
        for t in TABLES
    ]
    with pytest.raises(PlanRefusal):
        compile_plan(snapshot(daily, JOINS), spec(*THREE[:2], filters=[COIN]), today_is=DAY)


def test_one_gift_kept_of_each_donor_is_not_one_of_theirs():
    """The latest gift of each donor is a coin: which gifts it is the latest of is the gifts'."""
    newest = {
        "one_row": {
            "table": GIFTS,
            "each": ["donor_id"],
            "by": "given_on",
            "then": [{"column": "id"}],
        }
    }
    tree = {"all_of": [newest, COIN]}
    with pytest.raises(PlanRefusal):
        compile_plan(KNOWN, spec(*THREE[:2], filters=[tree]), today_is=DAY)
    of_each_kind = {"one_row": newest["one_row"] | {"each": ["kind"]}}
    assert refused(spec(*THREE[:2], filters=[of_each_kind])) == "across.unreachable"


def test_a_condition_read_in_a_way_of_its_own_is_not_read_elsewhere():
    """What a gift has elsewhere, and a value entered that day: neither is a value of the gift."""
    looked = {"thing_rows": {"table": LOOKS, "subject": GIFTS, "within": "ever"}}
    for c in (
        ConditionTree.model_validate({"all_of": [COIN, looked]}),
        Condition.model_validate(COIN | {"reading": "entries"}),
        ConditionTree.model_validate({"none_of": [COIN, COIN | {"reading": "entries"}]}),
    ):
        asked = [(c, "filters[0]", False)]
        whose = belonging(
            KNOWN, spec(*THREE), DONORS, asked, lambda n, told: False, lambda of, c, told: c
        )
        assert whose is None


def test_an_asker_s_own_scope_is_each_table_s_own():
    """What the project counts by default is a share of each table (scope.default_filter): whether a
    donor of ours by a gift of another's is one is not said, so it is refused as it was."""
    ours = TermKnowledge(
        term="ours",
        meaning="ours",
        source="person",
        added_by="a",
        added_at=datetime(2026, 1, 1, tzinfo=UTC),
        refers=[TermRef(table=GIFTS, column="kind", values=["coin"])],
        default_filter=True,
    )
    known = snapshot(TABLES, JOINS, terms=[ours])
    asked = spec(*THREE[:2], filters=[COIN], defaulted=["ours"])
    assert refused(asked, known) == "across.unreachable"
    book = spec(*THREE[:2], filters=[where(GIFTS, "worth", "20", ">"), COIN], defaulted=["ours"])
    assert refused(book, known) == "across.unreachable"
    assert answered(spec(*THREE[:2], filters=[COIN]), known) == [(1, 4)]
