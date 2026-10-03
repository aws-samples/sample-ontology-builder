"""A window's anchor picked by a condition on a table its anchor's table reaches (customer
eval patch_before_after on 6.1: "the patch of game X" by the game's name) is a plan-only
construct (window.anchor_joined): phase 1 reads anchor conditions on the anchor's own
table only, so it refused, and a later path answered wrongly; the plan reads the
condition through the join and answers it."""

import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.query.compiler import CompileError, compile_spec
from knoria_core.query.plan_only import plan_only
from knoria_core.query.spec import ColumnRef, Condition, Measure, QuerySpec, Window

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import execute
from oracle.generator import RandomChooser, _col, _join, _table, world

GAMES = _table(
    "g.games",
    [_col("game_id", "string", "identifier"), _col("game_name", "string", "attribute")],
    role="dimension",
    key_columns=["game_id"],
    key_verified=True,
)
PATCHES = _table(
    "g.patches",
    [_col("game_id", "string", "identifier"), _col("release_date", "date", "time")],
)
SESSIONS = _table(
    "g.sessions",
    [
        _col("game_id", "string", "identifier"),
        _col("session_date", "date", "time"),
        _col("minutes", "double", "measure"),
    ],
)
SNAPSHOT = world(RandomChooser(0)).snapshot.model_copy(
    update={
        "tables": [GAMES, PATCHES, SESSIONS],
        "joins": [
            _join("g.patches", "g.games", [("game_id", "game_id")], True),
            _join("g.sessions", "g.games", [("game_id", "game_id")], True),
        ],
        "metrics": [],
    }
)
ROWS = {
    "g.games": [("1", "Alpha"), ("2", "Beta")],
    "g.patches": [("1", date(2026, 7, 10)), ("2", date(2026, 7, 20))],
    "g.sessions": [
        ("1", date(2026, 7, 5), 10.0),  # Alpha, within 7 days before its patch
        ("1", date(2026, 7, 15), 30.0),  # Alpha, after it
        ("2", date(2026, 7, 5), 99.0),  # Beta: its own patch is not the one picked
    ],
}


def before_alpha_patch() -> QuerySpec:
    window = Window(
        column=ColumnRef(table="g.sessions", column="session_date"),
        anchor=ColumnRef(table="g.patches", column="release_date"),
        anchor_pick="latest",
        anchor_filters=[Condition(table="g.games", column="game_name", op="=", value="Alpha")],
        per="g.games",
        start_days=-7,
        end_days=0,
    )
    return QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="g.sessions", aggregation="sum", column="minutes", label="n", window=window
            )
        ],
    )


def test_an_anchor_picked_through_its_table_s_parent_is_the_plan_s_alone():
    spec = before_alpha_patch()
    assert plan_only(spec) == "window.anchor_joined"
    with pytest.raises(CompileError, match=r"^\[spec\.plan_only\] window\.anchor_joined"):
        compile_spec(SNAPSHOT, spec)
    # Alpha's patch is 07-10: its sessions 07-03..07-09 sum 10; Beta has no Alpha patch.
    rows, _, _ = execute(SNAPSHOT, spec, ROWS, "plan")
    assert [tuple(r) for r in rows] == [(10.0,)]


def test_an_anchor_condition_on_the_anchor_s_own_table_is_phase_1_s_as_before():
    spec = before_alpha_patch()
    own = spec.measures[0].window.model_copy(  # type: ignore[union-attr]
        update={
            "anchor_filters": [Condition(table="g.patches", column="game_id", op="=", value="1")]
        }
    )
    spec = spec.model_copy(
        update={"measures": [spec.measures[0].model_copy(update={"window": own})]}
    )
    assert plan_only(spec) is None
