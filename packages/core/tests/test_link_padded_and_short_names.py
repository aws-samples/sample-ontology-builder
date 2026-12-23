"""Keys a CSV export writes as its database stored them: fixed-width text padded with
blanks to the column's width (CHAR(n): `T4621` and 15 spaces), and references named in
short (cabincommref of a cabin's row naming communication.commregistry) beside keys every
table numbers alike (101, 102, ...), where only the name tells a reference from a
coincidence of values; and schemas of short names throughout, whose keys and references are
named by a table's name in short (a sailing's vsl, of vessel.vsl_id). Synthetic tables of
those shapes, run offline in DuckDB (linkbench's emulation)."""

import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parent))
import linkbench

from core.analysis import link
from core.analysis.link_columns import _key_like
from core.analysis.link_keys import abbreviated_reference
from core.analysis.link_relationships import PARENTS_ALIKE, SHORT_NAME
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


def _unconfirmed(result: link.LinkResult) -> dict[tuple[str, str, str, str], str]:
    return {
        (
            r.child_table.split(".")[1],
            r.pairs[0].child,
            r.parent_table.split(".")[1],
            r.pairs[0].parent,
        ): r.why
        for r in result.relationships
        if r.why.startswith("link.")
    }


def _short_names() -> duckdb.DuckDBPyConnection:
    """Hauliers numbered 101 to 126, vessels 1 to 9, shops 1 to 7, clients and stages 1 to
    60, each keyed by a word: their table's name in short, but for a shop's shop_id and a
    stage's level_id. 2,700 sailings hold numbers under words that name them, and under
    words that name no table."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    for name, key, first, count in (
        ("haulier", "hlr_no", 101, 26),
        ("vessel", "vsl_id", 1, 9),
        ("clnt", "cln_no", 1, 60),
        ("stages", "level_id", 1, 60),
        ("shops", "shop_id", 1, 7),
    ):
        db.execute(
            f"CREATE TABLE tpch.{name} AS SELECT CAST({first} + i AS BIGINT) AS {key}, "
            f"'{name} ' || i AS title FROM range({count}) t(i)"
        )
    db.execute(
        "CREATE TABLE tpch.sailing AS SELECT CAST(260000 + i AS BIGINT) AS slg_no, "
        "CAST(1 + i % 9 AS BIGINT) AS vsl, CAST(1 + (i * 5) % 9 AS BIGINT) AS vsl_deck, "
        "CAST(101 + (i * 7) % 26 AS BIGINT) AS hlr, CAST(101 + (i * 11) % 26 AS BIGINT) AS hlr_in, "
        "CAST(101 + (i * 5) % 26 AS BIGINT) AS snd_hlr, CAST(1 + i % 6 AS BIGINT) AS open_shops, "
        "CAST(1 + (i * 7) % 60 AS BIGINT) AS cln, CAST(1 + (i * 13) % 60 AS BIGINT) AS snd_cln, "
        "CAST(1 + (i * 17) % 60 AS BIGINT) AS player_level, CAST(1 + i % 4 AS BIGINT) AS drop_cln "
        "FROM range(2700) t(i)"
    )
    # How many clients each of 300 depots serves: 3 to 14, of the 60 there are.
    db.execute(
        "CREATE TABLE tpch.depot AS SELECT 'depot ' || i AS depot_name, "
        "CAST(3 + (i * 5) % 12 AS BIGINT) AS cln FROM range(300) t(i)"
    )
    return db


def test_numbers_named_by_a_tables_name_in_short_refer_to_its_key():
    db = _short_names()
    result = link.discover(linkbench.profiles(db), {}, linkbench.querier(db))
    joins, unconfirmed = _joins(result), _unconfirmed(result)
    # The word alone, or a role before it, where no count is written as the key is.
    assert {j for j in joins if j[0] in ("sailing", "depot")} == {
        ("sailing", "hlr", "haulier", "hlr_no"),
        ("sailing", "snd_hlr", "haulier", "hlr_no"),
    }
    # A client who sent something and a count of clients are written alike and hold the same
    # numbers, as do a vessel of nine and a part of a day: kept for a person to confirm.
    assert {pair: why for pair, why in unconfirmed.items() if pair[0] in ("sailing", "depot")} == {
        ("sailing", "vsl", "vessel", "vsl_id"): SHORT_NAME,
        ("sailing", "cln", "clnt", "cln_no"): SHORT_NAME,
        ("sailing", "snd_cln", "clnt", "cln_no"): SHORT_NAME,
        ("depot", "cln", "clnt", "cln_no"): SHORT_NAME,
    }
    # Not even that: the first few of a key's numbers, counting something of the row's own
    # (drop_cln); a word of a table called something else (a player's level, a table of
    # stages); a word with more after it, said of the thing (vsl_deck, hlr_in); a table's
    # name in full, no short form of it (how many shops are open).


def test_two_tables_a_short_name_may_name_are_both_left_unconfirmed():
    """Clients and clinics are both numbered 101 to 160 under the word cln, as rooms, seats
    and desks are: a visit's cln is a client or a clinic."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    for name, key in (("clnt", "cln_no"), ("clinic", "cln_id")):
        db.execute(
            f"CREATE TABLE tpch.{name} AS SELECT CAST(101 + i AS BIGINT) AS {key}, "
            f"'{name} ' || i AS title FROM range(60) t(i)"
        )
    db.execute(
        "CREATE TABLE tpch.visit AS SELECT CAST(260000 + i AS BIGINT) AS vst_no, "
        "CAST(101 + (i * 7) % 60 AS BIGINT) AS cln, CAST(101 + (i * 11) % 60 AS BIGINT) AS room, "
        "CAST(101 + (i * 13) % 60 AS BIGINT) AS seat, CAST(101 + (i * 17) % 60 AS BIGINT) AS desk "
        "FROM range(2700) t(i)"
    )
    result = link.discover(linkbench.profiles(db), {}, linkbench.querier(db))
    unconfirmed = _unconfirmed(result)
    assert not [j for j in _joins(result) if j[0] == "visit"]
    assert unconfirmed[("visit", "cln", "clnt", "cln_no")] == PARENTS_ALIKE
    assert unconfirmed[("visit", "cln", "clinic", "cln_id")] == PARENTS_ALIKE
