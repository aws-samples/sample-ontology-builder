"""A metadata-only repair cannot change its query behind equal CompValue dictionaries."""

import pytest

from core.query.sparql import same_query_structure

QUERY = (
    "SELECT ?g (SUM(?v) AS ?total) WHERE { ?r <urn:g> ?g; <urn:v> ?v . "
    'FILTER(?g != "ignored") } GROUP BY ?g'
)


def test_whitespace_and_comments_do_not_change_the_computation():
    assert same_query_structure(QUERY, QUERY)
    assert same_query_structure(QUERY, "# comment\n" + QUERY.replace(" WHERE ", "\nWHERE\n"))


@pytest.mark.parametrize(
    "replacement",
    [
        QUERY.replace("SUM(", "COUNT("),
        QUERY.replace("SUM(", "AVG("),
        QUERY.replace("!=", "="),
        QUERY.replace('"ignored"', '"other"'),
        QUERY.replace("urn:v", "urn:other"),
        QUERY.replace("?total", "?renamed"),
        QUERY + " ORDER BY DESC(?total)",
        QUERY + " LIMIT 1000",
        QUERY + " OFFSET 1",
        "not a query",
    ],
)
def test_operator_population_output_and_selection_changes_are_rejected(replacement):
    assert not same_query_structure(QUERY, replacement)
