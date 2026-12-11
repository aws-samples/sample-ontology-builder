"""A figure of one table's values computed over rows that repeat them: a site's reading
averaged over its devices' pings weighs the site by its pings, and a site of none is not
in the answer. Told the writer once, from the pattern's structure and the joins'
cardinality, and taken as it comes back (the question may weigh them so). The writers of
SQL and SPARQL are told the population and the rates' grain alike. Synthetic tables."""

import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table
from test_sparql_loop import Model

from core.knowledge.model import JoinKnowledge
from core.knowledge.rdf import column_property, join_property, table_class
from core.prompts import text
from core.query import direct, intent, sparql
from core.query.repeated_values import repeated_values
from core.query.sparql import Unreadable, to_sparql

SITES = table(
    "d.sites",
    [
        column("site", "string", "identifier"),
        column("phase", "string", "code"),
        column("dist", "double", "measure"),
    ],
    role="dimension",
    label="Sites",
    key_columns=["site"],
    key_verified=True,
)
DEVICES = table(
    "d.devices",
    [column("dev", "string", "identifier"), column("site", "string", "identifier")],
    role="dimension",
    label="Devices",
    key_columns=["dev"],
    key_verified=True,
)
PINGS = table(
    "d.pings",
    [
        column("ping", "string", "identifier"),
        column("dev", "string", "identifier"),
        column("power", "double", "measure"),
    ],
    label="Pings",
    key_columns=["ping"],
    key_verified=True,
)
# One card per site at most: a child that repeats no site.
CARDS = table(
    "d.cards",
    [column("site", "string", "identifier"), column("score", "double", "measure")],
    role="dimension",
    label="Cards",
    key_columns=["site"],
    key_verified=True,
)
ONE = JoinKnowledge(
    id="d.cards->d.sites",
    child_table="d.cards",
    parent_table="d.sites",
    pairs=[("site", "site")],
    cardinality="1:1",
    inner_safe=True,
)
KNOWN = snapshot(
    [SITES, DEVICES, PINGS, CARDS],
    [
        join("d.devices", "d.sites", ("site", "site")),
        join("d.pings", "d.devices", ("dev", "dev")),
        ONE,
    ],
)


def c(table_id: str, name: str) -> str:
    return f"<{column_property(KNOWN, table_id, name)}>"


def j(child: str, parent: str) -> str:
    return f"<{join_property(KNOWN, f'{child}->{parent}')}>"


PING = f"<{table_class(KNOWN, 'd.pings')}>"
SITE = f"<{table_class(KNOWN, 'd.sites')}>"
# Each site's pings through its devices.
REACH = f"?p {j('d.pings', 'd.devices')} ?v . ?v {j('d.devices', 'd.sites')} ?s ."
OWN = f"?s {c('d.sites', 'site')} ?st . ?s {c('d.sites', 'dist')} ?d ."

# The answer as written for "each site's average and its count over 0.5" (both of the
# site's own value), over its pings.
OVER_PINGS = (
    "SELECT ?st (AVG(1 - ?d / 180) AS ?a) (SUM(IF(1 - ?d / 180 > 0.5, 1, 0)) AS ?n) "
    f"WHERE {{ ?p a {PING} . {REACH} {OWN} }} GROUP BY ?st"
)
# The same written over the sites, the pings counted per site apart.
OVER_SITES = (
    "SELECT ?st (AVG(1 - ?d / 180) AS ?a) (SAMPLE(?k) AS ?pings) "
    f"WHERE {{ ?s a {SITE} . {OWN} OPTIONAL {{ SELECT ?s (COUNT(?p) AS ?k) "
    f"WHERE {{ {REACH} }} GROUP BY ?s }} }} GROUP BY ?st"
)


def test_a_site_s_own_value_aggregated_over_its_pings_is_said_with_the_sites_lost():
    [said] = repeated_values(KNOWN, OVER_PINGS)
    assert "Sites의 값만 집계" in said and "Devices, Pings" in said
    assert "행이 없는 Sites 행은 빠집니다" in said and "OPTIONAL" in said


def test_pings_under_optional_still_repeat_the_site_but_lose_none():
    optional = (
        f"SELECT ?st (AVG(?d) AS ?a) WHERE {{ ?s a {SITE} . {OWN} OPTIONAL {{ {REACH} }} }} "
        "GROUP BY ?st"
    )
    [said] = repeated_values(KNOWN, optional)
    assert "Pings" in said and "빠집니다" not in said


@pytest.mark.parametrize(
    "sparql",
    [
        OVER_SITES,
        # A ping's own value per site: each ping is met once.
        f"SELECT ?st (AVG(?w) AS ?a) WHERE {{ {REACH} ?p {c('d.pings', 'power')} ?w . {OWN} }} "
        "GROUP BY ?st",
        # The pings counted: the count is theirs.
        f"SELECT ?st (COUNT(?p) AS ?n) WHERE {{ {REACH} {OWN} }} GROUP BY ?st",
        # Distinct sites, the highest distance: a row met twice changes neither.
        f"SELECT (COUNT(DISTINCT ?s) AS ?n) (MAX(?d) AS ?m) WHERE {{ {REACH} {OWN} }}",
        # Grouped by the ping: one ping a group.
        f"SELECT ?p (AVG(?d) AS ?a) WHERE {{ {REACH} {OWN} }} GROUP BY ?p",
        # A one-to-one child repeats no site.
        f"SELECT ?st (AVG(?d) AS ?a) (AVG(?x) AS ?b) WHERE {{ {OWN} "
        f"?k {j('d.cards', 'd.sites')} ?s . ?k {c('d.cards', 'score')} ?x }} GROUP BY ?st",
        # Rows tied by an equal value, not a join: their cardinality is not known.
        f"SELECT ?st (AVG(?d) AS ?a) WHERE {{ {OWN} ?v {c('d.devices', 'site')} ?st }} "
        "GROUP BY ?st",
        # Counted rows, whatever they are.
        f"SELECT ?st (COUNT(*) AS ?n) WHERE {{ {REACH} {OWN} }} GROUP BY ?st",
    ],
    ids=["per-site", "child-value", "child-count", "distinct-max", "child-key", "one-to-one",
         "equal-value", "star"],
)  # fmt: skip
def test_figures_no_row_repeats_are_not_said(sparql):
    assert repeated_values(KNOWN, sparql) == []


def test_a_sum_bound_first_is_read_through_its_bind():
    bound = f"SELECT ?st (SUM(?x) AS ?t) WHERE {{ {REACH} {OWN} BIND(?d * 2 AS ?x) }} GROUP BY ?st"
    assert len(repeated_values(KNOWN, bound)) == 1


def test_a_list_in_a_bound_exists_is_read_as_its_triples_written_one_per_line():
    """rdflib keeps an EXISTS's pattern as parsed: one subject's `;` list is one run of its
    terms (s p1 o1 s p2 o2). The group's patterns read a BIND's EXISTS (a FILTER's they do
    not): its list read as its triples, the site's own values, said as without it."""
    phase, dist = c("d.sites", "phase"), c("d.sites", "dist")
    lines = f"BIND(EXISTS {{ ?s {phase} ?ph . ?s {dist} ?x }} AS ?f)"
    listed = lines.replace(f"?ph . ?s {dist}", f"?ph ; {dist}")
    [said] = repeated_values(KNOWN, OVER_PINGS)
    for exists in (listed, lines):
        sparql = OVER_PINGS.replace("} GROUP BY", f"{exists} }} GROUP BY")
        assert repeated_values(KNOWN, sparql) == [said]


def test_unreadable_sparql_is_said_so():
    with pytest.raises(Unreadable):
        repeated_values(KNOWN, "SELECT WHERE {")


def _ask(model: Model):
    written, _ = to_sparql("각 사이트의 평균 간섭", KNOWN, model, "m", date(2026, 7, 30))
    return written


def test_the_writer_is_told_once_and_its_rewrite_is_taken():
    model = Model(
        {"answerable": True, "sparql": OVER_PINGS}, {"answerable": True, "sparql": OVER_SITES}
    )
    assert _ask(model).sparql == OVER_SITES
    said = model.sent[1][-1]["content"][0]["text"]
    assert said.startswith("같은 행의 값을 여러 번 집계합니다") and "Pings" in said


def test_the_same_weighing_again_is_taken_the_question_may_ask_it():
    model = Model(
        {"answerable": True, "sparql": OVER_PINGS}, {"answerable": True, "sparql": OVER_PINGS}
    )
    written = _ask(model)
    assert written.answerable and written.sparql == OVER_PINGS and len(model.sent) == 2


def test_both_writers_are_told_the_population_and_the_rates_grain_the_spec_writer_neither():
    for rule in ("query/semantics/population", "query/semantics/rates"):
        passage = text(rule)
        assert passage in sparql.system() and passage in direct.system()
        assert passage not in intent.system_all()
