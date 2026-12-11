"""The groups of the parts of a drill-across met on their keys (lower_nodes._met: the parts
FULL OUTER JOINed): a part's group meets the group of another part whose keys are not
distinct from its own (same_keys: a group of no value meets the group of no value and no
other, a NaN a NaN, -0 0), and a group a part lacks is a row of its own, that part's figure
0 there (an adding figure, D6). Compiled and run on DuckDB as Trino runs it. Synthetic data."""

import sys
from collections import Counter
from datetime import date
from pathlib import Path

import pytest
import sqlglot
from sqlglot import exp

from core.query.plan import answer_rows, compile_plan
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_overall import KEY_ZEROS, SITES, _alike
from test_query_semantics import _ran, column, join, loaded, snapshot, table

T = date(2026, 7, 31)
DAY = date(2026, 7, 1)
FACTS = ("visits", "payments", "refunds")


def club(site: str, parts: int = 2):
    """Members, each of a site of the knowledge type `site` and a tier, and their visits,
    payments (and refunds: three parts), each joined to its member."""
    facts = [
        table(
            f"club.{name}",
            [
                column(f"{name}_id", "string", "identifier"),
                column("member_id", "string", "identifier"),
                column("amount", "bigint", "measure"),
                column("on_day", "date", "time"),
            ],
            key_columns=[f"{name}_id"],
            key_verified=True,
        )
        for name in FACTS[:parts]
    ]
    members = table(
        "club.members",
        [
            column("member_id", "string", "identifier"),
            column("site", site, "code"),
            column("tier", "bigint", "code"),
        ],
        role="dimension",
        key_columns=["member_id"],
        key_verified=True,
    )
    joins = [join(f.id, "club.members", ("member_id", "member_id")) for f in facts]
    return snapshot([members, *facts], joins)


def asked(parts: int = 2, keys: tuple[str, ...] = ("site",)) -> QuerySpec:
    """The visits counted and the payments (and the refunds) summed, by the members' keys."""
    measures = [{"table": "club.visits", "aggregation": "count", "label": "visits"}]
    measures += [
        {"table": f"club.{name}", "column": "amount", "aggregation": "sum", "label": name}
        for name in FACTS[1:parts]
    ]
    dims = [{"table": "club.members", "column": k, "label": k} for k in keys]
    return QuerySpec.model_validate({"answerable": True, "measures": measures, "dimensions": dims})


def _ons(sql: str) -> list[str]:
    """The conditions the parts are FULL OUTER JOINed on, the second part's first."""
    joins = sqlglot.parse_one(sql, read="trino").find_all(exp.Join)
    return [j.args["on"].sql("trino") for j in joins if j.side == "FULL"]


def _met(known, s: QuerySpec, rows: dict) -> Counter:
    """The answer's rows, each key as GROUP BY holds it (_alike), each as often."""
    planned = compile_plan(known, s, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(known, rows), planned.sql))
    width = len(s.dimensions)
    return Counter(tuple(_alike(v) if i < width else v for i, v in enumerate(r)) for r in got)


@pytest.mark.parametrize("kind", sorted(KEY_ZEROS))
def test_each_key_type_meets_the_parts_on_an_equality_beside_is_not_distinct_from(kind):
    """Trino hashes a FULL OUTER JOIN on an equality alone: beside IS NOT DISTINCT FROM, the
    two sites equal with a site of no value at its type's zero, a NaN too (NaN = NaN is false
    on Trino); IS NOT DISTINCT FROM keeps the groups met its own (conformance met.*, recorded
    on Athena). Not the site's text, where no value was written '∅' and met the site '∅'."""
    zero, floating = KEY_ZEROS[kind]

    def at_zero(key: str) -> str:
        if floating:
            key = f"CASE WHEN NOT IS_NAN({key}) THEN {key} END"
        return f"COALESCE({key}, {zero})"

    planned = compile_plan(club(kind), asked(), today_is=T)
    mine, theirs = 'p0."d0"', 'p1."d0"'
    assert _ons(planned.sql) == [
        f"{at_zero(mine)} = {at_zero(theirs)} AND {mine} IS NOT DISTINCT FROM {theirs}"
    ]


def test_a_key_of_a_type_of_no_zero_meets_the_parts_on_is_not_distinct_from_alone():
    """An ARRAY's `=` is NULL of a NULL element: no equality of two is true of every two not
    distinct, so none is beside it (and Trino casts no ARRAY to text: the old join failed)."""
    planned = compile_plan(club("array<string>"), asked(), today_is=T)
    assert _ons(planned.sql) == ['p0."d0" IS NOT DISTINCT FROM p1."d0"']


def test_a_third_part_meets_the_group_the_two_before_it_hold():
    """The key of a group of the first two parts is the first's, or the second's where the
    first lacks the group: the third part's group meets it as the second met the first."""
    planned = compile_plan(club("string", 3), asked(3), today_is=T)
    met, two = 'p0."d0"', 'COALESCE(p0."d0", p1."d0")'
    assert _ons(planned.sql) == [
        f"COALESCE({met}, '') = COALESCE(p1.\"d0\", '') AND {met} IS NOT DISTINCT FROM p1.\"d0\"",
        f"COALESCE({two}, '') = COALESCE(p2.\"d0\", '') AND {two} IS NOT DISTINCT FROM p2.\"d0\"",
    ]


def test_two_keys_are_each_met_in_their_own_type():
    planned = compile_plan(club("string"), asked(keys=("site", "tier")), today_is=T)
    assert _ons(planned.sql) == [
        'COALESCE(p0."d0", \'\') = COALESCE(p1."d0", \'\') AND p0."d0" IS NOT DISTINCT FROM '
        'p1."d0" AND COALESCE(p0."d1", CAST(0 AS BIGINT)) = COALESCE(p1."d1", CAST(0 AS BIGINT)) '
        'AND p0."d1" IS NOT DISTINCT FROM p1."d1"'
    ]


@pytest.mark.parametrize("kind", sorted(SITES))
def test_each_group_meets_the_other_part_s_group_of_its_site_whatever_its_type(kind):
    """A group of no site meets the other part's group of no site, never the group of the
    zero its join's equality puts it at, nor the site '∅' (the old join's text for no
    value); a NaN meets the NaN's, -0 0's; a group a part lacks is its own row, that part's
    figure 0. Member n visits n + 1 times unless n % 3 == 2 and pays 10 n + 1 unless
    n % 3 == 1, so of each site's groups some are in both parts, some in one. Run on DuckDB,
    where NaN = NaN is true (Trino holds it false: conformance met.double, on Athena)."""
    members, visits, payments = [], [], []
    figures: dict[tuple, list[int]] = {}
    for n, site in enumerate(SITES[kind]):
        members.append((f"m{n}", site, None))
        group = figures.setdefault((_alike(site),), [0, 0])
        if n % 3 != 2:
            visits += [(f"v{n}-{i}", f"m{n}", 1, DAY) for i in range(n + 1)]
            group[0] += n + 1
        if n % 3 != 1:
            payments.append((f"p{n}", f"m{n}", 10 * n + 1, DAY))
            group[1] += 10 * n + 1
    rows = {"club.members": members, "club.visits": visits, "club.payments": payments}
    assert _met(club(kind), asked(), rows) == Counter((*k, *f) for k, f in figures.items())
    # Not vacuous: a group of both parts, and one a part lacks.
    assert any(all(f) for f in figures.values()) and not all(all(f) for f in figures.values())


def test_no_value_and_the_text_it_was_written_as_are_two_groups_in_three_parts():
    """The site of no value visited and refunded, the site '∅' paid and refunded, 'x' only
    visited: three rows, each part's figure in its own group's (the old join met no value
    and '∅' as one text, and wrote the paid '∅' beside the visits of no value)."""
    members = [("a", None, None), ("b", "∅", None), ("c", "x", None)]
    rows = {
        "club.members": members,
        "club.visits": [("v1", "a", 1, DAY), ("v2", "c", 1, DAY)],
        "club.payments": [("p1", "b", 100, DAY)],
        "club.refunds": [("r1", "a", 7, DAY), ("r2", "b", 9, DAY)],
    }
    assert _met(club("string", 3), asked(3), rows) == Counter(
        [(None, 1, 0, 7), ("∅", 0, 100, 9), ("x", 1, 0, 0)]
    )


def test_two_keys_partly_of_no_value_each_meet_their_own_groups():
    """Of a site and a tier (a text and a BIGINT), either of no value, both, neither, at its
    zero or the text '∅': each group of a part meets the other's of the same two alone."""
    keys = [
        (None, 0),
        ("∅", 0),
        ("", None),
        (None, None),
        ("∅", None),
        ("", 0),
        ("north", 7),
    ]
    members = [(f"m{n}", site, tier) for n, (site, tier) in enumerate(keys)]
    # Each pair of keys visited by its first member, paid by its second (same two keys).
    members += [(f"n{n}", site, tier) for n, (site, tier) in enumerate(keys)]
    rows = {
        "club.members": members,
        "club.visits": [(f"v{n}", f"m{n}", 1, DAY) for n in range(len(keys)) if n != 5],
        "club.payments": [(f"p{n}", f"n{n}", 10 + n, DAY) for n in range(len(keys)) if n != 1],
    }
    expected = Counter(
        (site, tier, int(n != 5), 0 if n == 1 else 10 + n) for n, (site, tier) in enumerate(keys)
    )
    assert _met(club("string"), asked(keys=("site", "tier")), rows) == expected
