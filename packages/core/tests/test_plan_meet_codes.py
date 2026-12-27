"""Figures of two tables asked by the column one of them names a thing by (definition table
across.dims): a member's visits and payments by the visits' own member. Of the payments it is
the code their own rows name the same member by (resolve._code_held), as it is written: a code
no member is registered under is a code still, in both tables' figures, never the group of no
value. The same column in a condition, a label, a tree or an inner question is read as it is in
a breakdown. The member's own key is the registered member's, of no value where there is none.
Counted by hand, and by the interpreter. Synthetic data."""

import os
import sys
from datetime import date
from pathlib import Path

import pytest

from core.knowledge.model import SameRows
from core.query.plan import Unsupported, answer_rows, compile_plan
from core.query.plan.resolve_tables import ResolveError
from core.query.plan.same_rows import reads
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from test_query_semantics import _ran, column, join, loaded, snapshot, table

T = date(2026, 7, 31)
VISITED = {"table": "club.visits", "aggregation": "count", "label": "visits"}
PAID = {"table": "club.payments", "column": "amount", "aggregation": "sum", "label": "paid"}


def fact(name: str, member: str = "string", *more):
    """A table of a member's rows, each of an amount and the member it names."""
    return table(
        f"club.{name}",
        [
            column("row_id", "string", "identifier"),
            column("member_id", member, "identifier"),
            column("amount", "bigint", "measure"),
            *more,
        ],
        key_columns=["row_id"],
        key_verified=True,
    )


def members(kind: str = "string", name: str = "members"):
    return table(
        f"club.{name}",
        [column("member_id", kind, "identifier"), column("site", "string", "code")],
        role="dimension",
        key_columns=["member_id"],
        key_verified=True,
    )


def of(child: str, parent: str = "members", own: str = "member_id", key: str = "member_id"):
    return join(f"club.{child}", f"club.{parent}", (own, key))


KNOWN = snapshot([members(), fact("visits"), fact("payments")], [of("visits"), of("payments")])
# m9 visited and paid, m8 only paid: no member is registered under either. m2 paid nothing.
ROWS = {
    "club.members": [("m1", "A"), ("m2", "B"), ("m3", "B")],
    "club.visits": [
        ("v1", "m1", 1),
        ("v2", "m1", 1),
        ("v3", "m2", 1),
        ("v4", "m9", 1),
        ("v5", "m9", 1),
        ("v6", "m9", 1),
        ("v7", None, 1),
    ],
    "club.payments": [("p1", "m1", 10), ("p2", "m9", 20), ("p3", "m8", 40), ("p4", None, 5)],
}
OF_EACH = [("m1", 2, 10), ("m2", 1, 0), ("m8", 0, 40), ("m9", 3, 20), (None, 1, 5)]


def spec(**said) -> QuerySpec:
    said.setdefault("measures", [VISITED, PAID])
    return QuerySpec.model_validate({"answerable": True, **said})


def by(of_table: str = "visits", name: str = "member_id", **more) -> list[dict]:
    return [{"table": f"club.{of_table}", "column": name, "label": "who", **more}]


def held(op: str, value: str | list[str] = "", of_table: str = "visits") -> dict:
    return {"table": f"club.{of_table}", "column": "member_id", "op": op, "value": value}


def answered(s: QuerySpec, known=KNOWN, rows=ROWS) -> list[tuple]:
    """The answer's rows, a group of no value last; the interpreter's too, where it runs."""
    planned = compile_plan(known, s, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(known, rows), planned.sql))
    if os.environ.get("KNORIA_ORACLE") == "1":
        told = differ(known, s, rows)
        assert told.kind == "match", (told.kind, told.detail)
    return sorted((tuple(r) for r in got), key=lambda r: [(v is None, str(v)) for v in r])


def refused(s: QuerySpec, known=KNOWN) -> tuple[str, dict]:
    with pytest.raises((Unsupported, ResolveError)) as error:
        compile_plan(known, s, today_is=T)
    return error.value.code, error.value.params


@pytest.mark.parametrize("whose", ["visits", "payments"])
def test_a_code_no_member_is_registered_under_is_a_group_of_both_tables_figures(whose):
    """Whichever table's column it is asked by: the group m9 is of 3 visits and of 20 paid, and
    the group of no member holds the rows that name none, 1 and 5."""
    assert answered(spec(dimensions=by(whose))) == OF_EACH


def test_by_the_member_s_own_key_the_rows_of_no_member_registered_are_of_no_value():
    assert answered(spec(dimensions=by("members"))) == [("m1", 2, 10), ("m2", 1, 0), (None, 4, 65)]


def test_the_members_counted_beside_are_each_of_their_own_key():
    """Of the members' own rows the member is the row itself: one of each that is registered."""
    registered = {"table": "club.members", "aggregation": "count", "label": "registered"}
    assert answered(spec(measures=[VISITED, registered], dimensions=by())) == [
        ("m1", 2, 1),
        ("m2", 1, 1),
        ("m3", 0, 1),
        ("m9", 3, 0),
        (None, 1, 0),
    ]


@pytest.mark.parametrize("whose", ["visits", "payments"])
@pytest.mark.parametrize(
    ("op", "value", "counted"),
    [
        ("=", "m9", (3, 20)),
        ("=", "m8", (0, 40)),
        ("!=", "m9", (4, 55)),  # the rows of no member are not m9's
        ("in", ["m1", "m9"], (5, 30)),
        ("not in", ["m1", "m9"], (2, 45)),
        ("is null", "", (1, 5)),
        ("is not null", "", (6, 70)),
    ],
)
def test_a_condition_on_one_table_s_code_keeps_the_same_members_of_the_other(
    whose, op, value, counted
):
    assert answered(spec(filters=[held(op, value, whose)])) == [counted]
    # And in a tree, where each table's rows are held to it on their own.
    either = [held(op, value, whose), held("=", "nobody", whose)]
    assert answered(spec(filters=[{"any_of": either}])) == [counted]


def test_labels_by_one_table_s_code_are_the_labels_of_the_other_s_rows():
    strangers = {"when": held("in", ["m8", "m9"]), "label": "stranger"}
    labels = {"branches": [strangers], "otherwise": "member"}
    of_whom = [{"table": "club.visits", "column": "", "label": "kind", "labels": labels}]
    assert answered(spec(dimensions=of_whom)) == [("member", 4, 15), ("stranger", 3, 60)]


def test_a_ratio_and_a_place_are_of_the_same_member_s_figures():
    each = {"op": "ratio", "of": 1, "other": 0}
    placed = {"op": "rank", "of": 1, "lowest": False}
    figures = [VISITED, PAID, {"label": "each", "derive": each}, {"label": "at", "derive": placed}]
    assert answered(spec(measures=figures, dimensions=by())) == [
        ("m1", 2, 10, 5.0, 3),
        ("m2", 1, 0, 0.0, 5),
        ("m8", 0, 40, None, 1),
        ("m9", 3, 20, pytest.approx(20 / 3), 2),
        (None, 1, 5, 5.0, 4),
    ]


def test_an_inner_question_by_one_table_s_code_is_of_its_every_member():
    """How many both visited and paid: m1 and m9. The rows that name no member are no member."""
    over = {"measures": [VISITED, PAID], "dimensions": by()}
    some = [{"table": "over", "column": m, "op": ">", "value": "0"} for m in ("m0", "m1")]
    named = {"table": "over", "column": "d0", "op": "is not null"}
    count = [{"table": "over", "aggregation": "count", "label": "members"}]
    assert answered(spec(over=over, measures=count, filters=[*some, named])) == [(2,)]


def test_every_member_beside_the_codes_of_no_member_registered():
    """A member of no visit and no payment is a row of its own (fill), of 0 and 0; the codes of
    none stay as they are, asked straight or over an inner question of the two tables."""
    every = sorted([*OF_EACH, ("m3", 0, 0)], key=lambda r: (r[0] is None, r[0]))
    assert answered(spec(dimensions=by(fill=True))) == every
    over = {"measures": [VISITED, PAID], "dimensions": by()}
    sums = [{"table": "over", "column": m, "aggregation": "sum", "label": m} for m in ("m0", "m1")]
    outer = [{"table": "over", "column": "d0", "label": "who", "fill": True}]
    assert answered(spec(over=over, measures=sums, dimensions=outer)) == every


# ---------------------------------------------------------------- one member asked to be two


ONE, OTHER = held("=", "m1"), held("=", "m9", "payments")


@pytest.mark.parametrize(
    "asked",
    [
        {"filters": [ONE, OTHER]},
        {"filters": [{"all_of": [ONE, OTHER]}]},
        {"filters": [{"any_of": [ONE]}, {"any_of": [OTHER]}]},
        {"filters": [ONE], "measures": [VISITED, {**PAID, "filters": [OTHER]}]},
    ],
    ids=["two conditions", "one tree", "a tree each", "a figure's own"],
)
def test_one_member_asked_by_two_tables_codes_to_be_two_is_refused_as_two_values(asked):
    """No row is of both, so either figure would be 0 whatever the data holds: refused as two
    values of one column are, by a column of the rows that are asked to be both."""
    code, params = refused(spec(**asked))
    assert (code, params["column"].split(".")[-1]) == ("spec.contradiction", "member_id")
    if os.environ.get("KNORIA_ORACLE") == "1":
        assert differ(KNOWN, spec(**asked), ROWS).kind == "refused_both"


def test_one_member_by_two_tables_codes_and_either_of_two_are_answered():
    same = [ONE, held("=", "m1", "payments")]
    assert answered(spec(filters=same)) == [(2, 10)]
    assert answered(spec(filters=[{"any_of": [ONE, OTHER]}])) == [(5, 30)]
    # Each figure's own condition is of its own rows.
    apart = [{**VISITED, "filters": [ONE]}, {**PAID, "filters": [OTHER]}]
    assert answered(spec(measures=apart)) == [(2, 20)]


# ----------------------------------------------------------------- where the code is held


def test_the_code_is_the_one_the_row_before_the_member_names_it_by():
    """The payments name an account, the account its member: m9's account names no member
    registered, and what it paid is m9's. A payment of no account registered names nobody."""
    accounts = table(
        "club.accounts",
        [column("account_id", "string", "identifier"), column("owner", "string", "identifier")],
        role="dimension",
        key_columns=["account_id"],
        key_verified=True,
    )
    paid = table(
        "club.payments",
        [
            column("row_id", "string", "identifier"),
            column("account_id", "string", "identifier"),
            column("amount", "bigint", "measure"),
        ],
        key_columns=["row_id"],
        key_verified=True,
    )
    known = snapshot(
        [members(), fact("visits"), paid, accounts],
        [
            of("visits"),
            of("payments", "accounts", "account_id", "account_id"),
            of("accounts", own="owner"),
        ],
    )
    rows = {
        **ROWS,
        "club.accounts": [("a1", "m1"), ("a9", "m9")],
        "club.payments": [("p1", "a1", 10), ("p2", "a9", 20), ("p3", "a7", 40), ("p4", None, 5)],
    }
    whole = [("m1", 2, 10), ("m2", 1, 0), ("m9", 3, 20), (None, 1, 45)]
    assert answered(spec(dimensions=by()), known, rows) == whole
    assert answered(spec(filters=[held("=", "m9")]), known, rows) == [(3, 20)]


@pytest.mark.parametrize("asked_by", ["visits", "payments"])
@pytest.mark.parametrize("registered", ["int", "bigint"])
def test_whole_numbers_of_two_widths_are_one_code(asked_by, registered):
    """An int in one table and a bigint in the other: the same number is the same member, and
    the answer writes it as the wider, a number no int holds too."""
    known = snapshot(
        [members(registered), fact("visits", "bigint"), fact("payments", "int")],
        [of("visits"), of("payments")],
    )
    number = {None: None, "m1": 1, "m2": 2, "m3": 3, "m8": 8, "m9": 9}
    rows = {
        of_table: [
            tuple(number.get(v, v) if isinstance(v, str | None) else v for v in r) for r in said
        ]
        for of_table, said in ROWS.items()
    }
    s = spec(dimensions=by(asked_by))
    rows["club.visits"].append(("v8", 3_000_000_000, 1))
    of_each = [(number[who], *figures) for who, *figures in OF_EACH]
    assert answered(s, known, rows) == [*of_each[:2], (3_000_000_000, 1, 0), *of_each[2:]]
    assert compile_plan(known, s, today_is=T).sql.startswith('SELECT CAST("d0" AS BIGINT) AS "d0"')
    # The width is of the code alone: a figure keeps its own type.
    rows["club.payments"].append(("p5", 1, 15))
    typical = {**PAID, "aggregation": "avg", "label": "typical", "decimals": 1}
    s = spec(measures=[VISITED, typical], dimensions=by(asked_by), filters=[held("=", "1")])
    assert answered(s, known, rows) == [(1, 2, 12.5)]


def test_a_code_in_a_type_the_two_are_not_met_in_is_the_registered_member_s():
    """A double and a whole number are not known to be one key: the member is read of the
    members' own row, as each table names it there."""
    known = snapshot(
        [members("bigint"), fact("visits", "bigint"), fact("payments", "double")],
        [of("visits"), of("payments")],
    )
    rows = {
        "club.members": [(1, "A"), (2, "B")],
        "club.visits": [("v1", 1, 1), ("v2", 2, 1)],
        "club.payments": [("p1", 1.0, 10)],
    }
    assert answered(spec(dimensions=by()), known, rows) == [(1, 1, 10), (2, 1, 0)]
    # Asked by the double itself, no row of the visits holds one: not planned, as before.
    code, params = refused(spec(dimensions=by("payments")), known)
    assert (code, params["field"]) == ("plan.unplanned", "dimensions")
    # Two doubles are one kind, whatever the members' own key is.
    both = snapshot(
        [members("bigint"), fact("visits", "double"), fact("payments", "double")],
        [of("visits"), of("payments")],
    )
    rows["club.payments"].append(("p2", 9.0, 20))
    assert answered(spec(dimensions=by()), both, rows) == [(1, 1, 10), (2, 1, 0), (9, 0, 20)]


def test_one_code_that_names_two_tables_rows_is_no_question_of_which():
    """The members and the profiles are each found by the one member code of a row: whichever
    names it, the code is the row's own. Of two codes of a payment it is asked which is meant."""
    known = snapshot(
        [members(), members(name="profiles"), fact("visits"), fact("payments")],
        [of("visits"), of("payments"), of("visits", "profiles"), of("payments", "profiles")],
    )
    assert answered(spec(dimensions=by()), known) == OF_EACH
    payee = column("payee_id", "string", "identifier")
    two = snapshot(
        [members(), members(name="profiles"), fact("visits"), fact("payments", "string", payee)],
        [
            of("visits"),
            of("visits", "profiles"),
            of("payments"),
            of("payments", "profiles", "payee_id"),
        ],
    )
    code, params = refused(spec(dimensions=by()), two)
    assert (code, params["start"], params["goal"]) == (
        "path.ambiguous",
        "club.payments",
        "club.visits",
    )


def test_of_a_member_named_in_two_ways_that_are_one_it_is_the_registered_member_s():
    """A payment's payer and its member are read to be one member of every row: where neither is
    registered the two codes may differ, so whose it is is not known, whichever is written."""
    payer = column("payer_id", "string", "identifier")
    known = snapshot(
        [members(), fact("visits"), fact("payments", "string", payer)],
        [
            of("visits"),
            of("payments"),
            of("payments", own="payer_id").model_copy(update={"id": "payer"}),
        ],
    )
    joins = {j.id: j for j in known.joins}
    ways = ["club.payments->club.members", "payer"]
    one = SameRows(
        table="club.payments",
        other_table="club.members",
        paths=[[way] for way in ways],
        read=[reads([joins[way]]) for way in ways],
        rows=3,
        met=1,
    )
    known = known.model_copy(update={"same_rows": [one]})
    rows = {
        **ROWS,
        "club.payments": [("p1", "m1", 10, "m1"), ("p2", "m9", 20, "m8"), ("p3", None, 5, None)],
    }
    whole = [("m1", 2, 10), ("m2", 1, 0), ("m9", 3, 0), (None, 1, 25)]
    assert answered(spec(dimensions=by()), known, rows) == whole


def test_a_code_of_a_group_of_a_dictionary_is_the_row_s_own():
    """The kinds of a visit and of a payment are codes of one group of the dictionary: a kind it
    has no row of is a kind still. A code of another group of it is no kind."""
    kinds = table(
        "club.codes",
        [column(name, "string", "code") for name in ("of_what", "code", "name")],
        role="dimension",
        key_columns=["of_what", "code"],
        key_verified=True,
    )

    def named(child: str, own: str, group: str):
        found = of(child, "codes", own, "code")
        return found.model_copy(
            update={"id": f"{child}.{own}", "parent_conditions": [("of_what", group)]}
        )

    kind, state = column("kind", "string", "code"), column("state", "string", "code")
    known = snapshot(
        [kinds, fact("visits", "string", kind), fact("payments", "string", state, kind)],
        [
            named("visits", "kind", "KIND"),
            named("payments", "kind", "KIND"),
            named("payments", "state", "STATE"),
        ],
    )
    rows = {
        "club.codes": [("KIND", "D", "day"), ("KIND", "N", "night"), ("STATE", "D", "done")],
        "club.visits": [("v1", None, 1, "D"), ("v2", None, 1, "X"), ("v3", None, 1, None)],
        "club.payments": [
            ("p1", None, 10, "D", "N"),
            ("p2", None, 20, "D", "X"),
            ("p3", None, 40, "D", "D"),
        ],
    }
    by_kind = spec(dimensions=by(name="kind"))
    assert answered(by_kind, known, rows) == [
        ("D", 1, 40),
        ("N", 0, 10),
        ("X", 1, 20),
        (None, 1, 0),
    ]
    code, params = refused(spec(dimensions=by("payments", "state")), known)
    assert (code, params["table"]) == ("across.unreachable", "club.visits")
