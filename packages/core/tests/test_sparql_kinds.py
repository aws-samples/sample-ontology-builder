"""An expression that is an error on every row by the kinds of its values (a truth compared
with text, a moment plus thirty days) drops the rows of a FILTER and of its negation,
shows no value, and is hidden by COALESCE and IF: found by the columns' types alone,
wherever it stands. A true or false written as text or as 1 or 0 beside a column of
truths, and a text tagged with a language, are written as the column holds them."""

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import XSD
from test_ontop_who import SNAPSHOT as WHO
from test_query_semantics import column, snapshot, table

from core.knowledge.rdf import column_property
from core.query.sparql import literal_mismatches, parse
from core.query.sparql_kinds import as_held, never_computed

LOANS = table(
    "lib.loans",
    [
        column("taken_at", "timestamp(3)", "time"),
        column("due_on", "date", "time"),
        column("back_on", "date", "time"),
        column("late", "boolean", "code"),
        column("fee", "decimal(10,2)", "measure"),
        column("copies", "bigint", "measure"),
        column("title", "varchar(80)", "dimension"),
        column("tags", "array(varchar)", "dimension"),
    ],
)
SNAPSHOT = snapshot([LOANS])
DAY = '"2026-07-01"^^xsd:date'
MOMENT = '"2026-07-01T00:00:00"^^xsd:dateTime'
MONTH = '"P30D"^^xsd:duration'


def iri(name: str) -> str:
    return f"<{column_property(SNAPSHOT, 'lib.loans', name)}>"


BINDS = " ".join(f"?r {iri(c.name)} ?{c.name} ." for c in LOANS.columns)


def kept(filter_: str) -> str:
    return f"SELECT ?r WHERE {{ {BINDS} FILTER({filter_}) }}"


def shown(expression: str) -> str:
    return f"SELECT ?r ?x WHERE {{ {BINDS} BIND({expression} AS ?x) }}"


NEVER = [
    "?copies = '1'",
    "?copies != '1'",
    "?copies < '1'",
    "?copies IN (1, '2')",
    "?copies NOT IN (1, '2')",
    "?title = 1",
    "?title != 1",
    "?late = 'yes'",
    "?due_on = '2026-07-01'",
    "?due_on != '2026-07-01'",
    f"?title >= {DAY}",
    f"?taken_at >= {DAY}",
    f"?due_on <= {MOMENT}",
    "?taken_at = ?due_on",
    "?copies = ?title",
    "STR(?due_on) = ?due_on",
    "YEAR(?taken_at) = '2026'",
    "?late = 'on' || ?copies > 0",
    "?copies > 0 && ?late != 'off'",
    "!(?copies = '1')",
    "!(?late = 'yes')",
    "COALESCE(?title = 1, true)",
    "IF(?title = 1, false, true)",
    "COALESCE(?copies, ?fee) = '1'",
    "IF(?late, ?copies, 0) = '1'",
    "?title + 1 > 0",
    "?due_on - ?back_on > 7",
    f"?taken_at + {MONTH} > {MOMENT}",
    f"!(?taken_at + {MONTH} > {MOMENT})",
    f"?due_on - {MONTH} <= ?back_on",
    "-?title < 0",
    "CONTAINS(?copies, '1')",
    "REGEX(?copies, '1')",
    "STRLEN(?copies) > 1",
    "SUBSTR(?due_on, 1, 7) = '2026-07'",
    "MONTH(?title) = 7",
    "ROUND(?title) = 7",
    "xsd:integer(?due_on) > 0",
    "xsd:date(?copies) = ?due_on",
    "HOURS(?due_on) = 7",
    "!?due_on",
    "?late && ?taken_at",
    "CONTAINS(?title, STRLANG('a', 'en'))",
]
COMPUTED = [
    "?copies = 1",
    "?fee >= 1.5",
    "?copies = ?fee",
    "?copies IN (1, 2.0)",
    "?title = 'A'",
    "?late = true",
    "?late",
    "!?late",
    "?late = 'true'^^xsd:boolean",
    f"?due_on >= {DAY}",
    f"?taken_at >= {MOMENT}",
    f"xsd:date(?taken_at) = {DAY}",
    f"xsd:dateTime(?due_on) >= {MOMENT}",
    "STR(?due_on) = '2026-07-01'",
    "SUBSTR(STR(?due_on), 1, 7) = '2026-07'",
    "YEAR(?due_on) = 2026 && MONTH(?taken_at) = 7",
    "?due_on = ?back_on",
    "xsd:integer(?title) + ?copies > 1",
    "COALESCE(?copies, 0) * 2 > ?fee",
    "IF(?late, 1, 0) = 1",
    "CONTAINS(LCASE(?title), 'a')",
    "REGEX(?title, 'a', 'i')",
    "CONCAT(?title, STR(?copies)) = 'A1'",
    "BOUND(?copies) = true",
    "HOURS(?taken_at) = 7",
    "?copies",
    "?title && !?copies",
    "CONTAINS(STRLANG(?title, 'en'), 'a'@en)",
    # Not known: a column of another type, another vocabulary's function, two kinds in one.
    "?tags = 1",
    "?tags = 'a'",
    "<urn:f:days>(?due_on, ?back_on) > 7",
    "IF(?late, ?copies, ?title) = '1'",
    # A row is a node: not equal to a value, and no error.
    "?r != 'A'",
]


@pytest.mark.parametrize("filter_", NEVER)
def test_an_error_on_every_row_is_found_by_the_kinds_of_its_values(filter_):
    assert never_computed(SNAPSHOT, kept(filter_))
    # Shown, summed or hidden, it is the same error.
    assert never_computed(SNAPSHOT, shown(filter_))
    assert never_computed(SNAPSHOT, shown(f"COALESCE(IF({filter_}, 1, 0), 0)"))
    assert never_computed(SNAPSHOT, f"SELECT (SUM(IF({filter_}, 1, 0)) AS ?n) WHERE {{ {BINDS} }}")
    assert never_computed(
        SNAPSHOT, f"SELECT ?r WHERE {{ {BINDS} FILTER NOT EXISTS {{ {BINDS} FILTER({filter_}) }} }}"
    )


@pytest.mark.parametrize("filter_", COMPUTED)
def test_an_expression_some_row_gives_a_value_or_not_known_to_be_an_error_is_not(filter_):
    assert never_computed(SNAPSHOT, kept(filter_)) == []
    assert never_computed(SNAPSHOT, shown(filter_)) == []


def test_a_truth_written_as_its_column_holds_it_parts_the_rows_with_its_negation():
    """An error is not false: as written, the text 'true' beside a truth keeps no row, and
    nor does its negation. Written as the truth it says, each row is in one of the two."""
    rows = Graph()
    for n, late in enumerate((True, False, False)):
        rows.add((URIRef(f"urn:r:{n}"), URIRef(iri("late")[1:-1]), Literal(late)))

    def count(filter_: str) -> int:
        asked = f"SELECT ?r WHERE {{ ?r {iri('late')} ?late FILTER({filter_}) }}"
        return len(list(rows.query(as_held(SNAPSHOT, asked))))

    for true, other in (("?late = 'true'", "!(?late = 'true')"), ("?late = 1", "?late != 1")):
        assert (count(true), count(other)) == (1, 2)
        assert count(f"{true} || {other}") == 3


@pytest.mark.parametrize(
    "sparql",
    [
        f"SELECT (SUM(?title) AS ?n) WHERE {{ {BINDS} }}",
        f"SELECT (AVG(?late) AS ?n) WHERE {{ {BINDS} }}",
        f"SELECT (SUM(?back_on - ?due_on) AS ?n) WHERE {{ {BINDS} }}",
        # An aggregate's own kind: a count beside text, the latest day beside a moment.
        f"SELECT ?title WHERE {{ {BINDS} }} GROUP BY ?title HAVING(COUNT(?r) > '10')",
        f"SELECT ?title WHERE {{ {BINDS} }} GROUP BY ?title HAVING(MAX(?due_on) > {MOMENT})",
        # Through a BIND, a GROUP BY's name, a subquery's and a VALUES's.
        f"SELECT ?r WHERE {{ {BINDS} BIND(YEAR(?due_on) AS ?y) FILTER(?y = '2026') }}",
        f"SELECT ?y (COUNT(?r) AS ?n) WHERE {{ {BINDS} }} GROUP BY (YEAR(?due_on) AS ?y) "
        "HAVING(?y = '2026')",
        f"SELECT ?r WHERE {{ {BINDS} {{ SELECT (MAX(?d) AS ?last) WHERE {{ ?q {iri('due_on')} ?d "
        f"}} }} FILTER(?last = ?taken_at) }}",
        f"SELECT ?r WHERE {{ {BINDS} VALUES ?n {{ 1 2 }} FILTER(?title = ?n) }}",
        # Where two patterns meet: a name for two columns' values, or a list's.
        f"SELECT ?r WHERE {{ ?r {iri('copies')} ?v . ?q {iri('title')} ?v }}",
        f"SELECT ?r WHERE {{ {{ ?r {iri('due_on')} ?v FILTER(?v > {DAY}) }} "
        f"{{ ?q {iri('taken_at')} ?v }} }}",
        f"SELECT ?r WHERE {{ VALUES ?v {{ 1 '2' }} ?r {iri('copies')} ?v }}",
        f"SELECT ?r WHERE {{ ?r {iri('late')} ?v }} VALUES ?v {{ 'yes' }}",
        # The greatest and the least of a column are of its kind.
        f"SELECT ?late WHERE {{ {BINDS} }} GROUP BY ?late HAVING(MAX(?title) > 3)",
        f"SELECT ?late WHERE {{ {BINDS} }} GROUP BY ?late HAVING(MIN(?title) > 3)",
        # The rows an OPTIONAL and a MINUS keep are those of the pattern before them.
        f"SELECT ?r WHERE {{ ?r {iri('copies')} ?v OPTIONAL {{ ?r {iri('title')} ?t }} "
        f"{{ ?r {iri('late')} ?v }} }}",
        f"SELECT ?r WHERE {{ ?r {iri('copies')} ?v MINUS {{ ?r {iri('title')} ?t }} "
        f"{{ ?r {iri('late')} ?v }} }}",
        f"SELECT ?r WHERE {{ {{ SELECT DISTINCT ?v WHERE {{ ?q {iri('title')} ?v }} }} "
        f"?r {iri('copies')} ?v }}",
        # Read as true or false: a day is neither.
        f"SELECT ?r WHERE {{ {BINDS} FILTER(?due_on) }}",
        f"SELECT (SUM(IF(?due_on, 1, 0)) AS ?n) WHERE {{ {BINDS} }}",
        # The value a triple asks its column to be.
        f"SELECT ?r WHERE {{ ?r {iri('copies')} '1' }}",
        f"SELECT ?r WHERE {{ {BINDS} FILTER NOT EXISTS {{ ?r {iri('late')} 'yes' }} }}",
        f"SELECT ?r WHERE {{ {BINDS} }} ORDER BY DESC(?due_on - ?back_on)",
    ],
)
def test_a_kind_is_followed_to_where_its_value_is_read(sparql):
    assert never_computed(SNAPSHOT, sparql)


def test_a_name_given_two_kinds_is_not_known_and_one_given_by_itself_is_what_it_was():
    """Another scope's value of the same name may be of another kind: not told apart, so
    not said to be an error. A name given again as itself says nothing more of it."""
    either = f"{{ ?r {iri('copies')} ?v }} UNION {{ ?r {iri('title')} ?v }}"
    assert never_computed(SNAPSHOT, f"SELECT ?r WHERE {{ {either} FILTER(?v = 1) }}") == []
    around = (
        "SELECT ?a WHERE {{ {{ SELECT (?b AS ?a) WHERE {{ {{ SELECT (?a AS ?b) WHERE {{ "
        f"?r {iri('copies')} ?a }}}} }}}} }}}} }}}} FILTER(?a = {{}}) }}}}"
    )
    assert never_computed(SNAPSHOT, around.format("1")) == []
    assert never_computed(SNAPSHOT, around.format("'1'"))
    # Met by a value a row may be without, by none of its own, or by one not known.
    for beside in (
        f"OPTIONAL {{ ?r {iri('title')} ?v }}",
        "VALUES ?v { UNDEF 'a' }",
        f"{{ SELECT ?q WHERE {{ ?q {iri('title')} ?v }} }}",
        f"?r {iri('tags')} ?v",
        f"{{ ?r {iri('title')} ?v }} UNION {{ ?r {iri('copies')} ?v }}",
        "VALUES ?v { 1 2.5 }",
        f"MINUS {{ ?r {iri('title')} ?v }}",
    ):
        assert (
            never_computed(SNAPSHOT, f"SELECT ?r WHERE {{ ?r {iri('copies')} ?v {beside} }}") == []
        )
    undefined = f"SELECT ?r WHERE {{ {BINDS} VALUES ?n {{ UNDEF }} FILTER(?title = ?n) }}"
    assert never_computed(SNAPSHOT, undefined) == []
    assert never_computed(SNAPSHOT, "SELECT WHERE nothing") == []


def test_the_column_s_kind_is_as_the_mapping_reads_it():
    """An identifier read as who each row is (test_ontop_who) is text to Ontop, whatever
    type its table holds it in."""
    from core.knowledge.ontop_rows import read_as

    [held] = [t for t in WHO.tables if any(read_as(t, c.name) != c.name for c in t.columns)]
    number = held.model_copy(
        update={"columns": [c.model_copy(update={"type": "bigint"}) for c in held.columns]}
    )
    who = WHO.model_copy(
        update={"tables": [number if t is held else t for t in WHO.tables]}, deep=False
    )
    [name] = [c.name for c in number.columns if read_as(number, c.name) != c.name]
    other = next(c.name for c in number.columns if c.name != name)
    asked = {n: f"<{column_property(who, held.id, n)}>" for n in (name, other)}
    assert never_computed(who, f"SELECT ?r WHERE {{ ?r {asked[name]} ?v FILTER(?v = 1) }}")
    assert never_computed(who, f"SELECT ?r WHERE {{ ?r {asked[name]} ?v FILTER(?v = 'a') }}") == []
    assert never_computed(who, f"SELECT ?r WHERE {{ ?r {asked[other]} ?v FILTER(?v = 1) }}") == []


@pytest.mark.parametrize(
    ("written", "held"),
    [
        ("?late = 'true'", "?late = true"),
        ('?late != "false"', "?late != false"),
        ('"True" = ?late', "true = ?late"),
        ("?late = 1", "?late = true"),
        ("?late = '0'", "?late = false"),
        ("?late IN ('true', false)", "?late IN (true, false)"),
        ("!(?late = 'true')", "!(?late = true)"),
        ("IF(?late = 'true', 1, 0) = 1", "IF(?late = true, 1, 0) = 1"),
        ("CONTAINS(?title, '1') = 'true'", "CONTAINS(?title, '1') = true"),
        ("?copies = 1 && ?late = 1 && ?title = '1'", "?copies = 1 && ?late = true && ?title = '1'"),
        ("?title = 'A'@en", "?title = 'A'"),
        ("?title IN ('A'@en-GB, 'true')", "?title IN ('A', 'true')"),
        ("STR(?due_on) = '2026-07-01'@ko", "STR(?due_on) = '2026-07-01'"),
        ("CONTAINS(?title, 'a'@en) = 'true'", "CONTAINS(?title, 'a') = true"),
        ("REGEX(LCASE(?title), 'a'@en, 'i')", "REGEX(LCASE(?title), 'a', 'i')"),
    ],
)
def test_a_truth_and_a_tagged_text_are_written_as_the_column_holds_them(written, held):
    assert as_held(SNAPSHOT, kept(written)) == kept(held)
    assert as_held(SNAPSHOT, shown(written)) == shown(held)
    assert never_computed(SNAPSHOT, kept(held)) == []


def test_the_value_a_triple_asks_of_a_column_of_truths_is_written_as_it_holds_it():
    asked = f"SELECT ?r WHERE {{ ?r {iri('late')} '%s' ; {iri('title')} '%s' }} LIMIT 1"
    assert as_held(SNAPSHOT, asked % ("true", "true")) == (
        asked.replace("'%s' ;", "true ;") % "true"
    )
    listed = f"SELECT ?r WHERE {{ VALUES ?v {{ %s true }} ?r {iri('late')} ?v }}"
    assert as_held(SNAPSHOT, listed % "'false'") == listed % "false"
    within = f"SELECT ?r WHERE {{ {BINDS} FILTER NOT EXISTS {{ ?r {iri('late')} %s }} }}"
    assert as_held(SNAPSHOT, within % '"true"') == within % "true"


@pytest.mark.parametrize(
    "filter_",
    [
        # No truth: the word says no one of the two.
        "?late = 'yes'",
        "?late = 'Y'",
        "?late = 2",
        # Text and numbers that are no truth's.
        "?title = 'true'",
        "?copies = 1",
        "?copies = '1'",
        "STR(?late) = 'true'",
        "?tags = 'true'",
        "?tags = 'A'@en",
        "LANGMATCHES(LANG(?title), 'en')",
        "?late = true",
        "?late = 'true'^^xsd:boolean",
    ],
)
def test_what_is_not_a_truth_beside_a_truth_is_left_as_written(filter_):
    for sparql in (kept(filter_), shown(filter_), kept(filter_) + " LIMIT 1 OFFSET 0"):
        assert as_held(SNAPSHOT, sparql) == sparql


def test_a_sparql_that_cannot_be_read_is_left_as_written():
    broken = f"SELECT ?r WHERE {{ {BINDS} FILTER(?late = 'true' }}"
    assert as_held(SNAPSHOT, broken) == broken
    # 'true' where only a text may stand, beside a comparison that would be written again.
    joined = (
        f"SELECT (GROUP_CONCAT(?title; SEPARATOR='1') AS ?t) WHERE {{ {BINDS} "
        "FILTER(?late = 'true') }"
    )
    parse(joined)
    assert as_held(SNAPSHOT, joined) in (joined, joined.replace("'true'", "true"))


def test_a_column_of_truths_is_said_to_be_one_and_never_a_column_of_text():
    """A truth beside it as text, 1 or 0 is written by the code (as_held), with no turn
    spent on it; any other value goes back, said to be what the column is not."""
    for held in ("true", "'true'", "'FALSE'", "1", "'0'"):
        assert literal_mismatches(SNAPSHOT, kept(f"?late = {held}")) == []
    for wrong in ("'yes'", "2", DAY):
        [said] = literal_mismatches(SNAPSHOT, kept(f"?late = {wrong}"))
        assert "true나 false" in said and "문자" not in said


def test_the_words_name_what_was_compared():
    assert never_computed(SNAPSHOT, kept("?late = 'yes'")) == ['?late [boolean] = "yes"']
    assert never_computed(SNAPSHOT, kept(f"?taken_at + {MONTH} > {MOMENT}")) == [
        "Additive(?taken_at [dateTime])",
        f'Additive("P30D"^^<{XSD.duration}>)',
    ]
