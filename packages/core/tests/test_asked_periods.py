"""What a SPARQL asks of a dated table's days, read so that a pin built from it never
narrows past a row the table gives: only comparisons holding for every such row count
(a FILTER's && terms over the table's pattern, a triple's fixed value); a bound under
||, !, NOT EXISTS, MINUS, OPTIONAL, one UNION branch or another subquery, a != or a
comparison of two variables leaves the table unbounded."""

import pytest
from test_ontop_joins import SNAPSHOT, _p

from core.query.sparql import Unreadable, asked_periods

AMT, DT = _p("dw.sales", "amt"), _p("dw.sales", "base_dt")
READ = f"?r {AMT} ?a . ?r {DT} ?d ."


def _asked(body: str, tail: str = "") -> object:
    return asked_periods(SNAPSHOT, f"SELECT (SUM(?a) AS ?s) WHERE {{ {body} }} {tail}")["dw.sales"]


def test_a_conjunctive_filter_bounds_the_table():
    asked = _asked(f'{READ} FILTER(?d >= "2026-07-28" && ?d < "2026-07-30")')
    assert asked.bounds == (("base_dt", ">=", "2026-07-28"), ("base_dt", "<", "2026-07-30"))
    assert not asked.grains


def test_an_optional_value_of_a_row_the_pattern_reads_is_bounded_with_it():
    """OPTIONAL { ?r <column> ?v } reads the rows the pattern beside it gives, so with
    their bounds (unrequired_properties writes a column nothing requires so)."""
    guid = _p("dw.sales", "guid")
    period = 'FILTER(?d >= "2026-07-28" && ?d < "2026-07-30")'
    bounds = (("base_dt", ">=", "2026-07-28"), ("base_dt", "<", "2026-07-30"))
    assert _asked(f"{READ} OPTIONAL {{ ?r {guid} ?g }} {period}").bounds == bounds
    assert (
        _asked(f"{READ} OPTIONAL {{ ?r {guid} ?g }} OPTIONAL {{ ?r {AMT} ?b }} {period}").bounds
        == bounds
    )
    # One reading another row (its subject not the pattern's) is not.
    assert _asked(f"{READ} OPTIONAL {{ ?o {guid} ?g }} {period}").bounds is None


@pytest.mark.parametrize(
    "asked",
    [
        "SELECT (SUM(IF(EXISTS {{ {it} }}, ?a, 0)) AS ?s) WHERE {{ {rows} }}",
        "SELECT ?a (EXISTS {{ {it} }} AS ?x) WHERE {{ {rows} }}",
        "SELECT ?a WHERE {{ {rows} }} GROUP BY ?a HAVING(EXISTS {{ {it} }})",
        "SELECT ?a WHERE {{ {rows} }} ORDER BY (EXISTS {{ {it} }})",
    ],
)
def test_an_exists_of_a_select_a_having_or_an_order_bounds_nothing(asked):
    """The parser leaves such a pattern as it is written, its FILTER beside the triples:
    what it reads is read whole, and the rows around it by their own period."""
    rows = f'{READ} FILTER(?d >= "2026-07-28" && ?d < "2026-07-30")'
    same = f"?q {DT} ?e FILTER(?e > '2026-07-28')"
    other = f"?q {_p('dw.users', 'guid')} ?g FILTER(?g > 'a')"
    read = [asked_periods(SNAPSHOT, asked.format(it=it, rows=rows)) for it in (same, other)]
    assert [r["dw.sales"].bounds for r in read] == [
        None,
        (("base_dt", ">=", "2026-07-28"), ("base_dt", "<", "2026-07-30")),
    ]


def test_a_fixed_value_and_an_in_list_bound_it():
    assert _asked(f'?r {AMT} ?a . ?r {DT} "2026-07-29" .').bounds == (
        ("base_dt", "=", "2026-07-29"),
    )
    assert _asked(f'{READ} FILTER(?d IN ("2026-07-27", "2026-07-29"))').bounds == (
        ("base_dt", ">=", "2026-07-27"),
        ("base_dt", "<=", "2026-07-29"),
    )


@pytest.mark.parametrize(
    "body",
    [
        f'{READ} FILTER(?d < "2026-07-28" || ?d > "2026-07-28")',
        f'{READ} FILTER(!(?d < "2026-07-28"))',
        f'{READ} FILTER(?d != "2026-07-28")',
        f"{READ} ?r {DT} ?e . FILTER(?d < ?e)",
        f'?r {AMT} ?a . OPTIONAL {{ ?r {DT} ?d FILTER(?d >= "2026-07-28") }}',
        f'{{ {READ} FILTER(?d >= "2026-07-28") }} UNION {{ {READ} }}',
        f'?r {AMT} ?a . MINUS {{ ?r {DT} ?d FILTER(?d >= "2026-07-28") }}',
        f'?r {AMT} ?a . FILTER NOT EXISTS {{ ?r {DT} ?d FILTER(?d >= "2026-07-28") }}',
        # Days in a NOT EXISTS's ; and , list, one run of the subject's terms to the parser.
        f'?r {AMT} ?a . FILTER NOT EXISTS {{ ?r {AMT} ?b ; {DT} "2026-07-28" , "2026-07-29" }}',
        f'?r {AMT} ?a . {{ SELECT ?r WHERE {{ ?r {DT} ?d FILTER(?d >= "2026-07-28") }} }}',
        READ,
    ],
)
def test_a_bound_not_holding_for_every_row_leaves_the_table_unbounded(body):
    asked = _asked(body)
    assert asked.bounds is None
    # Compared all the same (not a question with no period), but for the table alone.
    assert asked.compared == (body != READ)


def test_a_period_written_as_text_is_compared_without_bounds():
    asked = _asked(f'{READ} FILTER(SUBSTR(?d, 1, 7) = "2026-07")')
    assert (asked.bounds, asked.compared) == (None, True)


def test_a_filter_over_both_union_branches_bounds_both():
    body = f'{{ {{ {READ} }} UNION {{ {READ} }} }} FILTER(?d >= "2026-07-28")'
    assert _asked(body).bounds == (("base_dt", ">=", "2026-07-28"),)


def test_a_grain_is_a_group_by_a_date_or_what_is_made_of_one():
    assert _asked(READ, "GROUP BY ?d").grains == ("base_dt",)
    assert _asked(f"{READ} BIND(SUBSTR(?d, 1, 7) AS ?m)", "GROUP BY ?m").grains == ("base_dt",)
    assert not _asked(f"{READ} ?r {_p('dw.sales', 'guid')} ?g", "GROUP BY ?g").grains


def test_unreadable_sparql_is_said():
    with pytest.raises(Unreadable):
        asked_periods(SNAPSHOT, "SELECT ?a WHERE { ?r ")
