"""Keys a CSV export writes as its database stored them: fixed-width text padded with
blanks to the column's width (CHAR(n): `T4621` and 15 spaces), and references named in
short (cabincommref of a cabin's row naming communication.commregistry) beside keys every
table numbers alike (101, 102, ...), where only the name tells a reference from a
coincidence of values. Synthetic tables of those shapes, run offline in DuckDB
(linkbench's emulation)."""

import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parent))
import linkbench

from core.analysis import link
from core.analysis.link_columns import _key_like
from core.analysis.link_keys import abbreviated_reference
from core.analysis.profile import ColumnProfile, ValueCount


def _joins(result: link.LinkResult) -> set[tuple[str, str, str, str]]:
    return {
        (
            r.child_table.split(".")[1],
            r.pairs[0].child,
            r.parent_table.split(".")[1],
            r.pairs[0].parent,
        )
        for r in result.relationships
        if r.status == "join" and len(r.pairs) == 1 and not r.parent_conditions
    }


def _profile(values: list[str]) -> ColumnProfile:
    return ColumnProfile(
        name="c",
        type="string",
        non_null=len(values),
        distinct=len(values),
        values_complete=True,
        values=[ValueCount(value=v, count=1) for v in values],
    )


def test_a_padded_code_is_key_like_and_padded_prose_is_not():
    assert _key_like(_profile([f"{'T' + str(1000 + i):<20}" for i in range(50)]))
    assert _key_like(_profile([f"{'AS' + str(700000 + i):<36}" for i in range(50)]))
    # Words with a space between them stay prose however they are padded.
    assert not _key_like(_profile([f"{'North Ridge ' + str(i):<60}" for i in range(50)]))


def test_padded_keys_join_their_parent_whatever_the_child_calls_them():
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.scopes AS SELECT rpad('T' || (1000 + i), 20, ' ') AS scoperegistry, "
        "rpad('Site ' || (i % 40), 60, ' ') AS site, i % 7 AS mirrors FROM range(900) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.signals AS SELECT "
        "rpad('AS' || (700000 + i * 13), 36, ' ') AS signalregistry, "
        "rpad('T' || (1000 + (i * 7) % 900), 20, ' ') AS mount, i % 50 AS strength "
        "FROM range(1000) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.decoding AS SELECT "
        "rpad('AS' || (700000 + i * 13), 36, ' ') AS signalref, "
        "(i * 3) % 100 AS confidence FROM range(1000) t(i)"
    )
    result = link.discover(linkbench.profiles(db), {}, linkbench.querier(db))
    joins = _joins(result)
    assert ("signals", "mount", "scopes", "scoperegistry") in joins
    assert ("decoding", "signalref", "signals", "signalregistry") in joins or (
        "signals",
        "signalregistry",
        "decoding",
        "signalref",
    ) in joins
    # A padded place name is no key: nothing joins on it.
    assert not any("site" in (j[1], j[3]) for j in joins)


def _numbered_alike() -> duckdb.DuckDBPyConnection:
    """Every table keyed 101 to 1100, one row each; references named in short."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    n = 1000
    db.execute(
        "CREATE TABLE tpch.communication AS SELECT 100 + i AS commregistry, "
        f"'band ' || (i % 9) AS band FROM range(1, {n + 1}) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.location AS SELECT 100 + i AS locationregistry, "
        f"(i * 37) % 900 AS altitude FROM range(1, {n + 1}) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.gauges AS SELECT 100 + i AS gaugeregistry, "
        f"(i * 11) % 77 AS pressure FROM range(1, {n + 1}) t(i)"
    )
    # The references shuffled, so no two columns of a row hold the same number.
    db.execute(
        "CREATE TABLE tpch.cabinenvironment AS SELECT 100 + i AS cabinregistry, "
        f"100 + 1 + ((i * 7) % {n}) AS cabincommref, "
        f"100 + 1 + ((i * 13) % {n}) AS cabinlocref, (i * 5) % 40 AS temperature "
        f"FROM range(1, {n + 1}) t(i)"
    )
    return db


def test_references_in_short_join_keys_numbered_alike_and_nothing_else_does():
    db = _numbered_alike()
    result = link.discover(linkbench.profiles(db), {}, linkbench.querier(db))
    joins = _joins(result)
    assert ("cabinenvironment", "cabincommref", "communication", "commregistry") in joins
    assert ("cabinenvironment", "cabinlocref", "location", "locationregistry") in joins
    # The same numbers under names pointing nowhere tie nothing: the gauges, each
    # table's own key, the references to a table they do not name.
    for child, column, parent, key in joins:
        assert "gauges" not in (child, parent)
        assert column != "cabinregistry" and key != "cabinregistry"
    assert ("cabinenvironment", "cabincommref", "location", "locationregistry") not in joins
    assert ("cabinenvironment", "cabinlocref", "communication", "commregistry") not in joins


def test_a_name_in_short_reads_what_it_names():
    def short(child: str, child_table: str, parent: str, parent_table: str) -> bool:
        return abbreviated_reference(child, child_table, parent, parent_table)

    # What it names contracted, before a word for referring.
    assert short("devlink", "sessions", "devkey", "devices")
    assert short("risktie", "compliance", "risktrace", "riskmanagement")
    assert short("mdataref", "indicators", "marketdatanode", "marketdata")
    assert short("seshlink2", "interactions", "seshkey", "sessions")
    # After a contraction of its own table's name; with a role after it.
    assert short("cabincommref", "cabinenvironment", "commregistry", "communication")
    assert short("engfluidspbref", "engineandfluids", "powerbattregistry", "powerbattery")
    assert short(
        "lightreadrefobserved", "assessments", "lightradregistry", "lightandradiationreadings"
    )
    # Not a reference: no word for referring, one only inside a word, a single letter,
    # a name of its own table (its own key), what it names not the parent.
    assert not short("amount", "orders", "amountkey", "amounts")
    assert not short("valid", "checks", "vendorid", "vendors")
    assert not short("xref", "orders", "xenonkey", "xenons")
    assert not short("reckey", "recommendations", "rectrace", "systemperformance")
    assert not short("authref", "articles", "userkey", "users")
    assert not short("cabinlocref", "cabinenvironment", "commregistry", "communication")
