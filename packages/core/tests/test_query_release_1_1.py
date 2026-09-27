"""Release 1.1: the definitions of COMPILER-DESIGN.md §2.3 the deployed release answered
with other numbers, run on rows. A table's rules and the ones it inherits, a group or a
total of no rows, a sum of unknown values, the time since a subject's row before, a
period on another date than the partition key, and whether a counted row's subject has
rows of its own table.
"""

import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.query.spec import Measure, Period, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, run, snapshot, table

JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))

PLAYERS = table(
    "g.players",
    [
        column("player_id", "string", "identifier"),
        column("is_test", "string", "code", excludes_rows_when="Y"),
    ],
    role="dimension",
    key_columns=["player_id"],
    key_verified=True,
)
ACCOUNTS = table(
    "g.accounts",
    [column("account_id", "string", "identifier"), column("player_id", "string", "identifier")],
    role="dimension",
    key_columns=["account_id"],
    key_verified=True,
)


def purchases(*, marks_refunds: bool, key: str = "player_id"):
    return table(
        "g.purchases",
        [
            column("paid_on", "date", "time"),
            column(key, "string", "identifier"),
            column(
                "status",
                "string",
                "code",
                excludes_rows_when="REFUND" if marks_refunds else None,
            ),
            column("amt", "double", "measure"),
        ],
    )


REVENUE = QuerySpec(
    answerable=True,
    measures=[Measure(table="g.purchases", column="amt", aggregation="sum", label="매출")],
    period=JULY,
)


@pytest.mark.parametrize("marks_refunds, revenue", [(False, 15.0), (True, 10.0)])
def test_a_table_s_own_rule_keeps_the_rule_it_inherits(marks_refunds, revenue):
    # qa1 is a test player: its purchase is no purchase whether or not refunds are marked.
    shop = snapshot(
        [PLAYERS, purchases(marks_refunds=marks_refunds)],
        [join("g.purchases", "g.players", ("player_id", "player_id"))],
    )
    rows = {
        "g.players": [("u1", "N"), ("qa1", "Y")],
        "g.purchases": [
            (date(2026, 7, 6), "u1", "PAID", 10.0),
            (date(2026, 7, 6), "qa1", "PAID", 1000.0),
            (date(2026, 7, 6), "u1", "REFUND", 5.0),
        ],
    }
    assert run(shop, REVENUE, rows) == [(revenue,)]


@pytest.mark.parametrize("marks_refunds", [False, True])
def test_a_grandparent_s_rule_reaches_the_rows_of_its_grandchildren(marks_refunds):
    # A purchase is of an account, an account of a player: a test player's accounts buy
    # nothing, through a table that marks nothing itself.
    shop = snapshot(
        [PLAYERS, ACCOUNTS, purchases(marks_refunds=marks_refunds, key="account_id")],
        [
            join("g.purchases", "g.accounts", ("account_id", "account_id")),
            join("g.accounts", "g.players", ("player_id", "player_id")),
        ],
    )
    rows = {
        "g.players": [("u1", "N"), ("qa1", "Y")],
        "g.accounts": [("a1", "u1"), ("a2", "qa1"), ("a3", None)],
        "g.purchases": [
            (date(2026, 7, 6), "a1", "PAID", 10.0),
            (date(2026, 7, 6), "a2", "PAID", 1000.0),
            (date(2026, 7, 6), "a3", "PAID", 3.0),
        ],
    }
    assert run(shop, REVENUE, rows) == [(13.0,)]


def test_every_parent_a_key_points_at_excludes_its_own_rows():
    # Two tables of players by the same key, each marking test players its own way.
    staff = table(
        "g.staff",
        [
            column("player_id", "string", "identifier"),
            column("is_staff", "string", "code", excludes_rows_when="Y"),
        ],
        role="dimension",
        key_columns=["player_id"],
        key_verified=True,
    )
    shop = snapshot(
        [PLAYERS, staff, purchases(marks_refunds=False)],
        [
            join("g.purchases", "g.players", ("player_id", "player_id")),
            join("g.purchases", "g.staff", ("player_id", "player_id")),
        ],
    )
    rows = {
        "g.players": [("u1", "N"), ("qa1", "Y"), ("s1", "N")],
        "g.staff": [("u1", "N"), ("qa1", "N"), ("s1", "Y")],
        "g.purchases": [
            (date(2026, 7, 6), "u1", "PAID", 10.0),
            (date(2026, 7, 6), "qa1", "PAID", 1000.0),
            (date(2026, 7, 6), "s1", "PAID", 100.0),
        ],
    }
    assert run(shop, REVENUE, rows) == [(10.0,)]
