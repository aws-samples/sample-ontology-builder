"""Whether a subject has rows elsewhere, when the other table itself loses the rows of
what its parent excludes: the rule read inside the other table's subquery, run on rows.
"""

import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.query.compiler import compile_spec
from knoria_core.query.spec import ColumnRef, Measure, Period, QuerySpec, RowsIn

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, run, snapshot, table

JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))

# u2 is a test player: its purchase is not a purchase, and a login of its own is not one.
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
    [column("player_id", "string", "identifier")],
    role="dimension",
    key_columns=["player_id"],
    key_verified=True,
)
LOGINS = table(
    "g.logins",
    [column("login_on", "date", "time"), column("player_id", "string", "identifier")],
)
PURCHASES = table(
    "g.purchases",
    [
        column("paid_on", "date", "time"),
        column("player_id", "string", "identifier"),
        column("amt", "double", "measure"),
    ],
)
# Logins tie to accounts only; purchases tie to accounts and to the players who mark tests.
BOUGHT = snapshot(
    [PLAYERS, ACCOUNTS, LOGINS, PURCHASES],
    [
        join("g.logins", "g.accounts", ("player_id", "player_id")),
        join("g.purchases", "g.accounts", ("player_id", "player_id")),
        join("g.purchases", "g.players", ("player_id", "player_id")),
    ],
)
BOUGHT_ROWS = {
    "g.players": [("u1", "N"), ("u2", "Y"), ("u3", "N")],
    "g.accounts": [("u1",), ("u2",), ("u3",)],
    "g.logins": [(date(2026, 7, 5), "u1"), (date(2026, 7, 5), "u2"), (date(2026, 7, 5), "u3")],
    "g.purchases": [(date(2026, 7, 6), "u1", 10.0), (date(2026, 7, 6), "u2", 10.0)],
}


@pytest.mark.parametrize("present, players", [(True, 1), (False, 2)])
def test_rows_elsewhere_lose_only_the_rows_their_parent_excludes(present, players):
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="g.logins", column="player_id", aggregation="count_distinct", label="접속자"
            )
        ],
        rows_in=[RowsIn(table="g.purchases", present=present)],
        period=JULY,
    )
    # u1 bought; u2's purchase is a test player's; u3 bought nothing.
    assert run(BOUGHT, spec, BOUGHT_ROWS) == [(players,)]


RETURNS_ROWS = {
    "g.players": [("u1", "N"), ("u2", "N"), ("u3", "Y")],
    "g.logins": [
        (date(2026, 7, 5), "u1"),
        (date(2026, 7, 5), "u2"),
        (date(2026, 7, 5), "u3"),
        (date(2026, 8, 5), "u1"),
        (date(2026, 8, 5), "u3"),
    ],
}


@pytest.mark.parametrize("newest", ["2026-08-31", "2026-08-15"])
def test_players_back_a_month_later_leave_out_only_the_test_players(newest):
    logins = LOGINS.model_copy(update={"newest_date": newest})
    returns = snapshot(
        [PLAYERS, logins], [join("g.logins", "g.players", ("player_id", "player_id"))]
    )
    back = RowsIn(
        table="g.logins",
        date="login_on",
        of=ColumnRef(table="g.logins", column="login_on"),
        grain="month",
        after=1,
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="g.logins", column="player_id", aggregation="count_distinct", label="7월"
            ),
            Measure(
                table="g.logins",
                column="player_id",
                aggregation="count_distinct",
                label="8월 복귀",
                rows_in=[back],
            ),
        ],
        period=JULY,
    )
    # u3 is a test player, out of both: u1 and u2 in July, u1 back in August.
    assert run(returns, spec, RETURNS_ROWS) == [(2, 1)]
    partial = any("2026-08-15까지만" in n.text for n in compile_spec(returns, spec).notes)
    assert partial == (newest == "2026-08-15")
