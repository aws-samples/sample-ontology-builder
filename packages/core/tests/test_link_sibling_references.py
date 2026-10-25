"""Two tables naming one parent's rows by the same reference are not each other's parent.

2026-10-26 (a rental schema copied to a warehouse): places are referred to by clients,
workers and shops, each by a place_id of their own, many workers and shops at a place
clients live at too. Every client has a place of its own,
so clients.place_id is unique too, and the link stage joined workers and shops to clients
on it (siblings of one parent) and places to clients (the parent named by its child).
Synthetic tables of that shape, run offline in DuckDB (linkbench's emulation)."""

import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parent))
import linkbench

from core.analysis import link
from core.analysis.link_relationships import REVERSED_REFERENCE, SIBLING_REFERENCE

PLACES = 640


def schema() -> duckdb.DuckDBPyConnection:
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.place AS SELECT i AS place_id, 'street ' || i AS street, "
        f"'district ' || (i % 17) AS district FROM range(1, {PLACES + 1}) t(i)"
    )
    # Each client at a place of its own: its place_id unique, as a key is.
    db.execute(
        "CREATE TABLE tpch.client AS SELECT i AS client_id, i + 4 AS place_id, "
        "'name ' || i AS full_name FROM range(1, 601) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.worker AS SELECT i AS worker_id, 5 + (i * 7) % 600 AS place_id, "
        "'w ' || i AS worker_name FROM range(1, 1501) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.shop AS SELECT i AS shop_id, 5 + (i * 11) % 600 AS place_id, "
        "'s ' || i AS shop_name FROM range(1, 501) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.booking AS SELECT i AS booking_id, 1 + (i % 600) AS client_id, "
        "1 + (i % 500) AS shop_id FROM range(1, 4001) t(i)"
    )
    return db


def test_siblings_of_one_parent_and_a_parent_named_by_its_child_are_no_joins():
    db = schema()
    result = link.discover(linkbench.profiles(db), {}, linkbench.querier(db))
    joins = {
        (
            r.child_table.split(".")[1],
            r.pairs[0].child,
            r.parent_table.split(".")[1],
            r.pairs[0].parent,
        )
        for r in result.relationships
        if r.status == "join" and len(r.pairs) == 1 and not r.parent_conditions
    }
    # Each reference joins the parent's key.
    for child in ("client", "worker", "shop"):
        assert (child, "place_id", "place", "place_id") in joins
    # Not the siblings to one another, nor the parent to a child holding its key uniquely.
    for child in ("worker", "shop", "place"):
        assert (child, "place_id", "client", "place_id") not in joins
    why = {
        (r.child_table.split(".")[1], r.parent_table.split(".")[1]): r.why
        for r in result.relationships
        if r.status == "shared_domain" and r.pairs[0].child == "place_id"
    }
    assert why.get(("worker", "client")) == SIBLING_REFERENCE
    assert why.get(("place", "client")) == REVERSED_REFERENCE
    # The facts still join their parents.
    assert ("booking", "client_id", "client", "client_id") in joins
    assert ("booking", "shop_id", "shop", "shop_id") in joins
