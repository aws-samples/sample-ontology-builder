"""Different relationships to one parent stay distinct in generated SQL and the oracle;
those the knowledge says reach one row are one."""

from collections import Counter, defaultdict

import pytest

from core.query.plan import PlanRefusal, compile_plan
from oracle.engine import differ
from oracle.generator import (
    APART_KINDS,
    DESTINATION,
    LOCATIONS,
    ORIGIN,
    REGION,
    REGIONS,
    ROUTES,
    SAME_ROWS_KINDS,
    TIED_ROWS_KINDS,
    VISITS,
    RandomChooser,
    apart_example,
    role_example,
    rostered_role_example,
    same_rows_example,
    tied_rows_example,
)


def _expected(ex, kind):
    """A direct row enumeration for this small routes grammar, with no path helper."""
    locations = {row[0]: row for row in ex.world.rows[LOCATIONS]}
    regions = dict(ex.world.rows[REGIONS])
    totals = defaultdict(int)
    summing = ex.spec.measures[0].aggregation == "sum"
    for _, origin_id, destination_id, amount in ex.world.rows[ROUTES]:
        origin, destination = locations.get(origin_id), locations.get(destination_id)
        origin_name = origin[1] if origin else None
        destination_name = destination[1] if destination else None
        if kind in ("filters", "mixed") and destination_name != "south":
            continue
        if kind == "filters" and origin_name != "north":
            continue
        if kind == "window":
            if origin is None or destination is None:
                continue
            if not 0 <= (destination[3] - origin[3]).days < 4:
                continue
        if kind == "both":
            key = (origin_name, destination_name)
        elif kind == "two_hops":
            key = (
                regions[origin[2]] if origin else None,
                regions[destination[2]] if destination else None,
            )
        elif kind == "mixed":
            key = (origin_name,)
        else:
            key = ()
        totals[key] += amount if summing else 1
    return sorted([(*key, value) for key, value in totals.items()], key=str)


@pytest.mark.parametrize("kind", ["both", "filters", "mixed", "two_hops", "window"])
@pytest.mark.parametrize("seed", [0, 3, 11, 29])
def test_selected_roles_match_independent_row_enumeration_and_sql(kind, seed):
    ex = role_example(RandomChooser(seed), kind)
    out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
    assert out.kind == "match", (seed, kind, out.kind, out.detail, out.sql)
    assert sorted(out.actual, key=str) == _expected(ex, kind)


@pytest.mark.parametrize(
    ("via", "code"),
    [
        (["unknown"], "path.invalid"),
        ([ORIGIN, DESTINATION], "path.invalid"),
        ([ORIGIN, REGION], "path.invalid"),
        # Named from the locations: which of a route's two is not said (path.from_elsewhere).
        ([REGION], "path.ambiguous"),
    ],
)
@pytest.mark.parametrize("empty", [False, True])
def test_invalid_selected_paths_are_rejected_even_without_rows(via, code, empty):
    ex = role_example(RandomChooser(7), "both")
    first, second = ex.spec.dimensions
    ex.spec = ex.spec.model_copy(
        update={"dimensions": [first.model_copy(update={"via": via}), second]}
    )
    if empty:
        ex.world.rows[ROUTES] = []
    out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
    assert out.kind == "refused_both", (via, empty, out.kind, out.detail)
    assert out.undefined == code


def test_omitting_a_role_does_not_choose_the_relationship_with_more_coverage():
    ex = role_example(RandomChooser(7), "both")
    first, second = ex.spec.dimensions
    ex.spec = ex.spec.model_copy(
        update={"dimensions": [first.model_copy(update={"via": []}), second]}
    )
    out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
    assert out.kind == "refused_both", (out.kind, out.detail)
    assert out.undefined == "path.ambiguous"


def told_so(ex, kind, out):
    """Whether the plan asked which relationship is meant just where the knowledge does not say
    that all of them are one and the question names none, and else counted as the interpreter,
    or refused with it a window from a date to itself."""
    asked = kind != "one" and "same_rows.unnamed" in ex.features
    itself = "role.window" in ex.features and out.undefined == "window.anchor_self"
    if asked and not itself:
        return out.refusal.startswith("path.ambiguous")
    return out.kind == ("refused_both" if itself else "match")


def says_what_it_followed(ex):
    """Whether the plan says once which of the relationships it followed for all of them where a
    reference names none, and says nothing of it where each names its own; or makes no plan."""
    try:
        planned = compile_plan(ex.world.snapshot, ex.spec)
    except PlanRefusal:
        return True
    unnamed = any(f.endswith(".unnamed") for f in ex.features)
    return [n.code for n in planned.notes].count("join.same_rows") == unnamed


def names_each_code(ex, out):
    """Whether the name shown beside each code is that of the row the code is of: its own key,
    or the one a column of the rows counted, or of the places, names."""
    rows = ex.world.rows
    called = {key: name for key, name, *_ in [*rows[LOCATIONS], *rows[REGIONS]]}
    return all(name == called.get(code) for code, name in out.named)


@pytest.mark.parametrize("seed", range(80))
def test_every_thing_asked_is_shown_whichever_of_them_a_reference_names(seed):
    ex = rostered_role_example(RandomChooser(seed))
    out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
    assert out.kind in ("match", "refused_both", "unplanned"), (out.kind, out.detail, out.sql)
    assert says_what_it_followed(ex)
    assert names_each_code(ex, out), (out.named, out.sql)


@pytest.mark.parametrize("kind", SAME_ROWS_KINDS)
def test_relationships_told_to_reach_one_row_are_read_by_any_and_others_asked_about(kind):
    seen = set()
    for seed in range(12):
        ex = same_rows_example(RandomChooser(seed), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        assert told_so(ex, kind, out), (seed, out.kind, out.detail, out.refusal, out.sql)
        assert says_what_it_followed(ex), (seed, out.sql)
        assert names_each_code(ex, out), (seed, out.named, out.sql)
        seen |= {f for f in ex.features if f.startswith("role.")}
    assert len(seen & {f"role.{k}" for k in ("both", "filters", "mixed", "two_hops", "window")}) > 2


def test_a_fact_not_true_of_the_rows_makes_the_two_differ():
    """The interpreter follows another of the relationships than the plan: the comparison
    would see a fact written of two that are not one."""
    kinds = set()
    for seed in range(12):
        ex = same_rows_example(RandomChooser(seed), "one")
        [fact] = ex.world.snapshot.same_rows
        ex.world.rows[ROUTES].append(("odd", "a", "elsewhere", 1000))
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds.add(out.kind)
        assert fact.paths == [[ORIGIN], [DESTINATION]]
    # A match where every reference names its own; a refusal, of a window (told_so).
    assert kinds >= {"match", "mismatch"} and "crash" not in kinds


# Whose rows elsewhere are known: by one relationship, or by one of two that are one.
TIED = ("one", "named", "other_column")


def tied_or_refused(kind, out):
    """Whether rows elsewhere were counted as the interpreter ties them where it is known whose
    they are, and refused where it is not."""
    if kind in TIED:
        return out.kind == "match"
    return out.kind == "refused_both" and out.refusal.startswith("rows_in.tie")


def says_whose_rows(ex):
    """Whether the plan says, of each table whose rows two relationships tie to a location, that
    one was followed for both; and says of a table nothing twice."""
    try:
        planned = compile_plan(ex.world.snapshot, ex.spec)
    except PlanRefusal:
        return True
    twice = {ROUTES} if "rows_in.tied.other_column" not in ex.features else set()
    if "rows_in.tied.both_sides" in ex.features and "rows_in.tied.of.locations" not in ex.features:
        twice.add(VISITS)  # of the locations the routes alone are asked: no visit is read
    told = [n.params["relationship"] for n in planned.notes if n.code == "join.same_rows"]
    return twice <= {t.split(" ")[0] for t in told} and len(set(told)) == len(told)


@pytest.mark.parametrize("kind", TIED_ROWS_KINDS)
def test_rows_elsewhere_are_tied_by_one_of_two_relationships_that_are_one_or_refused(kind):
    seen = set()
    for seed in range(16):
        ex = tied_rows_example(RandomChooser(seed), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        assert tied_or_refused(kind, out), (seed, out.kind, out.detail, out.refusal, out.sql)
        assert says_whose_rows(ex), (seed, out.sql)
        seen |= ex.features
    assert {f"rows_in.tied.{use}" for use in ("rows", "measure", "breakdown", "over")} <= seen


def test_a_fact_of_rows_elsewhere_not_true_of_the_rows_makes_the_two_differ():
    """Two that are not one, told to be: the interpreter ties by another than the plan does."""
    kinds = set()
    for seed in range(12):
        ex = tied_rows_example(RandomChooser(seed), "one")
        ex.world.rows[ROUTES] += [(f"odd{i}", "e", "d", 1000 + i, "a") for i in range(3)]
        kinds.add(differ(ex.world.snapshot, ex.spec, ex.world.rows).kind)
    assert kinds == {"match", "mismatch"}


def named_by_one_or_two(kind, seeds):
    """Questions that read another table's rows of a player, each drawn with one of the two
    tables naming it by its number and the other by its id, and with both by the number: how
    each ended, a refusal by its code, and those where the two compilers differ, or where one
    answered by one column is refused by two for anything but the tie."""
    apart: Counter = Counter()
    alike: Counter = Counter()
    wrong = []
    tie = its_tie(kind)
    for seed in seeds:
        outs = {}
        for ended, two in ((apart, True), (alike, False)):
            ex = apart_example(RandomChooser(seed), kind, two)
            out = outs[two] = differ(ex.world.snapshot, ex.spec, ex.world.rows)
            ended[out.refusal.split(":")[0] or out.kind] += 1
            # A condition of no value is refused by the plan, and by the interpreter at a row.
            unread = out.kind == "unsupported" and out.refusal.startswith("filter.empty_list")
            if out.kind not in ("match", "refused_both", "uncovered") and not unread:
                wrong.append((seed, two, out.kind, out.refusal[:80], out.detail[:200]))
        two, one = outs[True], outs[False]
        refused = two.refusal.startswith(tie) and two.undefined.startswith(tie)
        if one.kind == "match" and two.kind != "match" and not refused:
            wrong.append((seed, two.kind, two.refusal[:80], two.undefined[:80]))
    return apart, alike, wrong


def named_by_two_alike(kind, seeds):
    """The questions of named_by_one_or_two, one of the two tables naming the player by a number
    that is their id: how each ended where the two columns were measured to hold the same values
    and where nothing was, and those where the two compilers differ, where it is not answered
    though the question of one column is, or is though the values were not measured."""
    measured: Counter = Counter()
    unmeasured: Counter = Counter()
    wrong = []
    tie = its_tie(kind)
    for seed in seeds:
        one = apart_example(RandomChooser(seed), kind, False)
        by_one = differ(one.world.snapshot, one.spec, one.world.rows)
        ex = apart_example(RandomChooser(seed), kind, True, alike=True)
        known, rows = ex.world.snapshot, ex.world.rows
        assert known.shared_domains
        out = differ(known, ex.spec, rows)
        nothing = known.model_copy(update={"shared_domains": []})
        blind = differ(nothing, ex.spec, rows)
        measured[out.refusal.split(":")[0] or out.kind] += 1
        unmeasured[blind.refusal.split(":")[0] or blind.kind] += 1
        if (out.kind == "match") != (by_one.kind == "match"):
            wrong.append((seed, "measured", out.kind, out.refusal[:80], out.undefined[:80]))
        refused = blind.refusal.startswith(tie) and blind.undefined.startswith(tie)
        if not refused and blind.kind != out.kind:
            wrong.append((seed, "not measured", blind.kind, blind.refusal[:80]))
    return measured, unmeasured, wrong


def its_tie(kind):
    apart = {"between": "point.tie", "window": "point.tie", "funnel": "funnel.step_subject"}
    return apart.get(kind, "rows_in.tie")


@pytest.mark.parametrize("kind", APART_KINDS)
def test_two_tables_are_tied_by_the_one_column_of_a_player_that_both_name_it_by(kind):
    apart, alike, wrong = named_by_one_or_two(kind, range(20))
    assert not wrong, wrong[:3]
    # By two: refused, but a question of the players themselves, or of a date a row reaches.
    assert apart[its_tie(kind)] >= 4, dict(apart)
    # By one, which is not its key: answered, a table's own rows of no date aside.
    assert alike["match"] >= 12 and alike[its_tie(kind)] <= 1, dict(alike)


@pytest.mark.parametrize("kind", APART_KINDS)
def test_two_columns_measured_to_hold_the_same_values_tie_two_tables_as_one_does(kind):
    measured, unmeasured, wrong = named_by_two_alike(kind, range(20))
    assert not wrong, wrong[:3]
    assert measured["match"] >= 12 and measured[its_tie(kind)] <= 1, dict(measured)
    assert unmeasured[its_tie(kind)] >= 4, dict(unmeasured)
