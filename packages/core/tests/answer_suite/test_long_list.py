import pytest

from core.analysis.athena import QueryFailed
from core.query.result_claims import count_held
from core.query.spec import ROWS_SHOWN

from .long_list import CASE, READING, WORLDS
from .runner import database, run_answer


@pytest.mark.parametrize("world", WORLDS, ids=lambda w: w.name)
def test_the_gold_counts_more_rows_than_an_answer_shows(world):
    with database(CASE, world) as db:
        (count,) = db.execute(CASE.gold_sql).fetchone()
    assert (count,) == world.expected[0] and count > ROWS_SHOWN


@pytest.mark.parametrize("world", WORLDS, ids=lambda w: w.name)
def test_a_list_cut_at_the_rows_shown_says_how_many_there_are(world):
    result, executed, _ = run_answer(CASE, world, READING)
    (total,) = world.expected[0]
    assert result.status == "answered", (result.message, result.fallthrough)
    assert len(result.rows) == ROWS_SHOWN
    # Counted over the same rows: the same filter, no cap, no order.
    assert result.total_rows == total
    counted = executed[-1]
    assert counted.startswith("SELECT COUNT(*)") and "LIMIT" not in counted.upper()
    codes = [n.code for n in result.notes]
    assert "answer.truncated" in codes and "answer.rows_uncounted" not in codes
    said = next(n.text for n in result.notes if n.code == "answer.rows_counted")
    assert f"{total:,}" in said and f"{ROWS_SHOWN:,}" in said
    # Words saying the rows shown as the count say the total.
    shown = f"단말이 {ROWS_SHOWN:,}건입니다."
    held = count_held(shown, [(len(result.rows), result.total_rows)])
    assert held == f"단말이 {total:,}건입니다."


def test_a_count_that_does_not_run_says_more_than_the_rows_shown():
    world = WORLDS[0]
    with database(CASE, world) as db:
        from trino_duckdb import to_duckdb

        from core.analysis.athena import QueryResult
        from core.query.answer import answer

        from .runner import ScriptedModel

        def run_sql(_table, sql, *_args, **_kwargs):
            if sql.startswith("SELECT COUNT(*)"):
                raise QueryFailed("scan cap")
            found = db.execute(to_duckdb(sql))
            return QueryResult(
                [c[0] for c in found.description],
                [[None if v is None else str(v) for v in row] for row in found.fetchall()],
                0,
            )

        result = answer(
            CASE.question,
            CASE.snapshot.model_copy(deep=True),
            client=ScriptedModel(READING),
            model_id="answer-suite-scripted",
            run_sql=run_sql,
            today=CASE.today,
            check=False,
        )
    assert result.status == "answered" and len(result.rows) == ROWS_SHOWN
    assert result.total_rows is None
    said = next(n.text for n in result.notes if n.code == "answer.rows_uncounted")
    assert f"{ROWS_SHOWN:,}행보다 많" in said
    assert count_held("단말이 **1,000건**입니다.", [(ROWS_SHOWN, None)]) == (
        "단말이 **1,000건 이상**입니다."
    )
