"""Figures of two tables met on a breakdown keep the breakdown's type (B2, 6.1): a level
(a number) or a flag (a boolean) shown as text sorted and formatted as text ('10' before
'9'). The groups are still met NULL-safely as text; the column shown is the column's."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, join, loaded, snapshot, table

from knoria_core.query.compiler import compile_spec
from knoria_core.query.spec import Dimension, Measure, QuerySpec

PLAYERS = table(
    "m.players",
    [
        column("player_id", "string", "identifier"),
        column("level", "bigint", "attribute"),
        column("vip", "boolean", "attribute"),
    ],
    role="dimension",
    key_columns=["player_id"],
    key_verified=True,
)
PAY = table(
    "m.pay", [column("player_id", "string", "identifier"), column("amt", "double", "measure")]
)
LOGINS = table("m.logins", [column("player_id", "string", "identifier")])
KNOWN = snapshot(
    [PLAYERS, PAY, LOGINS],
    [
        join("m.pay", "m.players", ("player_id", "player_id")),
        join("m.logins", "m.players", ("player_id", "player_id")),
    ],
)
ROWS = {
    "m.players": [("p1", 9, True), ("p2", 10, False)],
    "m.pay": [("p1", 1.0), ("p2", 2.0)],
    "m.logins": [("p1",), ("p2",), ("p2",)],
}


def test_a_breakdown_of_two_tables_figures_keeps_its_column_s_type():
    for by in ("level", "vip"):
        spec = QuerySpec(
            answerable=True,
            measures=[
                Measure(table="m.pay", aggregation="sum", column="amt", label="매출"),
                Measure(table="m.logins", aggregation="count", label="접속"),
            ],
            dimensions=[Dimension(table="m.players", column=by, label=by)],
        )
        rows = _ran(loaded(KNOWN, ROWS), compile_spec(KNOWN, spec).sql)
        kinds = {type(r[0]) for r in rows}
        assert kinds == ({int} if by == "level" else {bool}), (by, kinds)
