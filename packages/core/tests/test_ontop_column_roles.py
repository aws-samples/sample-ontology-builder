"""Output roles come from the same SPARQL/head projection that writes the SQL."""

from dataclasses import replace

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge, ValueLabel
from core.knowledge.rdf import column_property
from core.query.column_schema import ColumnRole, ColumnSchema, unknown_schema
from core.query.ontop_head import projected, projected_with_schema
from core.query.ontop_order import analyze_projection, checked_ordinary_keys, default_order
from core.query.shown_values import shown, shown_with_schema

SNAPSHOT = KnowledgeSnapshot(
    project_id="roles",
    version=1,
    created_at="2026-11-07T00:00:00Z",
    analysis_runs=[],
    tables=[],
    joins=[],
    code_domains=[],
    concepts=[],
    metrics=[],
)
GROUPED = "SELECT ?g (SUM(?v) AS ?total) WHERE { ?r <urn:g> ?g; <urn:v> ?v } GROUP BY ?g"
HEAD = (
    "ans1(g, total)\nCONSTRUCT [g, total] "
    "[g/RDF(k,xsd:integer), total/RDF(s,xsd:decimal)]\nNATIVE [k, s]"
)
NATIVE = "SELECT k, SUM(v) AS s FROM dw.rows GROUP BY k"


def head_for(*names):
    return (
        f"ans1({', '.join(names)})\nCONSTRUCT [{', '.join(names)}] ["
        + ", ".join(f"{name}/RDF(c{i},xsd:decimal)" for i, name in enumerate(names))
        + "]\nNATIVE ["
        + ", ".join(f"c{i}" for i in range(len(names)))
        + "]"
    )


def roles(analysis):
    return [role for _, role in analysis.outputs]


def test_every_measure_is_described_in_projection_order_but_only_the_first_sorts():
    source = (
        "SELECT (COUNT(DISTINCT ?r) AS ?n) ?g (SUM(?v) AS ?s) (AVG(?v) AS ?a) "
        "(MIN(?v) AS ?lo) (MAX(?v) AS ?hi) "
        "WHERE { ?r <urn:g> ?g; <urn:v> ?v } GROUP BY ?g"
    )
    analysis = analyze_projection(source, head_for("n", "g", "s", "a", "lo", "hi"), SNAPSHOT)
    assert analysis.status == "supported"
    assert analysis.outputs == (
        ("n", "measure"),
        ("g", "dimension"),
        ("s", "measure"),
        ("a", "measure"),
        ("lo", "measure"),
        ("hi", "measure"),
    )
    assert analysis.default_order_keys == (("n", True), ("g", False))


@pytest.mark.parametrize("tail", ["", " ORDER BY DESC(?total)", " LIMIT 3 OFFSET 1"])
def test_scalar_measure_roles_do_not_introduce_default_order(tail):
    source = "SELECT (SUM(?v) AS ?total) WHERE { ?r <urn:v> ?v }" + tail
    analysis = analyze_projection(source, head_for("total"), SNAPSHOT)
    assert analysis.status == "supported"
    assert analysis.outputs == (("total", "measure"),)
    assert analysis.default_order_keys == ()


def test_explicit_order_and_native_slice_are_identical_with_metadata():
    analysis = analyze_projection(GROUPED + " ORDER BY ASC(?total)", HEAD, SNAPSHOT)
    native = NATIVE + " ORDER BY s ASC NULLS FIRST LIMIT 3 OFFSET 1"
    before = projected(HEAD, native)
    after = projected_with_schema(HEAD, native, analysis.outputs)
    assert analysis.status == "supported" and analysis.default_order_keys == ()
    assert after.query.sql("trino") == before.sql("trino")
    assert [column.role for column in after.schema.columns] == ["dimension", "measure"]
    assert default_order(after.query, analysis.default_order_keys) is after.query


def test_plain_numeric_output_has_unknown_role_but_keeps_its_old_sort():
    source = "SELECT ?id WHERE { ?r <urn:id> ?id }"
    analysis = analyze_projection(source, head_for("id"), SNAPSHOT)
    assert analysis.status == "supported"
    assert analysis.outputs == (("id", "unknown"),)
    assert analysis.default_order_keys == (("id", False),)


@pytest.mark.parametrize(
    "source,names,tail,keys",
    [
        (
            "SELECT ?id ?amount WHERE { ?r <urn:id> ?id; <urn:amount> ?amount }",
            ("id", "amount"),
            "",
            (("id", False), ("amount", False)),
        ),
        (
            "SELECT DISTINCT ?id ?amount WHERE { ?r <urn:id> ?id; <urn:amount> ?amount }",
            ("id", "amount"),
            "",
            (("id", False), ("amount", False)),
        ),
        (
            "SELECT ?id (?amount AS ?total) WHERE { ?r <urn:id> ?id; <urn:amount> ?amount }",
            ("id", "total"),
            "",
            (("id", False), ("total", False)),
        ),
        (
            "SELECT ?id ?amount WHERE { ?r <urn:id> ?id; <urn:amount> ?amount } "
            "ORDER BY DESC(?amount) LIMIT 4 OFFSET 2",
            ("id", "amount"),
            " ORDER BY c1 DESC NULLS LAST LIMIT 4 OFFSET 2",
            (),
        ),
    ],
)
def test_plain_listing_roles_do_not_change_projection_order_or_sql(source, names, tail, keys):
    head = head_for(*names)
    native = "SELECT id AS c0, amount AS c1 FROM dw.rows" + tail
    analysis = analyze_projection(source, head, SNAPSHOT)
    assert analysis.status == "supported"
    assert not analysis.unsupported_reason and not analysis.invalid_reason
    assert analysis.outputs == tuple((name, "unknown") for name in names)
    assert analysis.default_order_keys == keys
    result = projected_with_schema(head, native, analysis.outputs)
    assert result.columns == names and result.schema == unknown_schema(2)
    assert not result.invalid_reason
    assert default_order(result.query, analysis.default_order_keys).sql("trino") == default_order(
        projected(head, native), keys
    ).sql("trino")


@pytest.mark.parametrize(
    "projection,name",
    [("?id", "id"), ("(?id AS ?group_key)", "group_key")],
)
def test_explicit_group_keys_keep_dimension_roles_without_an_aggregate_measure(projection, name):
    source = f"SELECT {projection} WHERE {{ ?r <urn:id> ?id }} GROUP BY ?id"
    analysis = analyze_projection(source, head_for(name), SNAPSHOT)
    assert analysis.status == "supported"
    assert analysis.outputs == ((name, "dimension"),)
    # This grouping had no default measure ordering before metadata was added.
    assert analysis.default_order_keys == ()


@pytest.mark.parametrize("datatype", ["xsd:date", "unknown:type"])
def test_head_type_restrictions_only_prevent_ordering_not_known_roles(datatype):
    head = HEAD.replace("g/RDF(k,xsd:integer)", f"g/RDF(k,{datatype})")
    analysis = analyze_projection(GROUPED, head, SNAPSHOT)
    assert analysis.status == "supported"
    assert roles(analysis) == ["dimension", "measure"]
    # A head's date assertion alone is not native date lineage.
    assert checked_ordinary_keys(projected(head, "SELECT 1 AS k, 2 AS s"), analysis, SNAPSHOT) == ()


@pytest.mark.parametrize("column_type", ["timestamp", "array(varchar)", "json"])
def test_plain_date_is_a_ranked_category_and_non_scalar_groups_remain_unordered(column_type):
    table = TableKnowledge(
        id="dw.events",
        source_id="source",
        database="dw",
        name="events",
        role="event",
        key_columns=[],
        columns=[ColumnKnowledge(name="group_key", type=column_type, role="attribute")],
    )
    snapshot = SNAPSHOT.model_copy(update={"tables": [table]})
    uri = column_property(snapshot, table.id, "group_key")
    source = GROUPED.replace("urn:g", str(uri))
    analysis = analyze_projection(source, HEAD, snapshot)
    assert analysis.status == "supported"
    assert roles(analysis) == ["dimension", "measure"]
    assert analysis.time_axis is None and analysis.time_order is None
    assert analysis.default_order_keys == (
        (("total", True), ("g", False)) if column_type == "timestamp" else ()
    )


@pytest.mark.parametrize(
    "source,reason",
    [
        (
            "SELECT ?g (SUM(?v) AS ?total) WHERE { ?r <urn:v> ?v . "
            "BIND(FLOOR(?v) AS ?g) } GROUP BY ?g",
            "computed_group",
        ),
        (
            "SELECT ?g (SUM(?v) / COUNT(?v) AS ?total) "
            "WHERE { ?r <urn:g> ?g; <urn:v> ?v } GROUP BY ?g",
            "computed_projection",
        ),
        (GROUPED + " HAVING(SUM(?v) > 1)", "having"),
        (
            "SELECT ?g (SUM(?v) AS ?total) WHERE { "
            "{ SELECT ?g ?v WHERE { ?r <urn:g> ?g; <urn:v> ?v } LIMIT 5 } } GROUP BY ?g",
            "nested_select",
        ),
        (
            "SELECT ?g (SUM(?v) AS ?total) WHERE { "
            "{ ?r <urn:g> ?g; <urn:v> ?v } UNION { ?r <urn:g2> ?g; <urn:v> ?v } } "
            "GROUP BY ?g",
            "union",
        ),
        (
            "SELECT ?g (GROUP_CONCAT(?v) AS ?total) "
            "WHERE { ?r <urn:g> ?g; <urn:v> ?v } GROUP BY ?g",
            "unsupported_aggregate",
        ),
    ],
)
def test_unsupported_syntax_is_distinct_from_contract_failures(source, reason):
    analysis = analyze_projection(source, HEAD, SNAPSHOT)
    assert analysis.status == "unsupported"
    assert analysis.unsupported_reason == reason
    assert not analysis.outputs and not analysis.invalid_reason


@pytest.mark.parametrize(
    "source,head,reason",
    [
        ("this is not SPARQL", HEAD, "parse_failed"),
        ("ASK { ?r <urn:g> ?g }", HEAD, "non_select"),
        (GROUPED, "", "missing_head"),
        (GROUPED, "not a head", "invalid_head"),
        (GROUPED, HEAD.replace("ans1(g, total)", "ans1(total, g)"), "projection_mismatch"),
        (GROUPED, HEAD.replace("ans1(g, total)", "ans1(g, g)"), "projection_mismatch"),
    ],
)
def test_invalid_contracts_cannot_be_counted_as_unsupported(source, head, reason):
    analysis = analyze_projection(source, head, SNAPSHOT)
    assert analysis.status == "invalid"
    assert analysis.invalid_reason == reason
    assert not analysis.outputs and not analysis.unsupported_reason


def test_stricter_metadata_alignment_does_not_change_legacy_valid_default_order():
    head = HEAD.replace("ans1(g, total)", "ans1(total, g)")
    analysis = analyze_projection(GROUPED, head, SNAPSHOT)
    assert analysis.status == "invalid"
    assert analysis.default_order_keys == (("total", True), ("g", False))
    result = projected_with_schema(head, NATIVE, None)
    assert result.schema == unknown_schema(2)
    assert result.query.sql("trino") == projected(head, NATIVE).sql("trino")


def test_projection_checks_source_names_and_never_guesses_roles_from_sql_types():
    result = projected_with_schema(HEAD, NATIVE, (("other", "dimension"), ("total", "measure")))
    assert result.invalid_reason == "projection_roles_mismatch"
    assert result.schema == unknown_schema(2)
    absent = projected_with_schema(HEAD, NATIVE, None)
    assert absent.schema == unknown_schema(2)
    assert (
        absent.query.sql("trino")
        == result.query.sql("trino")
        == projected(HEAD, NATIVE).sql("trino")
    )


def labelled_snapshot():
    return SNAPSHOT.model_copy(
        update={
            "tables": [
                TableKnowledge(
                    id="dw.rows",
                    source_id="source",
                    database="dw",
                    name="rows",
                    role="event",
                    key_columns=[],
                    columns=[
                        ColumnKnowledge(
                            name="state",
                            type="varchar",
                            role="code",
                            value_labels={"A": ValueLabel(meaning="Active")},
                        ),
                        ColumnKnowledge(
                            name="region",
                            type="varchar",
                            role="code",
                            value_labels={"N": ValueLabel(meaning="North")},
                        ),
                    ],
                )
            ]
        }
    )


def test_value_label_insertion_remaps_existing_companions_with_the_rows():
    snapshot = labelled_snapshot()
    sql = "SELECT state, region, kind, SUM(v) AS total FROM dw.rows GROUP BY state, region, kind"
    found = QueryResult(
        columns=["state", "region", "kind", "total"],
        rows=[["A", "N", "value", "4"]],
        scanned_bytes=0,
        types=("varchar", "varchar", "varchar", "bigint"),
    )
    schema = ColumnSchema(
        columns=(
            ColumnRole(role="dimension"),
            ColumnRole(role="dimension"),
            ColumnRole(role="dimension_kind", of=1),
            ColumnRole(role="measure"),
        )
    )
    actual, notes, described = shown_with_schema(snapshot, sql, found, schema)
    legacy, legacy_notes = shown(snapshot, sql, found)
    assert (actual, notes) == (legacy, legacy_notes)
    assert actual.columns == ["state", "state 이름", "region", "region 이름", "kind", "total"]
    assert actual.rows == [["A", "Active", "N", "North", "value", "4"]]
    assert described == ColumnSchema(
        columns=(
            ColumnRole(role="dimension"),
            ColumnRole(role="dimension_label", of=0),
            ColumnRole(role="dimension"),
            ColumnRole(role="dimension_label", of=2),
            ColumnRole(role="dimension_kind", of=2),
            ColumnRole(role="measure"),
        )
    )
    # Cell content and numeric-looking values cannot change the role decision.
    changed = replace(found, rows=[["99", "100", "200", "not a number"]])
    assert shown_with_schema(snapshot, sql, changed, schema)[2] == described


def test_a_column_whose_labels_only_repeat_its_values_gains_no_name_column():
    # Labels equal to their codes would show each value twice under a second header.
    snapshot = labelled_snapshot()
    rows = snapshot.tables[0]
    repeated = rows.model_copy(
        update={
            "columns": [
                rows.columns[0].model_copy(
                    update={"value_labels": {"Full": ValueLabel(display="Full ")}}
                ),
                rows.columns[1],
            ]
        }
    )
    snapshot = snapshot.model_copy(update={"tables": [repeated]})
    sql = "SELECT state, region, SUM(v) AS total FROM dw.rows GROUP BY state, region"
    found = QueryResult(
        columns=["state", "region", "total"], rows=[["Full", "N", "4"]], scanned_bytes=0
    )
    actual, _, _ = shown_with_schema(snapshot, sql, found, None)
    assert actual.columns == ["state", "region", "region 이름", "total"]
    assert actual.rows == [["Full", "N", "North", "4"]]


def test_legacy_or_unknown_parents_do_not_gain_proven_roles_when_a_name_is_added():
    snapshot = labelled_snapshot()
    sql = "SELECT state, SUM(v) AS total FROM dw.rows GROUP BY state"
    found = QueryResult(columns=["state", "total"], rows=[["A", "4"]], scanned_bytes=0)
    assert shown_with_schema(snapshot, sql, found, None)[2] is None
    assert shown_with_schema(snapshot, sql, found, unknown_schema(2))[2] == unknown_schema(3)
