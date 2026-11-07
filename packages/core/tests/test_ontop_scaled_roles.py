"""Aggregate scaling gets a role without changing the legacy SQL projection."""

import pytest

from core.knowledge.model import KnowledgeSnapshot
from core.query.ontop_head import projected, projected_with_schema
from core.query.ontop_order import analyze_projection, default_order
from core.query.row_cap import at_most

KNOWN = KnowledgeSnapshot(
    project_id="scaling",
    version=1,
    created_at="2026-11-07T00:00:00Z",
    analysis_runs=[],
    tables=[],
    joins=[],
    code_domains=[],
    concepts=[],
    metrics=[],
)
PREFIX = "PREFIX xsd: <http://www.w3.org/2001/XMLSchema#> "


def head(*names):
    return (
        f"ans1({', '.join(names)})\nCONSTRUCT [{', '.join(names)}] ["
        + ", ".join(f"{name}/RDF(c{i},xsd:decimal)" for i, name in enumerate(names))
        + "]\nNATIVE ["
        + ", ".join(f"c{i}" for i in range(len(names)))
        + "]"
    )


def scalar(expression):
    return PREFIX + f"SELECT ({expression} AS ?out) WHERE {{ ?r <urn:v> ?v }}"


@pytest.mark.parametrize(
    "expression",
    [
        "AVG(?v) / 60000",
        "AVG(?v) / 60000.0",
        "AVG(?v) / 6e4",
        "AVG(?v) * 0.001",
        "AVG(?v) * 0",
        "AVG(?v) * -0.5",
        "AVG(?v) / -2",
        "AVG(?v) / +2",
        "AVG(?v) / 60 / 1000 * 100",
        "(AVG(?v) / 60) / 1000",
        "COUNT(DISTINCT ?v) / 100",
        "SUM(?v) * 2",
        "MIN(?v) / 10",
        "MAX(?v) * 2",
    ],
)
def test_supported_aggregate_scaled_by_finite_numeric_literals_is_a_measure(expression):
    analysis = analyze_projection(scalar(expression), head("out"), KNOWN)
    assert analysis.status == "supported"
    assert analysis.outputs == (("out", "measure"),)
    assert not analysis.default_order_keys
    assert not analysis.unsupported_reason and not analysis.invalid_reason


@pytest.mark.parametrize(
    "expression",
    [
        "?v / 60000",
        "60000 / 2",
        "60000 / AVG(?v)",
        "AVG(?v) / COUNT(?v)",
        "AVG(?v) * SUM(?v)",
        "AVG(?v) / ?v",
        "AVG(?v) + 1",
        "ABS(AVG(?v)) / 60000",
        "ROUND(AVG(?v) / 60000)",
        "AVG(?v) / 0",
        "AVG(?v) / -0.0",
        'AVG(?v) / "60000"',
        'AVG(?v) / "60000"^^xsd:string',
        "AVG(?v) * true",
        'AVG(?v) / "NaN"^^xsd:double',
        'AVG(?v) * "INF"^^xsd:double',
        'AVG(?v) / "-INF"^^xsd:double',
        'AVG(?v) / "not-a-number"^^xsd:decimal',
    ],
)
def test_scaling_does_not_certify_raw_values_arbitrary_computation_or_bad_constants(expression):
    analysis = analyze_projection(scalar(expression), head("out"), KNOWN)
    assert analysis.status == "unsupported"
    assert analysis.unsupported_reason == "computed_projection"
    assert not analysis.outputs and not analysis.default_order_keys


def test_a_group_key_is_not_an_aggregate_measure_even_when_scaled():
    source = "SELECT ?g (?g / 60 AS ?out) (COUNT(?r) AS ?n) WHERE { ?r <urn:g> ?g } GROUP BY ?g"
    analysis = analyze_projection(source, head("g", "out", "n"), KNOWN)
    assert analysis.status == "unsupported"
    assert analysis.unsupported_reason == "computed_projection"


@pytest.mark.parametrize("explicit", [False, True])
@pytest.mark.parametrize("slice_", ["", " LIMIT 3 OFFSET 1"])
@pytest.mark.parametrize("grouped", [False, True])
def test_scaled_roles_preserve_exact_projection_order_limits_and_old_absence_of_default_order(
    explicit, slice_, grouped
):
    names = ("g", "out") if grouped else ("out",)
    source = (
        "SELECT "
        + ("?g " if grouped else "")
        + "(AVG(?v) / 60000 AS ?out) WHERE { ?r <urn:v> ?v; <urn:g> ?g }"
        + (" GROUP BY ?g" if grouped else "")
        + (" ORDER BY ASC(?out)" if explicit else "")
        + slice_
    )
    native = (
        "SELECT "
        + ("g AS c0, " if grouped else "")
        + f"COALESCE(AVG(v), 0) / CAST(60000 AS DECIMAL(20, 4)) AS c{int(grouped)}"
        + " FROM dw.samples"
        + (" GROUP BY g" if grouped else "")
        + (f" ORDER BY c{int(grouped)} ASC NULLS FIRST" if explicit else "")
        + slice_
    )
    analysis = analyze_projection(source, head(*names), KNOWN)
    assert analysis.status == "supported"
    assert analysis.outputs == (
        (("g", "dimension"), ("out", "measure")) if grouped else (("out", "measure"),)
    )
    assert analysis.default_order_keys == ()
    old_query = projected(head(*names), native)
    described = projected_with_schema(head(*names), native, analysis.outputs)
    final = default_order(described.query, analysis.default_order_keys)
    assert final.sql("trino") == old_query.sql("trino")
    assert at_most(final.sql("trino"), 1001) == at_most(old_query.sql("trino"), 1001)
    assert bool(final.args.get("order")) is explicit
    assert [column.role for column in described.schema.columns] == (
        ["dimension", "measure"] if grouped else ["measure"]
    )


def test_scaled_and_direct_aggregates_keep_their_distinct_output_roles():
    source = (
        "SELECT ?g (AVG(?v) / 60 AS ?out) (COUNT(?r) AS ?n) "
        "WHERE { ?r <urn:v> ?v; <urn:g> ?g } GROUP BY ?g"
    )
    analysis = analyze_projection(source, head("g", "out", "n"), KNOWN)
    assert analysis.outputs == (("g", "dimension"), ("out", "measure"), ("n", "measure"))
    assert not analysis.default_order_keys


@pytest.mark.parametrize(
    ("given_head", "reason"),
    [("", "missing_head"), ("invalid", "invalid_head"), (head("other"), "projection_mismatch")],
)
def test_newly_supported_scaling_still_requires_the_exact_head_contract(given_head, reason):
    analysis = analyze_projection(scalar("AVG(?v) / 60000"), given_head, KNOWN)
    assert analysis.status == "invalid" and analysis.invalid_reason == reason
    assert not analysis.outputs and not analysis.default_order_keys
