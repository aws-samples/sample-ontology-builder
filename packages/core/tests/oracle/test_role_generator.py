"""Different relationships to one parent stay distinct in generated SQL and the oracle."""

from collections import defaultdict

import pytest

from oracle.engine import differ
from oracle.generator import (
    DESTINATION,
    LOCATIONS,
    ORIGIN,
    REGION,
    REGIONS,
    ROUTES,
    RandomChooser,
    role_example,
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
    "via",
    [["unknown"], [ORIGIN, DESTINATION], [ORIGIN, REGION], [REGION]],
)
@pytest.mark.parametrize("empty", [False, True])
def test_invalid_selected_paths_are_rejected_even_without_rows(via, empty):
    ex = role_example(RandomChooser(7), "both")
    first, second = ex.spec.dimensions
    ex.spec = ex.spec.model_copy(
        update={"dimensions": [first.model_copy(update={"via": via}), second]}
    )
    if empty:
        ex.world.rows[ROUTES] = []
    out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
    assert out.kind == "refused_both", (via, empty, out.kind, out.detail)
    assert out.undefined == "path.invalid"


def test_omitting_a_role_does_not_choose_the_relationship_with_more_coverage():
    ex = role_example(RandomChooser(7), "both")
    first, second = ex.spec.dimensions
    ex.spec = ex.spec.model_copy(
        update={"dimensions": [first.model_copy(update={"via": []}), second]}
    )
    out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
    assert out.kind == "refused_both", (out.kind, out.detail)
    assert out.undefined == "path.ambiguous"
