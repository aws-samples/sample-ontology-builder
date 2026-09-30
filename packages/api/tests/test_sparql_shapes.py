"""SPARQL whose SELECT reads what its GROUP BY does not keep (GROUP BY ?m for
(SUBSTR(…) AS ?m), an expression grouped without a name, a variable beside aggregates)
is not SPARQL 1.1, and Ontop fails on it (a 500): refused before translation with its
code. A translation that drops a projected variable (its GROUP BY lost) would answer a
total for a breakdown: refused before it runs."""

from datetime import date

from knoria_api.paths import sparql_path
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.sparql import dropped_projection, named_keys, ungrouped

ROWS = "?r <urn:x:d> ?d . ?r <urn:x:a> ?a"
MONTH = "SUBSTR(STR(?d), 1, 7)"
ALIASED = f"SELECT ({MONTH} AS ?m) (SUM(?a) AS ?s) WHERE {{ {ROWS} }} GROUP BY ?m"
BY_EXPRESSION = f"SELECT ?m (SUM(?a) AS ?s) WHERE {{ {ROWS} }} GROUP BY ({MONTH} AS ?m)"
BOUND = f"SELECT ?m (SUM(?a) AS ?s) WHERE {{ {ROWS} . BIND({MONTH} AS ?m) }} GROUP BY ?m"


UNNAMED = f"SELECT ({MONTH} AS ?m) (SUM(?a) AS ?s) WHERE {{ {ROWS} }} GROUP BY ({MONTH})"
BESIDE = "SELECT ?d (SUM(?a) AS ?s) WHERE { ?r <urn:x:d> ?d . ?r <urn:x:a> ?a }"
KEYED = "SELECT ?d (SUM(?a) AS ?s) WHERE { ?r <urn:x:d> ?d . ?r <urn:x:a> ?a } GROUP BY ?d"


def test_a_select_reading_what_the_group_by_does_not_keep_is_found_and_the_standard_forms_are_not():
    # Grouped on a SELECT expression's name, on an expression without one, on nothing.
    assert [ungrouped(q) for q in (ALIASED, UNNAMED, BESIDE)] == [["d"], ["d"], ["d"]]
    assert [ungrouped(q) for q in (BY_EXPRESSION, BOUND, KEYED)] == [[], [], []]


def test_a_translation_with_fewer_columns_than_the_sparql_projects_is_found():
    assert dropped_projection(BOUND, 'SELECT SUM(r1."a") AS "sum1" FROM t r1')
    assert not dropped_projection(
        BOUND, 'SELECT r1."m" AS "v1", SUM(r1."a") AS "s" FROM t r1 GROUP BY 1'
    )


def path(sparql, sql, ran):
    class Model:
        def converse(self, **_):
            written = {"answerable": True, "sparql": sparql}
            return {
                "output": {"message": {"content": [{"toolUse": {"input": written}}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }

    translated: list[str] = []

    def translate(*args):
        translated.append(args[2])
        return {"sql": sql}

    run = sparql_path(
        project_id="p",
        client=Model(),
        model_id="m",
        today=date(2026, 7, 30),
        translate=translate,
        run_sql=lambda _: lambda table, sql: ran.append(sql),
    )
    return run, translated


SNAPSHOT = KnowledgeSnapshot(
    project_id="p",
    version=1,
    created_at="2026-07-30T00:00:00Z",
    analysis_runs=[],
    tables=[],
    joins=[],
    code_domains=[],
    concepts=[],
    metrics=[],
)


def test_the_path_refuses_both_before_asking_ontop_or_the_warehouse():
    ran: list[str] = []
    run, translated = path(ALIASED, "SELECT 1", ran)
    got = run("월별 매출", SNAPSHOT)
    assert (got.status, translated, ran) == ("not_answerable", [], [])
    assert got.message.startswith("[sparql.ungrouped]")

    run, translated = path(BOUND, 'SELECT SUM(r1."a") AS "sum1" FROM t r1', ran)
    got = run("월별 매출", SNAPSHOT)
    assert (got.status, len(translated), ran) == ("not_answerable", 1, [])
    assert got.message.startswith("[ontop.projection_dropped]")


REPEATED = f"SELECT ({MONTH} AS ?월) (SUM(?a) AS ?s) WHERE {{ {ROWS} }} GROUP BY ({MONTH} AS ?월)"


def test_a_group_key_the_select_writes_out_again_is_read_by_its_name():
    assert ungrouped(REPEATED) == ["d"]
    named = named_keys(REPEATED)
    assert named.startswith("SELECT ?월 (SUM(?a) AS ?s) WHERE")
    assert ungrouped(named) == []
    # A key grouped on without its name is named there.
    unnamed = named_keys(UNNAMED)
    assert f"GROUP BY ({MONTH} AS ?m)" in unnamed and ungrouped(unnamed) == []
    # Anything else is left as written.
    assert named_keys(ALIASED) == ALIASED and named_keys(BOUND) == BOUND
