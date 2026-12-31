"""§5.2 item 2 for the plan compiler, on the shapes it plans (M1: one table and its
parents; M2: the figures made from its aggregated ones): every generated spec of those
shapes is a coded refusal or answers as the interpreter counts.

    KNORIA_ORACLE=1 KNORIA_ORACLE_EXAMPLES=10000 mise exec -- uv run pytest \\
        packages/core/tests/oracle/test_plan_differential.py -m oracle -s

A shape it does not plan yet is `unplanned`, neither a refusal nor a difference.

KNOWN: the differences left are the interpreter's, not the plan's, each named with why.
"""

import os
import re
from collections import Counter

import pytest

from core.query.parent_figures import parent_over_child
from core.query.plan import compile_plan
from core.query.settle import by_sense
from core.query.spec import Condition, Dimension, Measure
from oracle.engine import differ
from oracle.generator import (
    ACROSS_KINDS,
    APART_KINDS,
    APPLIED_KINDS,
    BESIDE_STATE_KINDS,
    BEYOND_KINDS,
    CHAIN_KINDS,
    COMBINED_SHAPES,
    CONDITION_KINDS,
    CONDITION_REFUSED,
    DAY_SENSE_KINDS,
    DAYS_SAID_KINDS,
    DECIMALS_KINDS,
    DIGITS_KINDS,
    ELAPSED_KINDS,
    EXPRESSION_KINDS,
    FORMULA_KINDS,
    FOUND_KINDS,
    GAP_OWN_KINDS,
    GIVEN_KINDS,
    INNER_KINDS,
    JOIN_DAY_KINDS,
    KEPT_AS,
    LAST_ROW_KINDS,
    LIST_KINDS,
    MADE_KINDS,
    MEDIAN_KINDS,
    ONE_ROW_KINDS,
    OVER_CONDITION_KINDS,
    OVERALL_KINDS,
    OWN_BUCKET_KINDS,
    PARENT_DATE_KINDS,
    PAY,
    PAY_COPY,
    PLAYERS,
    RANK_KINDS,
    RATIO_CASES,
    RATIO_UNSUPPORTED,
    ROLE_KINDS,
    ROUNDED_KINDS,
    ROW_PICK_KINDS,
    SAME_ROWS_KINDS,
    SENSE_KINDS,
    SHAPES,
    SPANNED_KINDS,
    SPREAD_KINDS,
    STEP_KINDS,
    TIED_ROWS_KINDS,
    TOP_SHARE_KINDS,
    UNSPANNED_KINDS,
    WHEN_MISSING_KINDS,
    RandomChooser,
    _time_column,
    across_example,
    applied_example,
    beside_state_example,
    beyond_example,
    chain_example,
    code_set_example,
    condition_example,
    day_sense_example,
    days_said_example,
    decimals_example,
    digits_example,
    elapsed_example,
    expression_example,
    first_value_over_example,
    formula_example,
    found_example,
    gap_own_example,
    given_example,
    identity_example,
    inner_example,
    joined_day_example,
    last_row_example,
    list_example,
    listed_sense_example,
    made_example,
    median_example,
    one_row_example,
    over_condition_example,
    over_example,
    overall_example,
    own_bucket_example,
    parent_date_example,
    partitioned_example,
    population_example,
    ranged_example,
    rank_example,
    ratio_draws,
    role_example,
    rostered_blank_example,
    rostered_example,
    rostered_over_two_example,
    rostered_role_example,
    rostered_unlisted_example,
    rounded_example,
    row_pick_example,
    same_rows_example,
    sense_example,
    shaped_example,
    spanned_example,
    spread_example,
    step_example,
    tied_rows_example,
    top_share_example,
    typed_world,
    unspanned_example,
    unsupported_ratio_example,
    when_missing_example,
)
from oracle.interpreter import TODAY, Undefined, _read_sense, interpret
from oracle.known import known
from oracle.plan_survey import survey_subset
from oracle.test_role_generator import (
    TIED,
    its_tie,
    named_by_one_or_two,
    named_by_two_alike,
    names_each_code,
    says_what_it_followed,
    says_whose_rows,
    tied_or_refused,
    told_so,
)

ON = os.environ.get("KNORIA_ORACLE") == "1"
N = int(os.environ.get("KNORIA_ORACLE_EXAMPLES", "1000"))
SEED = int(os.environ.get("KNORIA_ORACLE_SEED", "0"))

pytestmark = [
    pytest.mark.oracle,
    pytest.mark.skipif(not ON, reason="the oracle runs with KNORIA_ORACLE=1"),
]


def _known(ex, out) -> str | None:
    """A difference whose cause is the interpreter's reading, not the plan's, or a class
    ruled and scheduled (oracle/known.py)."""
    named = known(ex, out)
    if named:
        return named
    if out.kind == "compiled_undefined" and out.undefined == "time.ambiguous":
        # §2.1: a dated partition is the meaning of a period only when the table has no
        # other date; the interpreter counts the partition key among the candidates
        # (resolve_time: every time column), so a table of a partition key and one event
        # date is ambiguous to it and not to the design.
        pay = ex.world.snapshot.table("o.pay")
        dates = [c.name for c in pay.columns if c.role == "time" and not c.partition_key]
        if pay.temporal_partition_keys and len(dates) == 1:
            return "interpreter: the partition key is a candidate date (§2.1 says it is not)"
    return None


@pytest.fixture(scope="module")
def surveyed():
    s = survey_subset(N, SEED)
    print()
    print(s.report())
    causes: Counter = Counter()
    for _, ex, plan in s.failures:
        if plan.kind in ("mismatch", "compiled_undefined", "crash"):
            said = _known(ex, plan) or plan.kind + " " + plan.detail[:70]
            causes[f"plan: {said}"] += 1
    print("differences by cause:")
    for cause, n in causes.most_common():
        print(f"  {n:>5}  {cause}")
    return s


def test_every_single_table_spec_is_refused_or_answers_as_the_interpreter_counts(surveyed):
    unknown = [
        (seed, plan.kind, plan.detail)
        for seed, ex, plan in surveyed.failures
        if plan.kind in ("mismatch", "compiled_undefined", "crash") and not _known(ex, plan)
    ]
    assert not unknown, unknown[:5]


def test_generated_ratios_answer_as_the_interpreter_counts():
    """Explicit and automatic denominator populations must actually compile and agree."""
    kinds: Counter = Counter()
    features: Counter = Counter()
    wrong = []
    n = max(len(RATIO_CASES), N // 5)
    for seed, ex in ratio_draws(n, SEED):
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        features.update(ex.features)
        if out.kind != "match":
            wrong.append((seed, out.kind, out.detail[:200]))
    print("ratio populations:", dict(kinds))
    print("ratio coverage:", dict(sorted(features.items())))
    assert not wrong, wrong[:5]
    assert kinds["match"] == n  # Unplanned/refused draws never count as coverage.
    assert all(features[f"ratio.scope.{s}"] for s in ("automatic", "all_rows", "defined_rows"))


def test_unsupported_generated_ratio_populations_are_not_counted_as_answers():
    wrong = []
    for i in range(max(len(RATIO_UNSUPPORTED) * 3, N // 100)):
        kind = RATIO_UNSUPPORTED[i % len(RATIO_UNSUPPORTED)]
        ex = unsupported_ratio_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        if out.kind != "unplanned" or out.undefined != "denominator_scope.unsupported":
            wrong.append((i, kind, out.kind, out.detail[:200], out.undefined))
    assert not wrong, wrong[:5]


def test_explicit_relationships_answer_as_the_interpreter_follows_each_role():
    wrong = []
    for i in range(max(50, N // 20)):
        kind = ROLE_KINDS[i % len(ROLE_KINDS)]
        ex = role_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        if out.kind != "match":
            wrong.append((i, kind, out.kind, out.detail[:200]))
    assert not wrong, wrong[:5]


def test_relationships_told_to_reach_one_row_answer_as_the_interpreter_follows_another():
    """Definition table path.same_rows: named or not, of them all; asked about where the
    knowledge does not say it of every one of them as they are."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 5)
    for i in range(n):
        kind = SAME_ROWS_KINDS[1 + i // 2 % (len(SAME_ROWS_KINDS) - 1)] if i % 2 else "one"
        ex = same_rows_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        said = out.undefined if out.kind == "refused_both" else out.kind
        kinds[f"{kind}: {said}"] += 1
        if not told_so(ex, kind, out):
            wrong.append((i, kind, out.kind, out.refusal, out.detail[:200]))
        elif not says_what_it_followed(ex):
            wrong.append((i, kind, "not said", "", ""))
        elif not names_each_code(ex, out):
            wrong.append((i, kind, "named another's", "", str(out.named)[:200]))
        kinds[f"{kind}: named"] += bool(out.named)
    print("same rows:", dict(sorted(kinds.items())))
    assert not wrong, wrong[:5]
    # Half of them are of the kind "one": about 85 of a hundred answer, 14 with a name.
    assert kinds["one: match"] >= n // 3 and kinds["one: named"] >= n // 40


def test_every_thing_reached_by_two_relationships_that_are_one_answers_as_the_interpreter_counts():
    """Definition tables roster.every and path.same_rows: the things a breakdown asks every
    one of, each reference by either of two relationships that are one or by none named. A
    condition by none is about the things shown; one that names the other than the breakdown
    does is about the rows counted."""
    kinds: Counter = Counter()
    wrong = []
    n = max(300, N // 3)
    for i in range(n):
        ex = rostered_role_example(RandomChooser(SEED * 1_000_003 + i))
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash"):
            wrong.append((i, out.kind, out.detail[:200]))
        elif not says_what_it_followed(ex):
            wrong.append((i, "not said", ""))
        elif not names_each_code(ex, out):
            wrong.append((i, "named another's", str(out.named)[:200]))
        kinds["named"] += bool(out.named)
    print("every thing by either:", dict(kinds))
    assert not wrong, wrong[:5]
    assert kinds["match"] >= n * 2 // 5 and kinds["named"] >= n // 20


def test_rows_elsewhere_of_a_subject_named_twice_answer_as_the_interpreter_ties_them():
    """Definition tables rows_in.tie and path.same_rows: by the one the question names of the
    relationships that are one, else by one of them; refused where whose rows they are is not
    known."""
    kinds: Counter = Counter()
    features: Counter = Counter()
    wrong = []
    n = max(len(TIED_ROWS_KINDS) * 30, N // 5)
    for i in range(n):
        kind = (TIED_ROWS_KINDS if i % 2 else TIED)[
            i // 2 % (len(TIED_ROWS_KINDS) if i % 2 else len(TIED))
        ]
        ex = tied_rows_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[f"{kind}: {out.kind}"] += 1
        if not tied_or_refused(kind, out):
            wrong.append((i, kind, out.kind, out.refusal[:80], out.detail[:200]))
        elif not says_whose_rows(ex):
            wrong.append((i, kind, "not said", "", ""))
        elif out.kind == "match":
            features.update(f for f in ex.features if f.startswith("rows_in.tied."))
    print("rows elsewhere tied by one of two:", dict(sorted(kinds.items())))
    print("  of them answered:", dict(sorted(features.items())))
    assert not wrong, wrong[:5]
    uses = ("rows", "measure", "breakdown", "over", "two_tables", "both_sides")
    of = ("of.routes", "of.locations", "of.visits")
    assert all(features[f"rows_in.tied.{f}"] >= n // 40 for f in (*uses, *of)), dict(features)


@pytest.mark.parametrize("kind", APART_KINDS)
def test_tables_that_name_a_player_by_one_column_or_two_answer_as_the_interpreter_ties_them(kind):
    """Definition tables rows_in.tie and point.pick: both by one column of the player's, whichever
    it is, or refused."""
    n = max(100, N // 10)
    apart, alike, wrong = named_by_one_or_two(kind, range(SEED * 1_000_003, SEED * 1_000_003 + n))
    print("named by two columns", kind, dict(apart), "by one", dict(alike))
    assert not wrong, wrong[:5]
    assert apart[its_tie(kind)] >= n // 5 and alike["match"] >= n // 2


@pytest.mark.parametrize("kind", APART_KINDS)
def test_two_columns_measured_to_hold_the_same_values_tie_as_the_interpreter_ties_them(kind):
    """Definition tables rows_in.tie, point.pick, funnel.subject: a player's number is their id."""
    n = max(100, N // 10)
    seeds = range(SEED * 1_000_003, SEED * 1_000_003 + n)
    measured, unmeasured, wrong = named_by_two_alike(kind, seeds)
    print("measured alike", kind, dict(measured), "not measured", dict(unmeasured))
    assert not wrong, wrong[:5]
    assert measured["match"] >= n // 2 and unmeasured[its_tie(kind)] >= n // 5


@pytest.mark.parametrize("kind", FOUND_KINDS)
def test_the_shapes_a_reviewer_s_own_questions_found_answer_as_the_interpreter_counts(kind):
    """What the kinds here did not draw and a review did (2026-12-27): codes no thing has, labels
    by an inner code with a name, the whole beside the month before, a line on a state's months,
    every one of an inner question of two tables."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 5)
    for i in range(n):
        ex = found_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind not in ("match", "refused_both", "uncovered"):
            wrong.append((i, out.kind, out.detail[:200], out.refusal[:80]))
    print("found by a review:", kind, dict(kinds))
    assert not wrong, wrong[:5]
    assert kinds["match"] >= n * 4 // 5, dict(kinds)


def test_rows_in_over_a_range_of_days_answers_as_the_interpreter_counts():
    """Definition table rows_in.range."""
    kinds: Counter = Counter()
    wrong = []
    for i in range(max(200, N // 5)):
        ex = ranged_example(RandomChooser(SEED * 1_000_003 + i))
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print("rows_in ranges:", dict(kinds))
    assert kinds["match"] >= max(200, N // 5) // 2, dict(kinds)
    assert not wrong, wrong[:5]


def test_every_one_of_the_things_of_a_breakdown_answers_as_the_interpreter_counts():
    """Definition table roster.every."""
    kinds: Counter = Counter()
    features: Counter = Counter()
    wrong = []
    n = max(300, N // 4)
    for i in range(n):
        ex = rostered_example(RandomChooser(SEED * 1_000_003 + i))
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind == "match":
            features.update(f for f in ex.features if f.startswith("roster."))
        if out.kind in ("mismatch", "compiled_undefined", "crash"):
            wrong.append((i, out.kind, out.detail[:300]))
    print("every one of the things:", dict(kinds), dict(sorted(features.items())))
    assert not wrong, wrong[:5]
    # About half, a little more or less as the seed draws (249 of 500 on two seeds of five).
    assert kinds["match"] >= n * 2 // 5, dict(kinds)
    # Each way of naming the things is compared, over an inner query and by a tree too.
    assert all(features[f"roster.{f}"] for f in ("player_id", "country", "platform", "over"))


def test_every_one_over_two_tables_figures_answers_as_the_interpreter_counts():
    """Definition table roster.every over an inner query of two tables' figures (D20)."""
    kinds: Counter = Counter()
    features: Counter = Counter()
    wrong = []
    n = max(300, N // 4)
    for i in range(n):
        ex = rostered_over_two_example(RandomChooser(SEED * 1_000_003 + i))
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind == "match":
            features.update(f for f in ex.features if f.startswith("roster."))
        if out.kind in ("mismatch", "compiled_undefined", "crash"):
            wrong.append((i, out.kind, out.detail[:300]))
    print("every one over two tables:", dict(kinds), dict(sorted(features.items())))
    assert not wrong, wrong[:5]
    assert kinds["match"] >= n * 2 // 5, dict(kinds)
    shown = ("player_id", "country", "player_id.country")
    assert all(features[f"roster.over.two.{f}"] for f in shown), dict(features)


def test_every_one_left_empty_where_it_has_no_row_answers_as_the_interpreter_counts():
    """Definition table roster.every, the figures of a thing of no row asked to be blank."""
    kinds: Counter = Counter()
    features: Counter = Counter()
    wrong = []
    n = max(300, N // 4)
    for i in range(n):
        ex = rostered_blank_example(RandomChooser(SEED * 1_000_003 + i))
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind == "match":
            features.update(f for f in ex.features if f.startswith("roster."))
        if out.kind in ("mismatch", "compiled_undefined", "crash"):
            wrong.append((i, out.kind, out.detail[:300]))
    print("every one, blank:", dict(kinds), dict(sorted(features.items())))
    assert not wrong, wrong[:5]
    assert kinds["match"] >= n * 2 // 5, dict(kinds)
    ways = ("blank", "over", "over.two", "role.named", "tree")
    assert all(features[f"roster.{f}"] for f in ways), dict(features)


def test_every_one_but_a_kind_left_unlisted_answers_as_the_interpreter_counts():
    """Definition table roster.unlisted: none of the counted rows with it."""
    kinds: Counter = Counter()
    features: Counter = Counter()
    wrong = []
    n = max(300, N // 4)
    for i in range(n):
        ex = rostered_unlisted_example(RandomChooser(SEED * 1_000_003 + i))
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind == "match":
            features.update(f for f in ex.features if f.startswith("roster."))
        if out.kind in ("mismatch", "compiled_undefined", "crash"):
            wrong.append((i, out.kind, out.detail[:300]))
    print("every one, a kind unlisted:", dict(kinds), dict(sorted(features.items())))
    assert not wrong, wrong[:5]
    assert kinds["match"] >= n * 2 // 5, dict(kinds)
    assert all(features[f"roster.{f}"] for f in ("unlisted", "over", "over.two")), dict(features)


def test_a_population_picked_first_answers_as_the_interpreter_counts():
    """Definition table rows_in.period, rows_in.having."""
    kinds: Counter = Counter()
    wrong = []
    for i in range(max(200, N // 5)):
        ex = population_example(RandomChooser(SEED * 1_000_003 + i))
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print("populations:", dict(kinds))
    assert kinds["match"] >= max(200, N // 5) // 2, dict(kinds)
    assert not wrong, wrong[:5]


def test_a_condition_on_a_code_set_answers_as_the_interpreter_counts():
    """Definition table cond.code_set."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 5)
    for i in range(n):
        ex = code_set_example(RandomChooser(SEED * 1_000_003 + i))
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print("code sets:", dict(kinds))
    assert kinds["match"] >= n // 2, dict(kinds)
    assert not wrong, wrong[:5]


def test_who_each_row_is_answers_as_the_interpreter_counts():
    """Definition table id.per_group."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 5)
    for i in range(n):
        ex = identity_example(RandomChooser(SEED * 1_000_003 + i))
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print("row identity", dict(kinds))
    assert kinds["match"] >= n // 2, dict(kinds)
    assert not wrong, wrong[:5]


def test_a_question_over_an_inner_one_answers_as_the_interpreter_counts():
    """Definition table over.inner."""
    kinds: Counter = Counter()
    wrong = []
    for i in range(max(200, N // 5)):
        ex = over_example(RandomChooser(SEED * 1_000_003 + i))
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print("over:", dict(kinds))
    assert kinds["match"] >= max(200, N // 5) // 2, dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", SHAPES)
def test_the_other_figure_shapes_answer_as_the_interpreter_counts(kind):
    """Definition table dim.bins, agg.first_last, between, window, shift.period."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = shaped_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    assert kinds["match"] >= n // 3, dict(kinds)
    assert not wrong, wrong[:5]


# The list kinds both refuse by definition, and the one left unplanned (a fraction's text
# is the engine's own, so neither defines it).
LIST_REFUSED = ("no_column", "compared")


@pytest.mark.parametrize("kind", LIST_KINDS)
def test_values_joined_in_one_text_answer_as_the_interpreter_counts(kind):
    """Definition table agg.list: each group's values of one column (a row's each time, one
    of none left out, none at all NULL) in the order said or their own, joined by the
    separator, and the first n of an inner query joined in their ranking's order; no
    column, a comparison with a number refused by both; a fraction's text unplanned."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = list_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unsupported"):
            wrong.append((i, out.kind, out.detail[:200]))
    print("list", kind, dict(kinds))
    if kind in LIST_REFUSED:
        assert kinds["refused_both"] == n, dict(kinds)
    elif kind == "fraction":
        # Uncovered: a period on a table of two dates, refused first by both. Another field
        # drawn beside it may be one neither defines.
        said = kinds["unplanned"] + kinds["uncovered"] + kinds["refused_both"]
        assert said == n, dict(kinds)
        assert kinds["unplanned"] >= n // 2, dict(kinds)
    else:
        assert kinds["match"] >= n * 3 // 4, dict(kinds)
        assert not kinds["unplanned"], dict(kinds)
    assert not wrong, wrong[:5]


DECIMALS_REFUSED = ("inner", "text", "labels")


@pytest.mark.parametrize("kind", DECIMALS_KINDS)
def test_figures_shown_in_so_many_decimal_places_answer_as_the_interpreter_counts(kind):
    """Definition table measure.decimals: each figure asked in so many places shown rounded
    to them, half away from zero, as the decimal it stands for; the order, the first n, a share's
    places as its percentage's, a series cut to its newest buckets and an outer figure over
    an inner query read the value before; an inner figure's places, a text's, a day's or a
    label's refused by both. The main grammar's figures drawn rounded or not are what they
    are without places (their known differences, _known), never a difference of places."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = decimals_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if kind == "drawn":
            # Refused or unplanned by its other fields as it is without places, never by these.
            failed = (
                out.kind in ("mismatch", "compiled_undefined", "crash") and not _known(ex, out)
            ) or (out.kind in ("unsupported", "unplanned") and "decimals" in out.detail)
        else:
            failed = out.kind in ("mismatch", "compiled_undefined", "crash", "unsupported")
        if failed:
            wrong.append((i, out.kind, out.detail[:200]))
    print("decimals", kind, dict(kinds))
    if kind in DECIMALS_REFUSED:
        assert kinds["refused_both"] == n, dict(kinds)
    elif kind == "drawn":
        assert kinds["match"] >= n // 2, dict(kinds)
    else:
        assert kinds["match"] >= n * 2 // 3, dict(kinds)
        assert not kinds["unplanned"], dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", CONDITION_KINDS + CONDITION_REFUSED)
def test_conditions_as_a_tree_a_case_and_labels_answer_as_the_interpreter_counts(kind):
    """Definition table cond.tree, expression.case, dim.labels, measure.labels (D36-D39): an
    alternative across columns, a complement, numbers of the row compared in the question's
    conditions and a figure's own, a case in a number of the row, rows broken down by
    labels and groups labelled by their figures answer as the interpreter counts them; each
    of their refusals is refused by both."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = condition_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned", "unsupported"):
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    if kind in CONDITION_REFUSED:
        assert kinds["refused_both"] == n, dict(kinds)
    else:
        assert kinds["match"] >= max(50, n * 3 // 4), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", EXPRESSION_KINDS)
def test_a_number_computed_on_each_row_answers_as_the_interpreter_counts(kind):
    """Definition table measure.expression (D33): columns of the row and of its parent, numbers,
    mapped values, + - * / typed as SQL types them, aggregated, compared, sorted; a mapped
    value no column holds refused by both."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = expression_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    if kind == "unheld":
        assert kinds["refused_both"] == n, dict(kinds)
    else:
        assert kinds["match"] >= n * 3 // 4, dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("form", ["date", "timestamp", "iso", "compact"])
def test_a_figure_moved_in_time_beside_a_time_bucket_is_refused_by_both(form):
    """Definition table shift.period: a figure moved in time is not split by a time bucket (D26),
    the counted day of any form: both refuse (shift.time_dimension). Held here, not as a
    coverage cell (coverage.REFUSED_BY_DEFINITION)."""
    kinds: Counter = Counter()
    n = max(50, N // 40)
    for i in range(n):
        c = RandomChooser(SEED * 1_000_003 + i)
        w = typed_world(c, form=form)
        ex = shaped_example(c, "shift", w)
        m = ex.spec.measures[0]
        table = m.table or m.metric.rsplit(".", 1)[0]
        grain = c.pick(["day", "week", "month"])
        column = _time_column(w, table)
        bucket = Dimension(table=table, column=column, label="t", time_grain=grain)
        spec = ex.spec.model_copy(update={"dimensions": [*ex.spec.dimensions, bucket]})
        kinds[differ(ex.world.snapshot, spec, ex.world.rows).kind] += 1
    print("shift beside a time bucket", form, dict(kinds))
    assert kinds["refused_both"] == n, dict(kinds)


def test_subjects_counted_by_a_first_text_value_answer_as_the_interpreter_counts():
    """A text first/last under an outer breakdown (the live csv question's shape), run on
    the executor that answers as Trino does."""
    kinds: Counter = Counter()
    wrong = []
    n = max(100, N // 20)
    for i in range(n):
        ex = first_value_over_example(RandomChooser(SEED * 1_000_003 + i))
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print("first_last over:", dict(kinds))
    assert kinds["match"] >= n // 3, dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", LAST_ROW_KINDS)
def test_a_first_or_last_value_several_share_a_day_of_answers_as_the_interpreter_counts(kind):
    """Definition table agg.first_last (D49): each one's own, one's picked and each one's then
    added answer as the interpreter counts, and so does a group nothing says is of several;
    everyone's, or a group's the values listed say is of several, is refused by both, by the
    same code."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = last_row_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
        elif out.kind == "refused_both" and "measure.by_shared" not in out.refusal[:20]:
            wrong.append((i, "refused_apart", f"{out.refusal[:80]} != {out.undefined}"))
    print("last_row", kind, dict(kinds))
    if kind in ("shared", "inner_shared"):
        assert kinds["refused_both"] == n, dict(kinds)
    else:
        assert kinds["match"] >= n // 2, dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", SENSE_KINDS)
def test_a_period_asked_of_a_daily_snapshot_answers_as_the_interpreter_counts(kind):
    """Definition table sense.snapshot_period and snap.as_of, on the plan compiler: split by its
    day, distinct values of any day and a count along another of its dates on one day
    answer as the interpreter counts; its days' states added up are refused by both."""
    kinds: Counter = Counter()
    wrong = []
    n = max(100, N // 20)
    for i in range(n):
        ex = sense_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print("sense", kind, dict(kinds))
    if kind == "summed":
        assert kinds["refused_both"] == n, dict(kinds)
    else:
        assert kinds["match"] >= n // 2, dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", DAY_SENSE_KINDS)
def test_a_day_s_state_asked_of_what_happened_answers_as_the_interpreter_counts(kind):
    """Definition table sense.event_day, on the plan compiler: an event table's figure and a daily
    snapshot's entries asked as of a day whose grain is a day (one day, a day bucket,
    another figure table's days) answer as the interpreter counts; over several days with
    no day grain they are refused by both."""
    kinds: Counter = Counter()
    wrong = []
    n = max(100, N // 20)
    for i in range(n):
        ex = day_sense_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print("day sense", kind, dict(kinds))
    if kind == "event_days":
        assert kinds["refused_both"] == n, dict(kinds)
    else:
        assert kinds["match"] >= n // 2, dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", BESIDE_STATE_KINDS)
def test_what_happened_beside_a_day_s_state_answers_as_the_interpreter_counts(kind):
    """Definition table sense.event_day, on the plan compiler: beside a snapshot's figure of one
    day, however its days are kept, what happened over days of its own answers as the interpreter
    counts it, or is left to another path where its data has none of those days (days.said); with
    no first day or no last, beside no such figure, beside one of several days, or where one of the
    two is of days the question's period does not hold, it is refused by both (a partition's day
    written as a condition of one figure by what it says to write)."""
    kinds: Counter = Counter()
    wrong = []
    refusals = {"sense.event_period"} | ({"period.key_condition"} if kind != "alone" else set())
    n = max(200, N // 10)
    for i in range(n):
        ex = beside_state_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
        elif kind != "days" and out.refusal.partition(":")[0] not in refusals:
            wrong.append((i, "refused_apart", f"{out.refusal[:80]} != {out.undefined}"))
    print("beside a state", kind, dict(kinds))
    if kind == "days":
        assert kinds["match"] + kinds["refused_both"] + kinds["uncovered"] == n, dict(kinds)
        assert kinds["match"] >= n // 2 and kinds["uncovered"] <= n // 10, dict(kinds)
    else:
        assert kinds["refused_both"] == n, dict(kinds)
    assert not wrong, wrong[:5]


def test_a_listing_is_read_in_the_senses_of_time_the_interpreter_reads_it_in():
    """Definition table sense.event_day, of rows listed with no figure: a day's state is the rows of
    one day of a table kept by the day, and what happened over a period the rows of what did. Which
    rows a listing gives is no definition's here: read in its sense, they are those of none."""
    kinds: Counter = Counter()
    wrong = []
    n = max(400, N // 2)
    for i in range(n):
        ex = listed_sense_example(RandomChooser(SEED * 1_000_003 + i))
        reading = by_sense(ex.world.snapshot, ex.spec)
        try:
            _read_sense(ex.world.snapshot, ex.spec)
            read = ex.spec.model_copy(update={"time_sense": "unstated"})
        except Undefined as error:
            assert error.code == "sense.listed"
            read = ex.spec
        kinds.update(f for f in ex.features if f.startswith("listed.") and read is not ex.spec)
        if reading.refused or reading.spec != read:
            wrong.append((i, reading.spec.time_sense, read.time_sense, ex.features))
    print("listed in a sense", dict(kinds))
    assert not wrong, wrong[:5]
    senses = {
        k for k in kinds if k.count(".") == 2 and not k.startswith(("listed.said", "listed.kept"))
    }
    assert senses == {"listed.levels.day_state", "listed.pay.period", "listed.logins.period"}
    assert all(kinds[f"listed.kept.{k}"] >= n // 50 for k in KEPT_AS), dict(kinds)


@pytest.mark.parametrize("kind", DAYS_SAID_KINDS)
def test_what_happened_on_days_conditions_say_answers_as_the_interpreter_counts(kind):
    """Definition table days.said, on the plan compiler: with no period asked, what happened on the
    days that the question's conditions say, each figure's own or those of the rows elsewhere is
    counted on every partition a row of them is in, a partition late or not; where some of a table's
    figures say none, or rows of the newest day alone stand beside, it is left to another path."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = days_said_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind not in ("match", "refused_both", "uncovered"):
            wrong.append((i, out.kind, out.undefined, out.detail[:200]))
    print("days said", kind, dict(kinds))
    if kind == "some":
        assert kinds["uncovered"] == n, dict(kinds)
    else:
        assert kinds["match"] >= n // 2, dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", SPANNED_KINDS)
def test_days_conditions_say_from_one_to_another_are_the_period_of_them(kind):
    """Definition table days.period (D4b), on the plan compiler: a question whose conditions say
    the days of a period, however they write them, is the question of that period: as the
    interpreter counts it, and answered, refused or left to another path as the period is, with the
    same said of it."""

    def told(out) -> tuple:
        rows = sorted(map(repr, out.actual)) if out.actual is not None else None
        return out.kind, out.refusal, rows, sorted(map(str, out.notes))

    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex, asked = spanned_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        of_period = differ(ex.world.snapshot, asked, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind not in ("match", "refused_both", "uncovered", "unsupported", "unplanned"):
            wrong.append((i, out.kind, out.undefined, out.detail[:200]))
        elif told(out) != told(of_period):
            wrong.append((i, "not as the period", told(out), told(of_period)))
    print("days as a period", kind, dict(kinds))
    assert kinds["match"] >= n // 2, dict(kinds)
    assert kinds["unsupported"] + kinds["unplanned"] <= n // 20, dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", UNSPANNED_KINDS)
def test_days_a_period_would_say_otherwise_are_conditions_as_the_interpreter_has_it(kind):
    """Definition table days.period (D4b), on the plan compiler: days with no first or no last, days
    named one by one, those of an alternative, of one figure, of a date the table's data is not of
    and of a daily snapshot's members keep the rows they say, and no more is said of them."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = unspanned_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind not in ("match", "refused_both", "uncovered"):
            wrong.append((i, out.kind, out.undefined, out.detail[:200]))
    print("days as conditions", kind, dict(kinds))
    assert kinds["match"] >= n // 2, dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", JOIN_DAY_KINDS)
def test_a_joined_daily_snapshot_s_state_answers_as_the_interpreter_counts(kind):
    """Definition table join.snapshot_day, on the plan compiler: a condition or a breakdown on a
    daily snapshot the holdings reach is its state on each holding's own day (an aligned
    join over a period), on its newest day (no period), and refused by both over a period
    through a join not aligned."""
    kinds: Counter = Counter()
    wrong = []
    n = max(100, N // 20)
    for i in range(n):
        ex = joined_day_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print("join day", kind, dict(kinds))
    if kind == "unmatched":
        assert kinds["refused_both"] == n, dict(kinds)
    else:
        assert kinds["match"] >= n // 2, dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", TOP_SHARE_KINDS)
def test_the_top_percents_of_an_inner_query_s_rows_answer_as_the_interpreter_counts(kind):
    """Definition table over.top_share, on the plan compiler: each percent's rows, the figures
    ranked counting only their own top share (of all the inner rows, within an outer breakdown,
    two rankings of their own conditions), another inner figure of the top rows too."""
    kinds: Counter = Counter()
    wrong = []
    n = max(100, N // 20)
    for i in range(n):
        ex = top_share_example(RandomChooser(SEED * 1_000_003 + i), kind=kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print("top share", kind, dict(kinds))
    assert kinds["match"] >= n // 2, dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("shape", [None, *COMBINED_SHAPES])
def test_a_family_read_combined_answers_as_the_interpreter_counts_and_as_the_rows_uncut(shape):
    """Definition table family.combined: the purchases cut in two copies of one table, a family
    confirmed one population in parts, read combined under each shape: the compiled answer
    is the interpreter's (its own union), and both are the answer over the purchases uncut
    (the copy dropped, the spec reading one table): cutting a population in parts and
    reading them together changes no figure."""
    kinds: Counter = Counter()
    wrong = []
    n = max(100, N // 10)
    for i in range(n):
        ex = partitioned_example(RandomChooser(SEED * 1_000_003 + i), shape)
        assert ex.spec.combined == [PAY]
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        # A shape the plan does not plan whatever it reads (the example grammar's) is not
        # this one's; a combined read not planned is.
        if out.kind in ("mismatch", "compiled_undefined", "crash") or (
            out.kind == "unplanned" and out.detail == "combined"
        ):
            wrong.append((i, out.kind, out.detail[:200]))
        if out.kind == "match":
            assert "UNION ALL" in out.sql and "table.combined" in out.notes, (i, out.sql)
            uncut = ex.world.snapshot.model_copy(
                update={
                    "tables": [t for t in ex.world.snapshot.tables if t.id != PAY_COPY],
                    "joins": [j for j in ex.world.snapshot.joins if j.child_table != PAY_COPY],
                    "partitioned_families": [],
                }
            )
            rows = {**ex.world.rows, PAY: [*ex.world.rows[PAY], *ex.world.rows[PAY_COPY]]}
            try:
                whole = interpret(uncut, ex.spec.model_copy(update={"combined": []}), rows)
            except Undefined as error:
                wrong.append((i, "uncut undefined", error.code))
                continue
            parts = interpret(ex.world.snapshot, ex.spec, ex.world.rows)
            if sorted(map(repr, whole.rows)) != sorted(map(repr, parts.rows)):
                wrong.append((i, "uncut differs", f"{whole.rows!r} != {parts.rows!r}"[:200]))
    print("combined", shape, dict(kinds))
    assert kinds["match"] >= n // 3, dict(kinds)
    assert not wrong, wrong[:5]


# Of the draws of each kind, at least this many answered alike by both (or, of a refused
# kind, refused by both): the coverage a field new to the plan is held to.
DRAWN_AT_LEAST = 50


@pytest.mark.parametrize("kind", ELAPSED_KINDS)
def test_the_time_from_one_moment_of_a_row_to_another_answers_as_the_interpreter_counts(kind):
    """Definition table expression.elapsed (D48): whole units toward zero, days of the two dates
    however each is written, each end a column's, a day, the day the question is asked of, or
    chosen among several; alone, in a number of the row, in a condition, over an inner query's
    days; its refusals refused by both."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = elapsed_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    if kind == "refused":
        assert kinds["refused_both"] == n, dict(kinds)
    else:
        assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 2), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", ROUNDED_KINDS)
def test_a_number_of_a_row_brought_to_a_unit_answers_as_the_interpreter_counts(kind):
    """Definition table expression.rounded (D53): down, up or to the nearest multiple of a unit,
    of exact numbers and of DOUBLEs, made of others and of one another, chosen by conditions,
    choosing the rows, over an inner query's groups."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = rounded_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 2), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", APPLIED_KINDS)
def test_a_function_of_a_number_of_a_row_answers_as_the_interpreter_counts(kind):
    """Definition table expression.applied (D73): a logarithm, a power, e to a number and one
    without its sign, of columns above 0, at it, below it and missing, of one another, of a
    parent's number, chosen by conditions, choosing the rows, over an inner query's groups."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = applied_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 2), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", DIGITS_KINDS)
def test_numbers_compare_as_what_they_come_to_as_the_interpreter_has_it(kind):
    """Definition table compare.digits (D72): sums, means and products of tenths, which no double
    holds, each compared as the number it comes to: in a place, among the first n, beside a number
    or another figure, of a group, a row, an inner query's row or a subject's rows elsewhere."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = digits_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 2), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", SPREAD_KINDS)
def test_how_far_apart_values_lie_answers_as_the_interpreter_counts(kind):
    """Definition table agg.spread (D52): a variance or a standard deviation, over how many values
    there are or one less, of a column, a number of each row or the time between two dates,
    wherever a figure stands; of values a million times as far from 0 as from one another to
    the same digits; of a text or a day refused by both, by the same code."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = spread_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        # (The main grammar draws shapes no plan has, and what `known` names.)
        apart = ("mismatch", "compiled_undefined", "crash")
        if kind == "drawn":
            if out.kind in apart and not _known(ex, out):
                wrong.append((i, out.kind, out.detail[:200]))
        elif out.kind in (*apart, "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
        elif kind == "refused" and out.refusal.split(":")[0] != out.undefined:
            wrong.append((i, "refused_apart", f"{out.refusal[:80]} != {out.undefined}"))
    print(kind, dict(kinds))
    if kind == "refused":
        assert kinds["refused_both"] == n, dict(kinds)
    else:
        least = n // 4 if kind == "drawn" else n // 2
        assert kinds["match"] >= max(DRAWN_AT_LEAST, least), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", MEDIAN_KINDS)
def test_the_middle_of_the_values_answers_as_the_interpreter_counts(kind):
    """Definition table agg.median (D70): the middle of a figure's values, or half the two in the
    middle's sum, of a column, a number of each row or the time between two dates, wherever a
    figure stands and beside whatever others; the questions are those of every grammar here."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = median_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        # (The grammars draw shapes no plan has, and what `known` names.)
        if out.kind in ("mismatch", "compiled_undefined", "crash") and not _known(ex, out):
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 4), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", GIVEN_KINDS)
def test_numbers_given_in_another_unit_answer_as_the_interpreter_counts(kind):
    """Definition table measure.given_in (D75): the values of a column kept in one unit read in
    another wherever a figure or a breakdown is made of them, of a column or of a number of each
    row, one column or several each in its own, exact where a decimal is; what no number is read
    of refused by both. The questions are those of every grammar here."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = given_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        # (The grammars draw shapes no plan has, and what `known` names.)
        if out.kind in ("mismatch", "compiled_undefined", "crash") and not _known(ex, out):
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    if kind == "refused":
        assert kinds["match"] == 0, dict(kinds)
    else:
        assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 4), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", MADE_KINDS)
def test_what_a_subject_s_rows_come_to_made_of_figures_answers_as_the_interpreter_counts(kind):
    """Definition table rows_in.made (D56): whom rows elsewhere keep by a number made of figures of
    theirs, of a column or of a number of each row, of those a condition keeps, how far apart they
    lie, one of a hundred at the very limit; whose the rows are said by the row each belongs to;
    of a snapshot's day, or of several where that adds nothing up; its refusals refused by both."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = made_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    if kind == "refused":
        assert kinds["refused_both"] == n, dict(kinds)
    else:
        assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 3), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", PARENT_DATE_KINDS)
def test_a_period_on_the_date_of_the_row_each_belongs_to_answers_as_the_interpreter_counts(kind):
    """Definition table period.parent (D54): lines counted by the day of the head each belongs
    to, or of its player; beside their heads' own figures, with dates of their own to be grouped
    by, cut by day on either side, by one of two ways, in an inner query, moved back; lines of no
    date along a trend of their heads' (D77); 0 only where both tables' data holds a day of the
    period; its refusals refused by both."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = parent_date_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        # A figure read along the rows' own dates, the period on another: not planned, whatever
        # the grammar draws of it.
        along = kind == "grammar" and out.kind == "unplanned"
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned") and not along:
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    if kind == "refused":
        assert kinds["refused_both"] == n, dict(kinds)
    else:
        least = n // 3 if kind == "grammar" else n // 2
        assert kinds["match"] >= max(DRAWN_AT_LEAST, least), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", INNER_KINDS)
def test_an_inner_query_of_its_own_answers_as_the_interpreter_counts(kind):
    """Definition table over.inner_cut: figures of two tables met on the subject, a figure of
    two of a subject's, a share among its group, the subjects a comparison keeps, the first
    n by a figure (ties by the subjects); an inner figure read along time refused by both."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = inner_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    if kind == "along":
        assert kinds["refused_both"] == n, dict(kinds)
    else:
        assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 2), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", OVER_CONDITION_KINDS)
def test_conditions_on_an_inner_result_s_columns_answer_as_the_interpreter_counts(kind):
    """Definition table over.inner with cond.tree, cond.columns, expression.case and
    dim.labels: the outer question's conditions on what the inner one made of each subject,
    a time compared with a date by its day."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = over_condition_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    if kind == "unlike":
        # Uncovered: refused by the plan for another field first.
        assert kinds["refused_both"] + kinds["uncovered"] == n, dict(kinds)
        assert kinds["refused_both"] >= n * 3 // 4, dict(kinds)
    else:
        assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 2), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", STEP_KINDS)
def test_a_calculation_in_steps_answers_as_the_interpreter_counts(kind):
    """Definition table over.inner_cut and roster.every (D20, D45): a first question of each
    subject with a tree of conditions, conditions, a case and labels of its own, ranges, the
    latest row or the first, figures of two tables, the period before, every registered
    subject; graded, kept and counted again. What no question may ask, refused by both."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = step_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        # What neither says: which things a condition of them and of their rows at once keeps, a
        # calendar of another date than the period's, a tree beside the top percents.
        neither = out.kind == "unplanned" and out.undefined
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned") and not neither:
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    if kind == "refused":
        assert kinds["refused_both"] + kinds["unplanned"] == n, dict(kinds)
    else:
        assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 2), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", ACROSS_KINDS)
def test_conditions_and_labels_of_several_tables_answer_as_the_interpreter_counts(kind):
    """Definition table across.via, period.parent (D57, D54) with cond.tree, expression.case,
    dim.labels and measure.labels: the figures of two tables or three, each table's rows by the
    way they reach the player, one named or the one there is; asked of each player first and
    counted again; by what rows that belong to them are (across.belonging, D80); a column one of
    them has no way to, or several, refused by both."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = across_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        answered = kind == "refused" and not out.refusal
        # What neither says: which players a number of theirs compared keeps, asked of all.
        neither = out.kind == "unplanned" and out.undefined
        failed = out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned")
        if (failed and not neither) or answered:
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    if kind == "refused":
        # The rest: a table of no rows to ask it of, or a column its rows have no way to.
        assert kinds["refused_both"] >= n // 3, dict(kinds)
    else:
        assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 2), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", GAP_OWN_KINDS)
def test_the_gaps_of_a_figure_s_own_rows_answer_as_the_interpreter_counts(kind):
    """D13 with fig.own: the rows a figure's own conditions keep are rows before of one another
    alone, and a group none of whose rows they keep is a group still, as beside it is a figure of
    every row."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = gap_own_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 2), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", WHEN_MISSING_KINDS)
def test_a_figure_unknown_where_a_value_is_missing_answers_as_the_interpreter_counts(kind):
    """Definition table measure.when_missing (D46): empty where a row it counts has no value,
    as is what is made of it; its own conditions decide which rows those are; a count of rows
    is the count it is; one of values, and what adds the groups up again, refused by both."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = when_missing_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        refused = kind == "refused" and out.kind == "unplanned"
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned") and not refused:
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    if kind == "refused":
        assert kinds["refused_both"] + kinds["unplanned"] == n, dict(kinds)
    else:
        assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 2), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", OVERALL_KINDS)
def test_a_figure_over_every_row_beside_each_group_answers_as_the_interpreter_counts(kind):
    """Definition table measure.overall (D35): counted afresh over the question's rows, or each
    group's of the dimensions kept (NULL alike), its own conditions within them; compared,
    made a figure of two; its refusals refused by both."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = overall_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    if kind == "refused":
        assert kinds["refused_both"] == n, dict(kinds)
    else:
        assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 2), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", ROW_PICK_KINDS)
def test_the_rows_a_top_picks_answer_as_the_interpreter_counts(kind):
    """Definition table top.rows (D41): the first or last n of a table's rows, each its own
    group, ties on the ranked figure broken by the key in the ranking's direction (else by every
    column read, rows alike in them one); a breakdown holding the key alike; the average at
    the latest instant a group of the rows tied in it."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = row_pick_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 2), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", RANK_KINDS)
def test_each_group_s_place_among_the_groups_answers_as_the_interpreter_counts(kind):
    """Definition table derive.rank (D43): rank, dense rank, percent rank, cumulative share and
    ntile, the lowest first or the highest, among every group or those alike in a breakdown,
    a group of no figure placed nowhere; kept, cut, sorted and labelled by its place, of a
    figure of two or of a day, over a calendar, inside an inner query or outside one; each of
    its refusals refused by both, by the same code."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = rank_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned", "unsupported"):
            wrong.append((i, out.kind, out.detail[:200]))
        elif kind == "refused" and out.refusal.split(":")[0] != out.undefined:
            wrong.append((i, "refused_apart", f"{out.refusal[:80]} != {out.undefined}"))
    print(kind, dict(kinds))
    if kind == "refused":
        assert kinds["refused_both"] == n, dict(kinds)
    else:
        assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 2), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", FORMULA_KINDS)
def test_a_figure_computed_from_others_by_a_formula_answers_as_the_interpreter_counts(kind):
    """Definition table derive.formula (D47): one to three of a group's figures, of one table or
    two, over a calendar, moved in time or over every row, computed by a formula with numbers
    beside them, of no value where one it reads has none or a divisor is 0; cut, kept,
    labelled and placed by it, first by it when no order is asked, inside an inner query or
    outside one; each of its refusals refused by both, by the same code."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = formula_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned", "unsupported"):
            wrong.append((i, out.kind, out.detail[:200]))
        elif kind == "refused" and out.refusal.split(":")[0] != out.undefined:
            wrong.append((i, "refused_apart", f"{out.refusal[:80]} != {out.undefined}"))
    print(kind, dict(kinds))
    if kind == "refused":
        assert kinds["refused_both"] == n, dict(kinds)
    else:
        assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 2), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", CHAIN_KINDS)
def test_a_figure_made_of_figures_made_of_others_answers_as_the_interpreter_counts(kind):
    """Definition table derive.chain (D58): figures of two, formulas, shares, places and figures
    read along time, one made of another in two to five steps and written in any order; cut,
    kept, labelled and ordered by the last, of two tables, moved in time or over every row,
    inside an inner query or outside one; each of its refusals refused by both, by the same
    code. A figure read along time of another read so, of a share or of a place is refused by
    the table and not planned by the compiler."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = chain_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if kind == "along_made" and out.kind == "unplanned":
            if out.undefined != "derive.along_made":
                wrong.append((i, "refused_apart", out.undefined))
        elif out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned", "unsupported"):
            wrong.append((i, out.kind, out.detail[:200]))
        elif kind == "refused" and out.refusal.split(":")[0] != out.undefined:
            wrong.append((i, "refused_apart", f"{out.refusal[:80]} != {out.undefined}"))
    print(kind, dict(kinds))
    if kind in ("refused", "along_made"):
        assert kinds["refused_both"] + kinds["unplanned"] == n, dict(kinds)
    else:
        assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 2), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", ONE_ROW_KINDS)
def test_one_row_of_each_thing_is_kept_as_the_interpreter_counts(kind):
    """Definition table cond.one_row (D60): the condition on the question's rows, on one figure's,
    in a tree, of a parent's row, in labels and a case, in an inner query, on another table's rows
    and on each of two tables that meet; what is asked of the row kept against what it is picked
    among; read in time by another date, or by the one that says which it is (refused); as the state
    of the day the period ends; a parent's number averaged over rows that count none twice, or some;
    and in no order, things counted by what their rows do not share. What the plan hands on is what
    the table gives no number of either."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = one_row_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        # (but a tree of a figure's own beside a calendar of other groups, and a calendar of a
        # date the period is not of: planned of all the rows no more than of one of each thing)
        calendar = re.fullmatch(r"measures\[\d\]\.filters", out.detail) or (
            out.detail == "measures[0]" and _along_another_date(ex.spec)
        )
        handed_on = out.kind == "unplanned" and (out.undefined or calendar)
        if out.kind not in ("match", "refused_both") and not handed_on:
            wrong.append((i, out.kind, out.detail[:200]))
        if kind == "averaged" and out.kind == "match" and (twice := _averaged_twice(ex)):
            wrong.append((i, "averaged", twice))
    print(kind, dict(kinds))
    assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 2), dict(kinds)
    assert not wrong, wrong[:5]


def _along_another_date(spec) -> bool:
    """Whether the buckets a figure is read along are of another date than the period is."""
    along = any(m.derive is not None and m.derive.op == "running_total" for m in spec.measures)
    by = spec.period.column if spec.period is not None else None
    return along and by is not None and by.column not in [d.column for d in spec.dimensions]


def _averaged_twice(ex) -> str | None:
    """What is wrong with letting a parent's number be averaged over these rows, or refusing it:
    let where one row is kept of each parent the number is of, whose rows then hold none twice."""
    bound = compile_plan(ex.world.snapshot, ex.spec, today_is=TODAY).bound
    each = ex.spec.filters[0].one_row.each
    of = ex.spec.measures[1].expression.column.table
    refused = parent_over_child(bound) is not None
    if refused == (each == ["player_id"] and of == PLAYERS):
        return f"the mean of {of} over one of each {each}, refused: {refused}"
    if refused:
        return None
    of_one = Condition(table=PAY, column="player_id", op="is not null")
    counts = [
        Measure(table=PAY, aggregation="count", label="rows", filters=[of_one]),
        Measure(table=PAY, aggregation="count_distinct", column="player_id", label="players"),
    ]
    spec = ex.spec.model_copy(update={"measures": counts})
    out = differ(ex.world.snapshot, spec, ex.world.rows)
    alike = out.kind == "match" and all(row[-1] == row[-2] for row in out.actual)
    return None if alike else f"{out.kind}: a player counted twice, {out.actual}"


@pytest.mark.parametrize("kind", OWN_BUCKET_KINDS)
def test_a_bucket_of_none_of_a_figure_s_rows_answers_as_the_interpreter_counts(kind):
    """fig.own along a calendar (D59): a week or a month the question's rows are of is an answer
    row whatever figure counts none of them, and one of a count or a sum that is 0."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = own_bucket_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind not in ("match", "refused_both"):
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 2), dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", BEYOND_KINDS)
def test_rows_outside_the_measured_days_read_the_bucket_before_as_the_interpreter_counts(kind):
    """Definition table spine.beyond (D59): with no period, rows of weeks and months before and
    after the days the data was measured to hold, by the date measured and by another, broken
    down once more, with days the question leaves out or asks for (left to another path where the
    data has none of them: days.said), of figures made of others, of two tables measured to days
    of their own, and of a daily snapshot taken since."""
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 10)
    for i in range(n):
        ex = beyond_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[out.kind] += 1
        left = kind == "left_out" and (out.kind, out.detail) == ("uncovered", "days.said_past")
        if out.kind not in ("match", "refused_both") and not left:
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    assert kinds["match"] >= max(DRAWN_AT_LEAST, n // 2), dict(kinds)
    assert kinds["uncovered"] <= n // 10, dict(kinds)
    assert not wrong, wrong[:5]
