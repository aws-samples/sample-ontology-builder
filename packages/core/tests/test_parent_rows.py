"""A flattened array's `_parent_id` names its parent record, so it refers to the concept
the parent's rows are, whatever concept one analysis read it as; an unchanged array's
identity on a counted set is not taken by a claim of the importer's row number; and a
reference dropped beside a measured one of the same concept does not block. Synthetic
tables only."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table

from core.knowledge.concepts import derive_concepts, parent_row_references
from core.knowledge.merge import replace_source
from core.knowledge.model import Concept
from core.knowledge.stability import blocking_drops, concept_regressions, dropped_bindings

RECORDS, CODES, TAGS = "d.retired", "d.retired_codes", "d.retired_tags"


def records():
    return table(
        RECORDS,
        [column("_record_id", "string", "identifier"), column("id", "string", "identifier")],
        role="dimension",
        key_columns=["id"],
        key_verified=True,
        rows=100,
    )


def element(table_id, rows=300, unique_sets=()):
    return table(
        table_id,
        [
            column("_record_id", "string", "identifier"),
            column("_parent_id", "string", "identifier"),
            column("_index", "string", "other"),
            column("_value_kind", "string", "other"),
            column("value", "string", "identifier"),
        ],
        key_columns=["_record_id"],
        key_verified=True,
        unique_sets=[list(s) for s in unique_sets],
        rows=rows,
    )


def structural(child):
    return join(child, RECORDS, ("_parent_id", "_record_id")).model_copy(
        update={"coverage": 1.0, "parent_unique": True}
    )


def knowledge(concepts, *, codes_unique=(), joins_=None):
    made = snapshot(
        [records(), element(CODES, unique_sets=codes_unique), element(TAGS)],
        joins_ if joins_ is not None else [structural(CODES), structural(TAGS)],
        schema_version=3,
        identifier_format="scoped-v1",
        identifier_manifest="reviewed-manifest",
    )
    return derive_concepts(made.model_copy(update={"concepts": concepts, "analysis_runs": ["r"]}))


def referring(snap, table_id, column_name="_parent_id"):
    return sorted(
        c.name
        for c in snap.concepts
        for b in c.bindings
        if b.table == table_id and b.columns == [column_name] and not b.identity
    )


RETIRED = Concept(name="retired_unit", label="퇴역 장비", identifiers=[f"{RECORDS}.id"])


def test_an_arrays_parent_key_refers_to_the_concept_its_parent_rows_are():
    read = [
        RETIRED,
        # One analysis reads one array's parent as another concept, the other array's not
        # at all.
        Concept(name="unit", label="장비", identifiers=[f"{CODES}._parent_id"]),
    ]
    known = derive_concepts(parent_row_references(knowledge(read)))
    assert referring(known, CODES) == ["retired_unit"]
    assert referring(known, TAGS) == ["retired_unit"]
    [unit] = [c for c in known.concepts if c.name == "unit"]
    assert unit.identifiers == []


def test_a_parent_no_concept_is_the_identity_of_leaves_the_claims_as_read():
    read = [Concept(name="unit", label="장비", identifiers=[f"{CODES}._parent_id"])]
    known = parent_row_references(knowledge(read))
    assert [c.identifiers for c in known.concepts] == [[f"{CODES}._parent_id"]]
    # Nor is a key joined other than the parent's row number read so.
    by_value = join(CODES, RECORDS, ("_parent_id", "id")).model_copy(
        update={"coverage": 1.0, "parent_unique": True}
    )
    read = [RETIRED, Concept(name="unit", label="장비", identifiers=[f"{CODES}._parent_id"])]
    known = parent_row_references(knowledge(read, joins_=[by_value]))
    assert {c.name: c.identifiers for c in known.concepts}["unit"] == [f"{CODES}._parent_id"]


def test_a_reanalysis_reading_an_arrays_parent_otherwise_keeps_the_parents_concept():
    active = derive_concepts(replace_source(None, knowledge([RETIRED]), "s"))
    fresh = knowledge(
        [RETIRED, Concept(name="unit", label="장비", identifiers=[f"{CODES}._parent_id"])]
    )
    merged = derive_concepts(replace_source(active, fresh, "s"))
    assert referring(merged, CODES) == ["retired_unit"]
    assert dropped_bindings(active, merged) == []


def test_an_unchanged_arrays_identity_on_its_value_is_not_taken_by_its_row_number():
    code = Concept(name="code", label="코드", identifiers=[f"{CODES}.value"])
    # Another array's elements are the identity of a concept named by their row number.
    entry = Concept(name="code_entry", label="코드 항목", identifiers=[f"{TAGS}._record_id"])
    active = knowledge([RETIRED, code, entry], codes_unique=[["value"]])
    assert identities(active)[("code", CODES)] == ["value"]
    # The next analysis names this array's elements by their row number too; the table,
    # keyed by that number, is not counted on its value again.
    entry = entry.model_copy(update={"identifiers": [f"{CODES}._record_id", f"{TAGS}._record_id"]})
    fresh = knowledge([RETIRED, code, entry])
    assert identities(fresh)[("code_entry", CODES)] == ["_record_id"]
    merged = derive_concepts(replace_source(active, fresh, "s"))
    assert identities(merged)[("code", CODES)] == ["value"]
    assert ("code_entry", CODES) not in identities(merged)
    assert concept_regressions(active, merged) == []


def identities(snap):
    return {(c.name, b.table): b.columns for c in snap.concepts for b in c.bindings if b.identity}


def test_a_reference_dropped_beside_a_measured_one_of_its_concept_does_not_block():
    owners = table(
        "d.owners",
        [column("id", "string", "identifier"), column("name", "string", "attribute")],
        role="dimension",
        key_columns=["id"],
        key_verified=True,
        rows=10,
    )
    units = table(
        "d.units",
        [
            column("id", "string", "identifier"),
            column("owner_id", "string", "identifier"),
            column("owner_name", "string", "attribute"),
        ],
        role="dimension",
        key_columns=["id"],
        key_verified=True,
        rows=100,
    )
    by_id = join("d.units", "d.owners", ("owner_id", "id")).model_copy(
        update={"coverage": 1.0, "parent_unique": True}
    )

    def known(claims):
        made = snapshot(
            [owners, units],
            [by_id],
            schema_version=3,
            identifier_format="scoped-v1",
            identifier_manifest="reviewed-manifest",
        )
        concepts = [
            Concept(name="owner", label="소유자", identifiers=["d.owners.id", *claims]),
            Concept(name="unit", label="장비", identifiers=["d.units.id"]),
        ]
        return derive_concepts(
            made.model_copy(update={"concepts": concepts, "analysis_runs": ["r"]})
        )

    active = known(["d.units.owner_name"])
    candidate = known([])
    assert dropped_bindings(active, candidate) == ["dropped owner d.units(owner_name)"]
    assert blocking_drops(active, candidate) == []
    # Without the measured reference beside it, the drop blocks as before.
    alone = candidate.model_copy(update={"joins": []})
    alone = derive_concepts(alone)
    active_alone = derive_concepts(active.model_copy(update={"joins": []}))
    assert blocking_drops(active_alone, alone) == ["dropped owner d.units(owner_name)"]


def test_an_arrays_value_counted_repeating_now_is_not_held_unique():
    """Review f8e882776 No 1: the hash list's value, unique in the active version, counted
    again with a hash twice: the count is the evidence, not the unchanged columns."""
    code = Concept(name="code", label="코드", identifiers=[f"{CODES}.value"])
    active = knowledge([RETIRED, code], codes_unique=[["value"]])
    assert identities(active)[("code", CODES)] == ["value"]
    fresh = knowledge([RETIRED, code])
    fresh = fresh.model_copy(
        update={
            "tables": [
                t.model_copy(update={"counted_not_unique": [["value"]]}) if t.id == CODES else t
                for t in fresh.tables
            ]
        }
    )
    merged = derive_concepts(replace_source(active, fresh, "s"))
    assert merged.table(CODES).unique_sets == []
    assert ("code", CODES) not in identities(merged)
    # Not counted at all (the table keyed by a claimed row number), it is held as before.
    held = derive_concepts(replace_source(active, knowledge([RETIRED, code]), "s"))
    assert held.table(CODES).unique_sets == [["value"]]
