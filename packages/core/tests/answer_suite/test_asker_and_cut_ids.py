from datetime import UTC, datetime

import pytest

from core.knowledge.edit import TermAdd, apply_change
from core.query.asker import asked_as_person, stated_asker
from core.query.terms import term_from_option

from .asker_and_cut_ids import ASKER, CUT, CUT_SERIAL, PERSONA, PERSONA_GOLD
from .runner import database, run_answer, same_table

WORLD = PERSONA.worlds[0]


def _as_person(snapshot):
    # The question runner sets who the person said they are (Question.asked_as).
    with asked_as_person(stated_asker(PERSONA.question)):
        found, _, _ = run_answer(PERSONA, WORLD, PERSONA.readings[0], snapshot=snapshot)
    return found


def _picked(asked, index):
    term = term_from_option(
        asked.clarification, asked.clarification.options[index],
        source="conversation:c1", added_by="alice",
    )  # fmt: skip
    return apply_change(
        PERSONA.snapshot, TermAdd(term=term.model_copy(update={"added_at": datetime.now(UTC)}))
    )


def test_the_persona_gold_counts_ours_and_every_customer_apart():
    with database(PERSONA, WORLD) as db:
        ours = db.execute(PERSONA_GOLD["ours"]).fetchall()
        every = db.execute(PERSONA_GOLD["all"]).fetchall()
    assert [ours[0], every[0]] == list(WORLD.expected)


def test_who_the_person_said_they_are_is_asked_back_with_each_figure():
    (ours,), (every,) = WORLD.expected
    assert stated_asker(PERSONA.question) == ASKER
    asked = _as_person(PERSONA.snapshot)
    assert asked.status == "needs_clarification", (asked.message, asked.fallthrough)
    assert asked.clarification.term == ASKER and not asked.rows
    mine, whole = asked.clarification.options
    assert mine.description.endswith(str(ours)) and whole.description.endswith(str(every))
    # Each pick answers its own reading; the default lifted only when picked, and said.
    for index, expected in ((0, ours), (1, every)):
        answered = _as_person(_picked(asked, index))
        assert answered.status == "answered", (answered.message, answered.fallthrough)
        assert answered.rows == [[str(expected)]]
    lifted = _as_person(_picked(asked, 1))
    assert "scope.default_filter_chosen_all" in [n.code for n in lifted.notes]


def test_no_one_said_keeps_the_default_never_widened():
    (ours,), _ = WORLD.expected
    found, _, _ = run_answer(PERSONA, WORLD, PERSONA.readings[0])
    assert found.status == "answered" and found.rows == [[str(ours)]]


@pytest.mark.parametrize("world", CUT_SERIAL.worlds, ids=lambda w: w.name)
def test_the_cut_serial_gold_matches_the_hand_rows(world):
    with database(CUT_SERIAL, world) as db:
        rows = db.execute(CUT_SERIAL.gold_sql).fetchall()
    assert same_table(rows, world.expected, CUT_SERIAL.columns)


def test_one_value_begun_is_answered_and_the_reading_said():
    world = CUT_SERIAL.worlds[0]
    found, _, _ = run_answer(CUT_SERIAL, world, CUT_SERIAL.readings[0])
    assert found.status == "answered", (found.message, found.fallthrough)
    assert same_table(found.rows, world.expected, CUT_SERIAL.columns)
    said = next(n for n in found.notes if n.code == "answer.prefix_read_one")
    assert CUT in said.text and world.expected[0][0] in said.text


def test_several_values_begun_are_asked_back_one_option_each():
    world = CUT_SERIAL.worlds[1]
    found, _, _ = run_answer(CUT_SERIAL, world, CUT_SERIAL.readings[0])
    assert found.status == "needs_clarification", (found.message, found.fallthrough)
    assert found.clarification.term == f"{CUT}…" and not found.rows
    assert sorted(o.label for o in found.clarification.options) == sorted(
        row[0] for row in world.expected
    )


def test_a_path_writing_its_own_sql_asks_the_same_for_who_the_person_said_they_are():
    """The QuerySpec path does not answer; a later path's SQL held to the default finds
    rows (not empty, no value looked up): asked all the same, as the person said who they
    are; picked "every customer", the default is lifted before the path reads."""
    from trino_duckdb import to_duckdb

    from core.analysis.athena import QueryResult
    from core.query.answer import answer
    from core.query.path import Path, PathAnswer

    (ours,), (every,) = WORLD.expected
    held = "SELECT count(*) AS n FROM demo.devices WHERE customer_id = 'c-001'"
    whole = "SELECT count(*) AS n FROM demo.devices"
    cannot = PERSONA.readings[0].spec.model_copy(
        update={"answerable": False, "measures": [], "unsupported": "재집계", "reason": "x"}
    )
    read = []

    def asked(snapshot):
        with database(PERSONA, WORLD) as db:

            def run_sql(_table, sql, *_args, **_kwargs):
                found = db.execute(to_duckdb(sql))
                return QueryResult(
                    [c[0] for c in found.description],
                    [[None if v is None else str(v) for v in r] for r in found.fetchall()],
                    0,
                )

            def direct(_q, seen, _p):
                lifted = not any(t.default_filter for t in seen.terms)
                read.append(lifted)
                sql = whole if lifted else held
                found = run_sql(None, sql)
                return PathAnswer(status="answered", sql=sql, columns=["n"], rows=found.rows)

            from .model import Reading
            from .runner import ScriptedModel

            with asked_as_person(ASKER):
                return answer(
                    "단말은 모두 몇 대야?", snapshot.model_copy(deep=True),
                    client=ScriptedModel(Reading("cannot", cannot)), model_id="m",
                    run_sql=run_sql, today=PERSONA.today, check=False,
                    later=[Path("direct", direct)],
                )  # fmt: skip

    first = asked(PERSONA.snapshot)
    assert first.status == "needs_clarification", (first.message, first.fallthrough)
    assert first.clarification.term == ASKER
    mine, whole_option = first.clarification.options
    assert mine.description.endswith(str(ours)) and whole_option.description.endswith(str(every))
    picked = asked(_picked(first, 1))
    assert picked.status == "answered" and picked.rows == [[str(every)]], picked.fallthrough
    assert read[-1] is True
    assert "scope.default_filter_chosen_all" in [n.code for n in picked.notes]
