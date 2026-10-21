"""Why a linked question did not answer decides whether it is linked wider (replanning):
a run the review doubted, or one that came back empty, is not a gap in the knowledge; a
path saying what it needs is not among its tables is. A widened retry's prompt is kept
within its budget, the least relevant tables left out first."""

import sys
from dataclasses import replace
from pathlib import Path

import pytest

from core.query import intent, linking, trim
from core.query.answer import Answer, Refusal
from core.query.context import ContextTooLarge
from core.query.path import Fallthrough
from core.query.replanning import repair_for, within_budget

sys.path.insert(0, str(Path(__file__).parent))
from test_linking import KNOWLEDGE


def found(*failures: tuple[str, str, str], refusal: str = "") -> Answer:
    return Answer(
        question="q",
        status="not_answerable",
        knowledge_version=1,
        fallthrough=[
            Fallthrough(engine=engine, kind=kind, reason="", sql=sql)
            for engine, kind, sql in failures
        ],
        refusal=Refusal(code=refusal) if refusal else None,
    )


def test_a_run_the_review_doubted_is_read_again_not_linked_wider():
    # The QuerySpec ran and was doubted, Ontop failed, the direct SQL came back empty.
    doubted = found(
        ("queryspec", "doubted", "SELECT 1"),
        ("ontop", "failed", ""),
        ("direct", "empty", "SELECT 2"),
    )
    repair = repair_for(KNOWLEDGE, doubted)
    assert not repair.widen and not repair.terminal and repair.kept == "expressed"
    gated = found(("queryspec", "doubted", "SELECT 1"), refusal="review.condition_missing")
    assert repair_for(KNOWLEDGE, gated).kept == "expressed"


def test_an_empty_result_after_a_run_is_not_linked_wider():
    repair = repair_for(KNOWLEDGE, found(("direct", "empty", "SELECT 2")))
    assert not repair.widen and repair.kept == "expressed"


def test_a_failure_that_says_nothing_of_the_tables_is_not_linked_wider():
    repair = repair_for(KNOWLEDGE, found(("ontop", "failed", "")))
    assert not repair.widen and repair.kept == "failed"


@pytest.mark.parametrize(
    "answer",
    [
        # The spec said what the question names is not among the tables it was shown.
        found(("queryspec", "not_answerable", "")),
        # A later path said so after a doubted run.
        found(("queryspec", "doubted", "SELECT 1"), ("direct", "not_answerable", "")),
        # The compiler knows no table, or no column, of that name.
        found(("queryspec", "failed", ""), refusal="table.unknown"),
        found(("queryspec", "failed", ""), refusal="column.unknown"),
    ],
)
def test_a_real_miss_is_linked_wider(answer):
    repair = repair_for(KNOWLEDGE, answer)
    assert repair.widen and not repair.kept


def test_the_data_s_own_refusal_stays_terminal():
    repair = repair_for(KNOWLEDGE, found(("queryspec", "data", ""), refusal="data.join_unmet"))
    assert repair.terminal and not repair.widen


def linked(tables, ranked=()):
    return linking.Linked(
        frozenset(tables), linking.tier0(KNOWLEDGE), linking.MOST, question="접속 수", ranked=ranked
    )


def at_most(count):
    """A path whose prompt fits only `count` tables."""

    def fit(shown):
        if len(shown._linked.tables) > count:
            raise ContextTooLarge("intent", count + 1, count)

    return fit


def test_a_widened_retry_within_its_budget_is_sent_whole():
    first = linked({"dw.events"})
    wider = linked({"dw.events", "dw.users", "dw.sales"}, ranked=("dw.sales",))
    kept, left_out = within_budget(KNOWLEDGE, first, wider, [at_most(9)], 1000)
    assert kept.tables == wider.tables and left_out == 0 and kept.budget == 1000


def test_an_oversize_expansion_keeps_the_first_tables_and_the_most_relevant_added():
    first = linked({"dw.events"})
    wider = linked(
        {"dw.events", "dw.users", "dw.sales", "meta.codes", "dw.daily"},
        ranked=("meta.codes", "dw.daily", "dw.sales"),
    )
    kept, left_out = within_budget(KNOWLEDGE, first, wider, [at_most(3)], 1000)
    # The first tables and the two ranked first; the rest left out.
    assert kept.tables == {"dw.events", "meta.codes", "dw.daily"}
    assert left_out == 2  # dw.sales, then dw.users


def test_an_expansion_none_of_which_fits_is_not_asked():
    first = linked({"dw.events", "dw.users"})
    wider = linked({"dw.events", "dw.users", "dw.sales"})
    assert within_budget(KNOWLEDGE, first, wider, [at_most(1)], 1000) is None


def test_a_trimmed_retry_s_real_prompt_is_within_its_budget():
    first = linked({"dw.events"})
    every = frozenset(t.id for t in KNOWLEDGE.tables)
    wider = linked(every, ranked=tuple(sorted(every - {"dw.events"})))

    def size(tables):
        """The intent prompt's tokens for `tables`, cut as far as it is cut."""
        try:
            intent.fitted_catalog(
                linking.linked(KNOWLEDGE, replace(wider, tables=tables, budget=1))
            )
        except ContextTooLarge as error:
            return error.tokens
        raise AssertionError("fits in one token")

    # A budget the first table fits in and every table does not.
    budget = (size(first.tables) + size(every)) // 2
    kept, left_out = within_budget(KNOWLEDGE, first, wider, [intent.fitted_catalog], budget)
    assert "dw.events" in kept.tables and left_out > 0 and kept.tables < every
    # What the retry sends is fitted toward its budget, everything around it counted.
    assert size(kept.tables) <= budget < trim.TARGET_TOKENS
    intent.fitted_catalog(linking.linked(KNOWLEDGE, kept))
    with pytest.raises(ContextTooLarge):
        intent.fitted_catalog(linking.linked(KNOWLEDGE, replace(kept, tables=every)))
