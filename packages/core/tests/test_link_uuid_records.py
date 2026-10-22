"""A health record's tables keyed by UUIDs and naming what they are of by the bare
singular (patient, payer, provider), with no comments to say so.

2026-10-22 (a synthetic health-record test project, v1): no `*.patient -> patients.id`
nor `encounters.payer -> payers.id` was found. A patient's id is held by every table's
patient column, more than SPREAD_MIN of them, and was dropped from comparison as a
value that says nothing ("0", "Y"). And a provider's gender joined patients within
the group of providers of 125 encounters: the small providers table was read as a
dictionary of codes, a count its scope. Synthetic tables of that shape, run offline in
DuckDB (linkbench's emulation of the link stage's reads).
"""

import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parent))
import linkbench

from core.analysis import link
from core.analysis.link_dictionaries import is_dictionary, keyed_by_identifiers, whole_scopes
from core.analysis.link_sketches import identifier_like
from core.analysis.profile import ColumnProfile, TableProfile, ValueCount
from core.sources.json_files import ROW_ID, _record_key

PATIENTS, PAYERS, PROVIDERS = 111, 10, 267
RECORDS = ("conditions", "observations", "medications", "procedures", "immunizations")


def uuid(expression: str) -> str:
    """A UUID drawn from `expression`, as the source writes its keys."""
    h = f"md5(CAST({expression} AS VARCHAR))"
    return (
        f"substr({h}, 1, 8) || '-' || substr({h}, 9, 4) || '-' || substr({h}, 13, 4) || '-' "
        f"|| substr({h}, 17, 4) || '-' || substr({h}, 21, 12)"
    )


def pick(prefix: str, n: int, salt: str, row: str) -> str:
    """One of `prefix`'s n UUIDs, drawn from the row."""
    return uuid(f"'{prefix}' || (1 + hash({row}, '{salt}') % {n})")


def records():
    own_p, own_y, own_v, own_e = (
        uuid(f"'{p}' || {r}") for p, r in zip("pyve", "iiie", strict=True)
    )
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        f"CREATE TABLE tpch.patients AS SELECT {own_p} AS id, "
        "CASE WHEN i % 2 = 0 THEN 'M' ELSE 'F' END AS gender, 'patient ' || i AS name, "
        f"CAST(1 + i % 99 AS INTEGER) AS zip FROM range(1, {PATIENTS + 1}) t(i)"
    )
    db.execute(
        f"CREATE TABLE tpch.payers AS SELECT {own_y} AS id, "
        f"'payer ' || i AS name FROM range(1, {PAYERS + 1}) t(i)"
    )
    db.execute(
        f"CREATE TABLE tpch.providers AS SELECT {own_v} AS id, "
        "CASE WHEN i % 3 = 0 THEN 'M' ELSE 'F' END AS gender, 'provider ' || i AS name, "
        f"CAST(10 + (i * 37) % 200 AS INTEGER) AS encounters "
        f"FROM range(1, {PROVIDERS + 1}) t(i)"
    )
    db.execute(
        f"CREATE TABLE tpch.encounters AS SELECT {own_e} AS id, "
        f"{pick('p', PATIENTS, 'p', 'e')} AS patient, {pick('y', PAYERS, 'y', 'e')} AS payer, "
        f"{pick('v', PROVIDERS, 'v', 'e')} AS provider FROM range(1, 5001) t(e)"
    )
    for name in RECORDS:
        db.execute(
            f"CREATE TABLE tpch.{name} AS SELECT {pick('p', PATIENTS, name, 'r')} AS patient, "
            f"{pick('e', 5000, name + 'e', 'r')} AS encounter, 'code ' || (r % 40) AS code "
            "FROM range(1, 3001) t(r)"
        )
    return db


def test_record_tables_join_the_patient_payer_and_provider_their_uuids_name():
    db = records()
    profiles = linkbench.profiles(db)
    result = link.discover(profiles, {}, linkbench.querier(db))
    joins = {
        (r.child_table.split(".")[1], r.pairs[0].child, r.parent_table.split(".")[1])
        for r in result.relationships
        if r.status == "join" and len(r.pairs) == 1 and not r.parent_conditions
    }
    for table in ("encounters", *RECORDS):
        assert (table, "patient", "patients") in joins, table
    assert ("encounters", "payer", "payers") in joins
    assert ("encounters", "provider", "providers") in joins
    # A provider's gender is no code of a group of providers, nor a patient's.
    assert not any(r.parent_conditions for r in result.relationships)
    assert not any(
        r.status == "join"
        and {r.child_table, r.parent_table} == {"tpch.patients", "tpch.providers"}
        for r in result.relationships
    )
    by_name = {p.table: p for p in profiles}
    # Read as tables of entities: a group of them is a list only where it splits them all.
    assert keyed_by_identifiers(by_name["providers"]) and whole_scopes(by_name["providers"])
    assert keyed_by_identifiers(by_name["payers"]) and whole_scopes(by_name["payers"])


def test_identifiers_are_never_values_that_say_nothing():
    assert identifier_like("007a32fb-33a3-6f75-2161-15a2ea6ed2bf")
    assert identifier_like("a1B2c3D4e5F6g7H8")
    for value in ("0", "Y", "KR", "unknown", "2026-10-22", "abcdefghijklmnopq", "1234567890123456"):
        assert not identifier_like(value), value


def test_a_json_code_list_stays_a_dictionary_beside_the_importers_row_key():
    """c550633f2 review: the JSON importer writes its own `_record_id` (j + hex, unique)
    into every row. A 4-row code list read from JSON is still a code list: that key
    is the importer's, no identifier of the source's entities."""

    def profiled(name: str, values: list[str]) -> ColumnProfile:
        return ColumnProfile(
            name=name,
            type="string",
            distinct=len(set(values)),
            non_null=len(values),
            values_complete=True,
            values=[ValueCount(value=v, count=values.count(v)) for v in dict.fromkeys(values)],
        )

    codes = TableProfile(
        database="d",
        table="code_list",
        status="profiled",
        sample_rows=4,
        partition_rows=4,
        columns=[
            profiled("family", ["gender", "gender", "status", "status"]),
            profiled("code", ["A", "B", "A", "B"]),
            profiled("label", ["Female", "Male", "Active", "Blocked"]),
        ],
    )
    keys = [_record_key(str(i)) for i in range(4)]
    imported = codes.model_copy(update={"columns": [profiled(ROW_ID, keys), *codes.columns]})
    assert is_dictionary(codes)
    assert not keyed_by_identifiers(imported) and is_dictionary(imported)
    # The source's own identifier column, of the same values, still says entities: the
    # table is read, its groups held to splitting it whole (a code list under a
    # surrogate id is one: test_link_entity_scopes).
    sourced = codes.model_copy(update={"columns": [profiled("record_key", keys), *codes.columns]})
    assert keyed_by_identifiers(sourced) and whole_scopes(sourced) and is_dictionary(sourced)
