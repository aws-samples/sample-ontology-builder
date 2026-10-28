from core.knowledge.edit import TermAdd, apply_change
from core.query.terms import term_from_option

from .default_scope_lookup import (
    GOLD_ALL,
    GOLD_OURS,
    KNOWN,
    TODAY,
    WORLD,
    question,
    reading,
)
from .model import Case
from .runner import database, run_answer


def case(serial: str) -> Case:
    return Case(
        "default_scope_lookup",
        question(serial),
        "row_list",
        "2026-10-28 eval: a serial of another customer answered empty under the default",
        KNOWN,
        (reading(serial),),
        (WORLD,),
        GOLD_ALL.format(serial=serial),
        (),
        ("text", "text"),
        today=TODAY,
    )


def gold(serial: str, sql: str) -> list[list[str]]:
    with database(case(serial), WORLD) as db:
        return [list(r) for r in db.execute(sql.format(serial=serial)).fetchall()]


def test_the_gold_tells_the_readings_apart():
    assert gold("SN-ELSEWHERE-01", GOLD_OURS) == []
    assert gold("SN-ELSEWHERE-01", GOLD_ALL) == [["SN-ELSEWHERE-01", "M-100"]]
    assert gold("SN-ELSEWHERE-03", GOLD_ALL) == []


def test_another_customer_s_entity_is_asked_back_then_answered_as_picked():
    serial = "SN-ELSEWHERE-01"
    asked, executed, _ = run_answer(case(serial), WORLD, reading(serial))
    assert asked.status == "needs_clarification", (asked.message, asked.fallthrough)
    ours, every = asked.clarification.options
    assert ours.description.endswith(f"{len(gold(serial, GOLD_OURS))}건")
    assert every.description.endswith(f"{len(gold(serial, GOLD_ALL))}건")
    assert asked.rows == [] and not asked.sql
    assert executed[-1].startswith("SELECT COUNT(*)") and "cust-a" not in executed[-1]
    term = term_from_option(
        asked.clarification, every, source="conversation:c1", added_by="answer-suite"
    )
    picked = apply_change(KNOWN, TermAdd(term=term))
    given, _, _ = run_answer(case(serial), WORLD, reading(serial), snapshot=picked)
    assert given.status == "answered", (given.message, given.fallthrough)
    assert given.rows == gold(serial, GOLD_ALL)


def test_an_entity_the_rules_leave_out_is_answered_empty():
    serial = "SN-ELSEWHERE-03"
    given, _, _ = run_answer(case(serial), WORLD, reading(serial))
    assert given.status == "answered" and given.rows == gold(serial, GOLD_ALL) == []


def test_the_asker_s_own_entity_is_answered():
    serial = "SN-OURS-000002"
    given, _, _ = run_answer(case(serial), WORLD, reading(serial))
    assert given.status == "answered" and given.rows == gold(serial, GOLD_OURS)
