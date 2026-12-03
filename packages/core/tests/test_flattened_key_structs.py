"""A record keyed by a struct the importer flattened (`_id: {model, build, region, patch}`
written id_model, id_build, ...): its leaves are counted as the table's composite key, a
table holding the same attributes as columns of its own joins it on all of them as
measured, the attribute concept they share is one scope, and a compact catalog keeps
them. Synthetic tables only."""

import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import linkbench
from test_query_semantics import column, join, snapshot, table

from core.analysis import link
from core.analysis.athena import QueryResult
from core.analysis.link_dictionaries import DICTIONARY_MAX_ROWS
from core.analysis.link_struct_keys import struct_candidates, struct_keys
from core.knowledge.concepts import derive_concepts
from core.knowledge.model import Concept, UnconfirmedPair
from core.knowledge.verify import verify_identities, verify_keys
from core.query.prompt_knowledge import detail

# More rows than a reference table holds: a composite toward it is never formed from
# values alone (link_relationships.composites).
RECORDS = DICTIONARY_MAX_ROWS + 5_000
UNITS = 3_000
# Pairwise coprime: the four leaves together are unique over every record, each alone
# repeats.
MODELS, BUILDS, REGIONS, PATCHES = 50, 397, 7, 13
STRUCT = ("id_model", "id_build", "id_region", "id_patch")


def _leaves(i: str) -> list[str]:
    """The four leaves of record `i`: a model, a build, a region and a patch month."""
    return [
        f"'m' || CAST({i} % {MODELS} AS VARCHAR)",
        f"'b' || CAST({i} % {BUILDS} AS VARCHAR)",
        f"'r' || CAST({i} % {REGIONS} AS VARCHAR)",
        f"DATE '2025-01-01' + CAST({i} % {PATCHES} AS INTEGER) * INTERVAL 1 MONTH",
    ]


def warehouse(*, row_key: str = "_record_id", repeated: bool = False):
    """Advisories keyed by a flattened struct beside the importer's row key; units naming
    an advisory (three units each) by the same four attributes (a fifth of them a build none has);
    shipments holding the four attributes independently (no advisory's tuple, mostly);
    a catalog whose columns are named alike but hold none of their values. `repeated`:
    every struct held by two advisories."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    record = f"(i % {RECORDS // 2})" if repeated else "i"
    struct = ", ".join(f"{e} AS {n}" for e, n in zip(_leaves(record), STRUCT, strict=True))
    db.execute(
        f"CREATE TABLE tpch.advisory AS SELECT 'j' || CAST(i AS VARCHAR) AS {row_key}, "
        f"{struct}, CAST(i % 4 AS VARCHAR) AS severity FROM range({RECORDS}) t(i)"
    )
    model, build, region, patch = _leaves("((j * 7919) % 1000)")
    db.execute(
        "CREATE TABLE tpch.unit AS SELECT 'u' || CAST(j AS VARCHAR) AS unit_id, "
        f"{model} AS model, CASE WHEN j % 5 = 0 THEN 'x' || CAST(j AS VARCHAR) ELSE {build} "
        f"END AS build, {region} AS sales_region, {patch} AS patch FROM range({UNITS}) t(j)"
    )
    model, _, region, patch = _leaves("j")
    db.execute(
        "CREATE TABLE tpch.shipment AS SELECT 's' || CAST(j AS VARCHAR) AS shipment_id, "
        f"{model} AS model, 'b' || CAST((j * 31 + 5) % {BUILDS} AS VARCHAR) AS build, "
        f"{region} AS region, {patch} AS patch FROM range({UNITS}) t(j)"
    )
    db.execute(
        "CREATE TABLE tpch.catalog_entry AS SELECT 'e' || CAST(j AS VARCHAR) AS entry_id, "
        "'zz' || CAST(j AS VARCHAR) AS model, 'yy' || CAST(j AS VARCHAR) AS build, "
        "'ww' || CAST(j AS VARCHAR) AS region, DATE '1990-01-01' + CAST(j AS INTEGER) AS patch "
        f"FROM range({UNITS}) t(j)"
    )
    return db


def joins(result):
    return {
        (r.child_table, tuple((p.child, p.parent) for p in r.pairs), r.parent_table): r
        for r in result.relationships
        if r.status == "join"
    }


UNIT_KEY = (
    "tpch.unit",
    (
        ("build", "id_build"),
        ("model", "id_model"),
        ("patch", "id_patch"),
        ("sales_region", "id_region"),
    ),
    "tpch.advisory",
)


def test_a_flattened_key_struct_joins_a_table_holding_its_leaves_as_measured():
    db = warehouse()
    profiles = linkbench.profiles(db)
    found = link.discover(profiles, {}, linkbench.querier(db))
    joined = joins(found)
    assert UNIT_KEY in joined
    rel = joined[UNIT_KEY]
    assert rel.cardinality == "N:1"
    # Four of five units find their advisory: counted over the tuple, not sampled.
    assert rel.measurement.child_matched_rows == UNITS * 4 // 5
    assert rel.measurement.parent_duplicate_keys == 0
    # The shipments hold every leaf's values, but not the advisories' tuples; the
    # catalog's columns are named alike and hold none: no join, nor any to the parts.
    assert not {j for j in joined if j[2] == "tpch.advisory" and j[0] != "tpch.unit"}
    assert not {j for j in joined if j[0] == "tpch.unit" and j[2] == "tpch.advisory"} - {UNIT_KEY}


def test_no_struct_is_proposed_without_the_importers_row_key_or_values_in_common():
    db = warehouse(row_key="advisory_no")
    profiles = linkbench.profiles(db)
    # Without the importer's row key the id_ columns are no flattened struct.
    assert struct_candidates(profiles) == []
    assert UNIT_KEY not in joins(link.discover(profiles, {}, linkbench.querier(db)))
    db = warehouse()
    proposed = {
        (r.child_table, r.parent_table): [(p.child, p.parent) for p in r.pairs]
        for r in struct_candidates(linkbench.profiles(db))
    }
    # The catalog's columns are named as the leaves but share no value with them.
    assert ("tpch.catalog_entry", "tpch.advisory") not in proposed
    # The unit's sales_region ends in the leaf's name: found by it.
    assert proposed[("tpch.unit", "tpch.advisory")] == list(UNIT_KEY[1])


def test_a_struct_that_repeats_is_no_key_and_joins_nothing():
    db = warehouse(repeated=True)
    found = link.discover(linkbench.profiles(db), {}, linkbench.querier(db))
    assert not {j for j in joins(found) if j[2] == "tpch.advisory"}


def test_struct_keys_read_only_key_fields_of_plain_values():
    named = [
        ("_record_id", "string"),
        ("id_model", "string"),
        ("id_spl", "timestamp"),
        ("key_a", "string"),
        ("valid_from", "date"),
        ("valid_to", "date"),
        ("id_tags", "array<string>"),
    ]
    assert struct_keys(named) == [["id_model", "id_spl"]]
    assert struct_keys([c for c in named if c[0] != "_record_id"]) == []


def _counting(db):
    asked: list[str] = []

    def query(sql: str) -> QueryResult:
        asked.append(sql)
        return linkbench.querier(db)(sql)

    return query, asked


def advisory_knowledge(**extra):
    return table(
        "tpch.advisory",
        [
            column("_record_id", "string", "identifier"),
            *(column(name, "string", "attribute") for name in STRUCT[:3]),
            column("id_patch", "date", "time"),
            column("severity", "string", "code"),
        ],
        role="dimension",
        grain_columns=["_record_id"],
        **extra,
    )


@pytest.mark.parametrize("repeated", [False, True], ids=["unique", "repeated"])
def test_the_key_step_counts_a_flattened_struct_over_every_row(repeated):
    db = warehouse(repeated=repeated)
    query, asked = _counting(db)
    [counted] = verify_keys(snapshot([advisory_knowledge()]), query).tables
    # The struct counted unique is the record's business key, the importer's row key
    # beside it; repeating, the row key stays the key.
    assert counted.key_verified
    assert counted.key_columns == (["_record_id"] if repeated else list(STRUCT))
    # Counted in a read of its own, over the whole table (no sample, no LIMIT).
    struct_reads = [sql for sql in asked if '"id_build"' in sql]
    assert len(struct_reads) == 1 and "LIMIT" not in struct_reads[0]
    assert counted.unique_sets == ([] if repeated else [["_record_id"]])


def scoped(tables, joins_, concepts):
    known = snapshot(
        tables,
        joins_,
        schema_version=3,
        identifier_format="scoped-v1",
        identifier_manifest="reviewed-manifest",
    )
    return known.model_copy(update={"concepts": concepts})


def _composite(coverage=0.8, parent_unique=True):
    found = join(
        "tpch.unit",
        "tpch.advisory",
        *((child, parent) for child, parent in UNIT_KEY[1]),
    )
    return found.model_copy(update={"coverage": coverage, "parent_unique": parent_unique})


def _model_scopes(derived):
    [model] = [c for c in derived.concepts if c.name == "model"]
    return {b.table: b.identity_scope for b in model.bindings}, {
        r.subject: r.object_scope for r in derived.concept_relations if r.object == "model"
    }


def concept_snapshot(joins_, *, identity=False):
    unit = table(
        "tpch.unit",
        [column("unit_id", "string", "identifier"), column("model", "string", "dimension")],
        key_columns=["unit_id"],
        key_verified=True,
    )
    lookup = table(
        "tpch.model_list",
        [column("_record_id", "string", "identifier"), column("value", "string", "dimension")],
        key_columns=["_record_id"],
        key_verified=True,
    )
    advisory = advisory_knowledge(key_columns=["_record_id"], key_verified=True)
    models = [f"{unit.id}.model", f"{advisory.id}.id_model", f"{lookup.id}.value"]
    if identity:
        models.append(f"{lookup.id}._record_id")
    return scoped(
        [unit, advisory, lookup],
        joins_,
        [
            Concept(name="unit", label="Unit", identifiers=[f"{unit.id}.unit_id"]),
            Concept(name="advisory", label="Advisory", identifiers=[f"{advisory.id}._record_id"]),
            Concept(name="model", label="Model", identifiers=models),
        ],
    )


def test_an_attribute_joined_column_to_column_is_one_scope_where_its_relations_meet():
    scopes, relations = _model_scopes(derive_concepts(concept_snapshot([_composite()])))
    # The unit's model and the advisory's id_model are parts of one measured join: one
    # value domain, one scope, so both relations meet at one model node.
    assert scopes["tpch.unit"] == scopes["tpch.advisory"]
    assert relations["unit"] == relations["advisory"]
    # A list of models no join pairs keeps its own.
    assert scopes["tpch.model_list"] != scopes["tpch.unit"]


@pytest.mark.parametrize(
    "joins_",
    [[], [_composite(coverage=None)], [_composite(parent_unique=None)]],
    ids=["no join", "coverage unmeasured", "parent not counted unique"],
)
def test_attribute_scopes_stay_apart_without_a_measured_join(joins_):
    scopes, _ = _model_scopes(derive_concepts(concept_snapshot(joins_)))
    assert scopes["tpch.unit"] != scopes["tpch.advisory"]


def test_a_concept_with_an_identity_table_merges_no_scopes_by_a_join():
    # An issued instance list's scope is its issuer's: a join pairing two columns that
    # name it is no grant to merge (the reference-scope rule).
    scopes, _ = _model_scopes(derive_concepts(concept_snapshot([_composite()], identity=True)))
    assert scopes["tpch.unit"] != scopes["tpch.advisory"]


def test_a_compact_catalog_keeps_key_join_and_candidate_columns():
    unit = table(
        "d.unit",
        [
            column("unit_id", "string", "identifier"),
            column("owner", "string", "identifier"),
            *(column(f"note_{i}", "string", "attribute") for i in range(30)),
            column("model", "string", "dimension"),
            column("build", "string", "attribute"),
            column("lot", "string", "attribute"),
        ],
        key_columns=["unit_id"],
    )
    advisory = table(
        "d.advisory",
        [
            column("_record_id", "string", "identifier"),
            column("id_model", "string", "attribute"),
            column("id_build", "string", "attribute"),
            column("summary", "string", "attribute"),
        ],
        key_columns=["_record_id"],
        unique_sets=[["id_model", "id_build"]],
    )
    other = table("d.other", [column("lot", "string", "attribute")])
    known = snapshot(
        [unit, advisory, other],
        [join("d.unit", "d.advisory", ("model", "id_model"), ("build", "id_build"))],
        unconfirmed_pairs=[
            UnconfirmedPair(
                id="d.unit.lot~d.other.lot",
                table="d.unit",
                column="lot",
                other_table="d.other",
                other_column="lot",
                shared=4,
                overlap=1.0,
                reason="link.low_cardinality_parent",
            )
        ],
    )
    # Only the unit is shown: its join's parts, and its candidate's, stay with it.
    shown = detail(known, ["d.unit"], "how many units", compact=True)
    [kept] = [t for t in shown.tables if t.id == "d.unit"]
    assert {"model", "build", "lot"} <= {c.name for c in kept.columns}
    assert not {f"note_{i}" for i in range(30)} & {c.name for c in kept.columns}
    shown = detail(known, ["d.advisory"], "advisories", compact=True)
    [kept] = [t for t in shown.tables if t.id == "d.advisory"]
    assert {"id_model", "id_build"} <= {c.name for c in kept.columns}
    assert "summary" not in {c.name for c in kept.columns}


def _codes():
    """Records keyed by (code, subcode), each part repeating; units naming one by
    other_code and subcode, both of which end in the leaf `code`."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.mapping AS SELECT 'r' || CAST(i AS VARCHAR) AS _record_id, "
        "'A' || CAST(i // 300 AS VARCHAR) AS id_code, "
        "'A' || CAST(i % 300 AS VARCHAR) AS id_subcode FROM range(30000) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.unit AS SELECT 'u' || CAST(i AS VARCHAR) AS unit_id, "
        "'A' || CAST(i % 2 AS VARCHAR) AS other_code, "
        "'A' || CAST(i % 100 AS VARCHAR) AS subcode FROM range(300) t(i)"
    )
    return db


CODES = ("tpch.unit", (("other_code", "id_code"), ("subcode", "id_subcode")), "tpch.mapping")


@pytest.mark.parametrize("parent_order", [(0, 1, 2), (0, 2, 1), (2, 1, 0)])
@pytest.mark.parametrize("child_order", [(0, 1, 2), (0, 2, 1), (1, 0, 2)])
def test_leaves_are_matched_as_a_set_whatever_the_columns_order(parent_order, child_order):
    # `code` alone would take subcode (more values shared); the subcode leaf has only
    # that column, so as a set code takes other_code, in every order of the columns.
    db = _codes()
    orders = {"mapping": parent_order, "unit": child_order}
    profiles = [
        p.model_copy(update={"columns": [p.columns[i] for i in orders[p.table]]})
        for p in linkbench.profiles(db)
    ]
    proposed = [
        (r.child_table, tuple((x.child, x.parent) for x in r.pairs), r.parent_table)
        for r in struct_candidates(profiles)
    ]
    assert proposed == [CODES]
    rel = joins(link.discover(profiles, {}, linkbench.querier(db)))[CODES]
    assert rel.cardinality == "N:1" and rel.measurement.child_matched_rows == 300


def records(*, stated: list[str], koid_unique: bool = True):
    """An importer's record table whose grain the analysis stated as `stated`: `id` and
    `koid` each one a row (koid repeating when not `koid_unique`)."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    koid = "i" if koid_unique else "i % 50"
    db.execute(
        "CREATE TABLE tpch.unit AS SELECT 'j' || CAST(i AS VARCHAR) AS _record_id, "
        f"'d' || CAST(i AS VARCHAR) AS id, 'k' || CAST({koid} AS VARCHAR) AS koid, "
        "CAST(i % 3 AS VARCHAR) AS state FROM range(500) t(i)"
    )
    known = table(
        "tpch.unit",
        [
            column("_record_id", "string", "identifier"),
            column("id", "string", "identifier"),
            column("koid", "string", "identifier"),
            column("state", "string", "code"),
        ],
        role="dimension",
        grain_columns=stated,
    )
    return db, known


@pytest.mark.parametrize("stated", [["_record_id"], ["id"], ["koid"]])
def test_a_record_table_is_keyed_by_its_business_key_whatever_grain_was_stated(stated):
    db, known = records(stated=stated)
    query, _ = _counting(db)
    [counted] = verify_keys(snapshot([known]), query).tables
    # The same key from every reading of the grain: `id`, counted one a row; the others
    # counted unique stay beside it.
    assert counted.key_verified and counted.key_columns == ["id"]
    assert counted.grain_columns == ["id"]
    held = {tuple(u) for u in counted.unique_sets}
    assert ("koid",) in held and ("id",) not in held
    assert ("_record_id",) in held or stated != ["_record_id"]


def test_the_importers_row_key_stays_the_key_where_no_business_key_is_unique():
    db, known = records(stated=["_record_id"])
    known = known.model_copy(
        update={"columns": [c for c in known.columns if c.name not in ("id", "koid")]}
    )
    query, _ = _counting(db)
    [counted] = verify_keys(snapshot([known]), query).tables
    assert counted.key_columns == ["_record_id"] and counted.key_verified
    db, known = records(stated=["_record_id"], koid_unique=False)
    known = known.model_copy(update={"columns": [c for c in known.columns if c.name != "id"]})
    query, _ = _counting(db)
    [counted] = verify_keys(snapshot([known]), query).tables
    assert counted.key_columns == ["_record_id"]


def test_a_concept_claiming_the_importers_row_key_is_the_identity_by_the_business_key():
    from core.query.service_choice import _identity

    keyed = records(stated=["id"])[1].model_copy(
        update={"key_columns": ["id"], "key_verified": True, "unique_sets": [["_record_id"]]}
    )
    known = scoped(
        [keyed],
        [],
        [Concept(name="unit", label="Unit", identifiers=["tpch.unit._record_id"])],
    )
    [unit] = derive_concepts(known).concepts
    [binding] = [b for b in unit.bindings if b.identity]
    assert binding.columns == ["id"]
    # Seen as the table's own concept, not a structural column (service twins).
    assert _identity(derive_concepts(known)) == {"tpch.unit": {"unit"}}


@pytest.mark.parametrize("role", ["identifier", "attribute"])
def test_the_business_key_is_found_by_counting_whatever_role_or_how_many_ids(role):
    # Eight ids named before `id` repeat; `id` is one a row. Neither its role nor the
    # columns around it decide whether it is looked at.
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    others = ", ".join(f"'x' || CAST(i % 7 AS VARCHAR) AS a{n}_id" for n in range(8))
    db.execute(
        "CREATE TABLE tpch.unit AS SELECT 'j' || CAST(i AS VARCHAR) AS _record_id, "
        f"{others}, 'd' || CAST(i AS VARCHAR) AS id FROM range(300) t(i)"
    )
    known = table(
        "tpch.unit",
        [
            column("_record_id", "string", "identifier"),
            *(column(f"a{n}_id", "string", "identifier") for n in range(8)),
            column("id", "string", role),
        ],
        role="dimension",
        grain_columns=["a0_id", "_record_id"],
    )
    query, _ = _counting(db)
    [counted] = verify_keys(snapshot([known]), query).tables
    assert counted.key_columns == ["id"] and counted.key_verified


def test_the_business_key_is_counted_whatever_it_is_named():
    # A key named for no key (`serial`) is counted as any; a unique time or a fraction,
    # written before it, is no key (audit row B5: candidates by measurement, not name).
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.unit AS SELECT 'j' || CAST(i AS VARCHAR) AS _record_id, "
        "TIMESTAMP '2020-01-01' + INTERVAL (i) MINUTE AS seen_at, i / 7.0 AS ratio, "
        "'s' || CAST(i AS VARCHAR) AS serial, CAST(i % 3 AS VARCHAR) AS state "
        "FROM range(300) t(i)"
    )
    known = table(
        "tpch.unit",
        [
            column("_record_id", "string", "identifier"),
            column("seen_at", "timestamp", "time"),
            column("ratio", "double", "measure"),
            column("serial", "string", "attribute"),
            column("state", "string", "code").model_copy(update={"values": ["0", "1", "2"]}),
        ],
        role="dimension",
        grain_columns=["_record_id"],
        rows=300,
    )
    query, asked = _counting(db)
    [counted] = verify_keys(snapshot([known]), query).tables
    assert counted.key_columns == ["serial"] and counted.key_verified
    # Neither the time, the fraction nor the code of three values is counted for it.
    assert not any('"seen_at"' in sql or '"ratio"' in sql or '"state"' in sql for sql in asked)


@pytest.mark.parametrize(
    "stated", [["_parent_id", "_index"], ["_record_id", "_index"], ["_record_id"]]
)
def test_an_arrays_elements_are_keyed_by_the_row_key_whatever_was_stated(stated):
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.unit_tags AS SELECT 'j' || CAST(i AS VARCHAR) AS _record_id, "
        "'p' || CAST(i // 3 AS VARCHAR) AS _parent_id, i % 3 AS _index, "
        "'t' || CAST(i % 5 AS VARCHAR) AS value FROM range(300) t(i)"
    )
    known = table(
        "tpch.unit_tags",
        [
            column("_record_id", "string", "identifier"),
            column("_parent_id", "string", "identifier"),
            column("_index", "bigint", "attribute"),
            column("value", "string", "code"),
        ],
        role="dimension",
        grain_columns=stated,
    )
    query, _ = _counting(db)
    [counted] = verify_keys(snapshot([known]), query).tables
    assert counted.key_columns == ["_record_id"] and counted.key_verified
    # A stated key holding the row key says no more than it: not kept beside it.
    assert all(len(u) == 1 for u in counted.unique_sets)


@pytest.mark.parametrize("stated", [["_record_id", "_index"], ["_record_id", "_parent_id"]])
def test_an_empty_imported_table_says_its_row_key_whatever_was_stated(stated):
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.unit_tags (_record_id VARCHAR, _parent_id VARCHAR, _index BIGINT)"
    )
    known = table(
        "tpch.unit_tags",
        [
            column("_record_id", "string", "identifier"),
            column("_parent_id", "string", "identifier"),
            column("_index", "bigint", "attribute"),
        ],
        grain_columns=stated,
    )
    query, _ = _counting(db)
    [counted] = verify_keys(snapshot([known]), query).tables
    assert counted.key_columns == ["_record_id"] and not counted.key_verified


def test_an_arrays_elements_are_never_their_parents_rows_however_unique_today():
    # One tag a unit today: _parent_id is counted unique, by a metric's count or a claim.
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.unit_tags AS SELECT 'j' || CAST(i AS VARCHAR) AS _record_id, "
        "'p' || CAST(i AS VARCHAR) AS _parent_id, 0 AS _index, "
        "'t' || CAST(i % 5 AS VARCHAR) AS value FROM range(300) t(i)"
    )
    known = table(
        "tpch.unit_tags",
        [
            column("_record_id", "string", "identifier"),
            column("_parent_id", "string", "identifier"),
            column("_index", "bigint", "attribute"),
            column("value", "string", "code"),
        ],
        grain_columns=["_parent_id"],
        unique_sets=[["_parent_id"], ["_parent_id", "_index"]],
    )
    query, _ = _counting(db)
    fresh = verify_keys(snapshot([known]), query)
    [counted] = verify_identities(fresh, query).tables
    assert counted.key_columns == ["_record_id"]
    assert not [u for u in counted.unique_sets if {"_parent_id", "_index"} & set(u)]
