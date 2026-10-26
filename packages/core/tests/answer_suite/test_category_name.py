from decimal import Decimal
from types import SimpleNamespace

import pytest

from .category_name import CASE, FALLBACK, WORLDS, MissingWinnerName, check_winner, run
from .runner import database, same_table


@pytest.mark.parametrize("world", WORLDS, ids=lambda w: w.name)
def test_category_gold_requires_the_name_as_well_as_the_count(world):
    with database(CASE, world) as db:
        named = db.execute(CASE.gold_sql).fetchall()
        unnamed = db.execute(FALLBACK).fetchall()
    assert same_table(named, world.expected, CASE.columns)
    assert unnamed[0][-1] == world.expected[0][-1]
    assert not same_table(unnamed, world.expected, CASE.columns)


@pytest.mark.parametrize("world", WORLDS, ids=lambda w: w.name)
def test_category_answer_counts_the_real_rows(world):
    result, executed = run(world)
    assert result.status == "answered", (result.message, result.fallthrough)
    assert executed and len(result.rows) == 1
    assert Decimal(str(result.rows[0][-1])) == world.expected[0][-1]


@pytest.mark.xfail(
    strict=True,
    raises=MissingWinnerName,
    reason=(
        "Pagila v4 result-name regression: correct count but no category name; "
        "remove this mark when fixed"
    ),
)
@pytest.mark.parametrize("world", WORLDS, ids=lambda w: w.name)
def test_top_category_returns_name_and_count(world):
    result, _ = run(world)
    check_winner(result, world)


def test_known_failure_does_not_hide_an_incorrect_count():
    result = SimpleNamespace(status="answered", rows=[["1", "8087"]], message="", fallthrough=[])
    with pytest.raises(AssertionError) as raised:
        check_winner(result, WORLDS[0])
    assert not isinstance(raised.value, MissingWinnerName)


def test_complete_named_result_satisfies_the_same_assertion():
    result = SimpleNamespace(
        status="answered", rows=[["1", "New", "8088"]], message="", fallthrough=[]
    )
    check_winner(result, WORLDS[0])
