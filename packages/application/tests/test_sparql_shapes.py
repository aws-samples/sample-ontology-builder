"""SPARQL whose SELECT reads what its GROUP BY does not keep (GROUP BY ?m for
(SUBSTR(…) AS ?m), an expression grouped without a name, a variable beside aggregates)
is not SPARQL 1.1, and Ontop fails on it (a 500): refused before translation with its
code. A translation that drops a projected variable (its GROUP BY lost) would answer a
total for a breakdown: refused before it runs."""

import contextlib
from datetime import date

from application.questions.paths import sparql_path
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.rdf import column_property
from core.query.sparql import dropped_projection, named_keys, ungrouped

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
    assert got.failure_code == "sparql.ungrouped"

    run, translated = path(BOUND, 'SELECT SUM(r1."a") AS "sum1" FROM t r1', ran)
    got = run("월별 매출", SNAPSHOT)
    assert (got.status, len(translated), ran) == ("not_answerable", 1, [])
    assert got.message.startswith("[ontop.projection_dropped]")


OF_LOANS = KnowledgeSnapshot(
    **{
        **SNAPSHOT.model_dump(),
        "tables": [
            {
                "id": "lib.loans",
                "source_id": "s",
                "database": "lib",
                "name": "loans",
                "role": "event",
                "columns": [
                    {"name": "taken_at", "type": "timestamp(3)", "role": "time"},
                    {"name": "late", "type": "boolean", "role": "code"},
                ],
            }
        ],
    }
)
LATE, TAKEN = (f"<{column_property(OF_LOANS, 'lib.loans', c)}>" for c in ("late", "taken_at"))
LOANS = f"?r {LATE} ?late . ?r {TAKEN} ?taken"
THIRTY = '"P30D"^^<http://www.w3.org/2001/XMLSchema#duration>'


def test_an_expression_that_is_an_error_on_every_row_is_passed_on_before_it_is_asked():
    """A moment plus thirty days is no value in SPARQL: the rows its FILTER keeps are none,
    and so are its negation's, with nothing failing. Passed on by its code, and one hidden
    under IF and COALESCE, whose every row would have been counted 0, with it."""
    longer = f"?taken + {THIRTY} > NOW()"
    for sparql in (
        f"SELECT (COUNT(?r) AS ?n) WHERE {{ {LOANS} FILTER({longer}) }}",
        f"SELECT (COUNT(?r) AS ?n) WHERE {{ {LOANS} FILTER(!({longer})) }}",
        f"SELECT (SUM(COALESCE(IF({longer}, 1, 0), 0)) AS ?n) WHERE {{ {LOANS} }}",
        f"SELECT (COUNT(?r) AS ?n) WHERE {{ {LOANS} FILTER(!(YEAR(?taken) = '2026')) }}",
    ):
        ran: list[str] = []
        run, translated = path(sparql, "SELECT 1", ran)
        got = run("30일 넘게 빌린 책", OF_LOANS)
        assert (got.status, translated, ran) == ("not_answerable", [], []), got.message
        assert got.failure_code == "sparql.never_computed"
        assert got.message.startswith("[sparql.never_computed]")
        # What was written goes with it, as with what the other checks pass on.
        assert got.source is not None and "?r" in got.source


def test_a_truth_written_as_text_is_asked_as_the_truth_it_says():
    for written in ("'true'", "1"):
        ran: list[str] = []
        sparql = f"SELECT (COUNT(?r) AS ?n) WHERE {{ {LOANS} FILTER(?late = {written}) }}"
        run, translated = path(sparql, "SELECT 1", ran)
        run("늦은 대출 수", OF_LOANS)
        assert translated == [sparql.replace(written, "true")]


def test_sparql_that_fails_to_parse_twice_fails_the_path_coded_asking_ontop_nothing():
    """BIRD-Interact s2g: SPARQL failing to parse twice ("Expected SelectQuery, found
    'BIND'") ended an English answer not answerable with "[sparql.repair_failed] SPARQL을
    고쳐 …" as its words. The path fails, coded, so the next path runs and its words are
    never the refusal shown (test_refusal_routing)."""
    from core.query.sparql import REPAIR_FAILED

    ran: list[str] = []
    run, translated = path("BIND(1 AS ?x) SELECT ?x WHERE {}", "SELECT 1", ran)
    got = run("How many devices?", SNAPSHOT)
    assert (got.status, got.failure_code, translated, ran) == ("failed", REPAIR_FAILED, [], [])
    assert got.message.startswith(f"[{REPAIR_FAILED}]")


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


def test_the_answer_s_columns_are_the_sparql_s_variables_as_ontop_s_head_makes_them():
    """Ontop's SQL shown by position gave item_type_share six columns (a sum
    twice, a grand total, a 0, the share). The translator's head says how each projected
    variable is made: the path runs the SQL over Ontop's that makes those alone, in the
    SPARQL's order and names. With no head it runs Ontop's SQL as it is. A variable the
    head makes from no native column is passed on."""
    from core.analysis.athena import QueryResult

    sparql = "SELECT ?t (COUNT(?r) AS ?n) WHERE { ?r <urn:x:t> ?t } GROUP BY ?t"
    native = (
        'SELECT r1."t" AS "t1", COUNT(*) AS "v2", 0 AS "v3" FROM "dw"."users" r1 GROUP BY r1."t"'
    )
    head = (
        "ans1(t, n)\nCONSTRUCT [t, n] [n/RDF(BIGINTToVARCHAR(v2),xsd:integer), "
        "t/RDF(t1,xsd:string)]\n   NATIVE [t1, v2, v3]"
    )

    def asked(translated):
        ran: list[str] = []

        class Model:
            def converse(self, **_):
                written = {"answerable": True, "sparql": sparql}
                return {
                    "output": {"message": {"content": [{"toolUse": {"input": written}}]}},
                    "usage": {"inputTokens": 1, "outputTokens": 1},
                }

        def run(table, sql, *checked):
            ran.append(sql)
            return QueryResult(["t", "n"], [["a", "2"]], 0)

        got = sparql_path(
            project_id="p",
            client=Model(),
            model_id="m",
            today=date(2026, 7, 30),
            translate=lambda *_: translated,
            run_sql=lambda _: run,
        )("유형별 사용자 수", SNAPSHOT)
        return got, ran

    got, [sql] = asked({"sql": native, "head": head})
    assert got.status == "answered", got.message
    assert sql.startswith('SELECT "ontop"."t1" AS "t", "ontop"."v2" AS "n" FROM (')
    assert '"v3" AS' not in sql.split(" FROM (")[0]
    # The SQL shown is the one run.
    assert got.sql == sql
    # No head (an older translator): Ontop's SQL as it is.
    _, [plain] = asked({"sql": native})
    assert '"ontop"' not in plain and '"v3"' in plain
    # A variable no native column holds (a constant Ontop proved): passed on, not run,
    # its columns not shown by position.
    constant = head.replace("n/RDF(BIGINTToVARCHAR(v2),xsd:integer)", 'n/"0"^^xsd:integer')
    passed, ran = asked({"sql": native, "head": constant})
    assert passed.status == "not_answerable" and ran == []
    assert (
        passed.message.startswith("[ontop.projection_unread]") and "n: a constant" in passed.message
    )
    # One native column may make two variables: the head says how, so none is dropped.
    one = (
        "ans1(t, n)\nCONSTRUCT [t, n] [n/RDF(t1,xsd:string), t/RDF(t1,xsd:string)]\n   NATIVE [t1]"
    )
    got, [sql] = asked({"sql": 'SELECT r1."t" AS "t1" FROM "dw"."users" r1', "head": one})
    assert got.status == "answered"
    assert sql.startswith('SELECT "ontop"."t1" AS "t", "ontop"."t1" AS "n" FROM (')


def test_an_average_is_run_without_the_zero_ontop_writes_for_no_value():
    """In Ontop's SQL and in the column its head makes (query/ontop_averages.py): a team
    nobody scored has no average, and is not one that averages 0."""
    from core.analysis.athena import QueryResult

    sparql = (
        "SELECT ?t (AVG(?v) AS ?a) WHERE { ?r <urn:x:t> ?t OPTIONAL { ?r <urn:x:v> ?v } } "
        "GROUP BY ?t ORDER BY ?a LIMIT 3"
    )
    native = (
        'SELECT AVG(r1."v") AS "avg1", r1."t" AS "t1" FROM "dw"."users" r1 GROUP BY r1."t" '
        'ORDER BY COALESCE(AVG(r1."v"),0) NULLS FIRST LIMIT 3'
    )
    head = (
        "ans1(t, a)\nCONSTRUCT [t, a] [a/RDF(DOUBLE PRECISIONToVARCHAR(COALESCE2(avg1,"
        '"0"^^BIGINT)),IF_THEN_ELSE(IS_NOT_NULL(avg1),xsd:double,xsd:integer)), '
        "t/RDF(t1,xsd:string)]\n   NATIVE [avg1, t1]"
    )

    class Model:
        def converse(self, **_):
            written = {"answerable": True, "sparql": sparql}
            return {
                "output": {"message": {"content": [{"toolUse": {"input": written}}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }

    ran: list[str] = []

    def run(table, sql, *checked):
        ran.append(sql)
        return QueryResult(["t", "a"], [["red", "3.5"], ["blue", None]], 0)

    got = sparql_path(
        project_id="p",
        client=Model(),
        model_id="m",
        today=date(2026, 7, 30),
        translate=lambda *_: {"sql": native, "head": head},
        run_sql=lambda _: run,
    )("평균이 낮은 팀 셋", SNAPSHOT)
    assert got.status == "answered", got.message
    [sql] = ran
    assert "COALESCE" not in sql and "NULLS FIRST" not in sql
    assert '"ontop"."avg1" AS "a"' in sql


def test_ontop_s_sql_reads_a_containment_as_a_word_whatever_the_case():
    """A text's containment is read whatever its letters' case on every path."""
    ran: list[str] = []
    native = 'SELECT r1."d" AS "d1" FROM "dw"."users" r1 WHERE r1."d" LIKE \'%Diabetes%\''
    run, _ = path(
        'SELECT ?d WHERE { ?r <urn:x:d> ?d FILTER(CONTAINS(?d, "Diabetes")) }', native, ran
    )
    with contextlib.suppress(AttributeError):  # the stub runner returns no rows
        run("당뇨병 환자", SNAPSHOT)
    # The term as a word of the text, whatever its case (query/words.py).
    assert ran and "REGEXP_LIKE(LOWER(r1." in ran[0] and ")diabetes(" in ran[0]
