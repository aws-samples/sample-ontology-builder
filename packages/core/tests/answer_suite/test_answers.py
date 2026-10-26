import pytest

from .cases import CASES
from .runner import database, run_answer, same_table


@pytest.mark.parametrize(
    "case,world",
    [(c, w) for c in CASES for w in c.worlds],
    ids=[f"{c.name}/{w.name}" for c in CASES for w in c.worlds],
)
def test_gold_is_independent_and_executable(case, world):
    with database(case, world) as db:
        rows = db.execute(case.gold_sql).fetchall()
    assert same_table(rows, world.expected, case.columns), (
        case.name,
        world.name,
        rows,
        world.expected,
    )


@pytest.mark.parametrize(
    "case,world,reading",
    [(c, w, r) for c in CASES for w in c.worlds for r in c.readings],
    ids=[f"{c.name}/{w.name}/{r.name}" for c in CASES for w in c.worlds for r in c.readings],
)
def test_answer_path(case, world, reading):
    result, sql, calls = run_answer(case, world, reading)
    context = (
        f"{case.name}/{world.name}/{reading.name}\nstatus={result.status}"
        f"\nmessage={result.message}\nexpected={world.expected}\nrows={result.rows}\nsql={sql}"
    )
    assert result.status == "answered", context
    assert result.engine == "queryspec", context
    assert len(result.columns) == len(case.columns), context
    assert calls > 0 and sql, context
    assert same_table(result.rows, world.expected, case.columns), context


@pytest.mark.parametrize(
    "case,wrong",
    [(c, w) for c in CASES for w in c.wrong_answers],
    ids=[f"{c.name}/{w.name}" for c in CASES for w in c.wrong_answers],
)
def test_databases_discriminate_plausible_wrong_answers(case, wrong):
    collisions, witnesses = [], []
    for world in case.worlds:
        with database(case, world) as db:
            # A SQL error is a broken test fixture, never a distinguishing witness.
            rows = db.execute(wrong.sql).fetchall()
        (collisions if same_table(rows, world.expected, case.columns) else witnesses).append(
            world.name
        )
    assert collisions, f"{wrong.name} needs a database where ordinary execution would falsely pass"
    assert witnesses, f"{wrong.name} survived every database in {case.name}"
