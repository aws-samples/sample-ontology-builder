"""A parent column that is itself a reference to another table's key, named as a role of
it (a user's highest-level character), holds that table's values: a child naming the
other table's rows (a character's holdings) finds most of them there, and is measured as
a join. It meets the user whose highest-level character it is, not the character's own
user: a character of a user who has several is lost (2026-10-09, a warehouse copy: three
children met a user master so, one of them on 69% of its rows). The child reaches its own
parent through the other table; the pair is kept unconfirmed, with why.

The warehouse is DuckDB; the analysis's link stage reads it as it reads Athena.
"""

import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parent))
import linkbench

from core.analysis import link
from core.analysis.link_relationships import (
    ROLE_REFERENCE,
    Evidence,
    Pair,
    Relationship,
    confirmed,
    unconfirm_role_references,
)

# Most users have one character (as measured: most children found their row there).
USERS, CHARACTERS = 1000, 1200


def warehouse() -> duckdb.DuckDBPyConnection:
    """Users with a character each, a fifth of them with a second, the highest-level one
    named on the user's row; every character's holdings."""
    db = duckdb.connect()
    db.execute("SET threads = 1")
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.characters AS SELECT "
        "'C' || lpad(CAST(i AS VARCHAR), 6, '0') AS character_id, "
        f"'U' || lpad(CAST(i % {USERS} AS VARCHAR), 6, '0') AS user_id, "
        "CAST(hash(i, 'level') % 90 AS INTEGER) + 1 AS char_level "
        f"FROM range({CHARACTERS}) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.users AS SELECT user_id, "
        "arg_max(character_id, char_level) AS top_character_id, "
        "'R' || CAST(hash(user_id) % 7 AS VARCHAR) AS region_cd "
        "FROM tpch.characters GROUP BY user_id"
    )
    db.execute(
        "CREATE TABLE tpch.holdings AS SELECT c.character_id, "
        "'G' || CAST(g AS VARCHAR) AS item_cd, "
        "CAST(hash(c.character_id, g) % 500 AS INTEGER) AS quantity "
        "FROM tpch.characters c CROSS JOIN range(3) t(g)"
    )
    return db


def found(result: link.LinkResult) -> dict[tuple[str, str, str, str], Relationship]:
    return {
        (r.child_table, r.pairs[0].child, r.parent_table, r.pairs[0].parent): r
        for r in result.relationships
        if len(r.pairs) == 1
    }


def published(rel: Relationship) -> bool:
    return rel.status == "join" and confirmed(rel)


def test_a_child_meeting_a_parent_on_its_role_reference_is_kept_unconfirmed():
    db = warehouse()
    rels = found(link.discover(linkbench.profiles(db), {}, linkbench.querier(db)))

    # The reference itself, and each child's own parents, are joins.
    assert published(rels[("tpch.users", "top_character_id", "tpch.characters", "character_id")])
    assert published(rels[("tpch.holdings", "character_id", "tpch.characters", "character_id")])
    assert published(rels[("tpch.characters", "user_id", "tpch.users", "user_id")])
    # A character, and a character's holdings, meet the user on its role: kept, with why.
    for child in ("tpch.characters", "tpch.holdings"):
        rel = rels[(child, "character_id", "tpch.users", "top_character_id")]
        assert rel.measurement is not None and not published(rel)
        assert rel.why == ROLE_REFERENCE


def _join(child_table: str, child: str, parent_table: str, parent: str) -> Relationship:
    evidence = Evidence(child=child, parent=parent, shared=50, containment=0.99, sketch_level=0)
    return Relationship(
        child_table=child_table,
        parent_table=parent_table,
        pairs=[Pair(child=child, parent=parent)],
        evidence=[evidence],
        status="join",
        cardinality="N:1",
    )


def test_only_a_parent_column_named_as_a_role_of_the_key_it_references_is_one():
    reference = _join("users", "top_character_id", "characters", "character_id")
    own = _join("characters", "character_id", "users", "top_character_id")
    through = _join("holdings", "character_id", "characters", "character_id")
    child = _join("holdings", "character_id", "users", "top_character_id")
    # A child that names the parent's column alone, reaching nothing else: no evidence
    # it names the other table's rows, so the join stands.
    alone = _join("orders", "character_id", "users", "top_character_id")
    # A parent column of the same name as the key it holds is the parent's own key.
    extension = _join("profiles", "character_id", "characters", "character_id")
    detail = _join("holdings", "character_id", "profiles", "character_id")
    rels = [reference, own, through, child, alone, extension, detail]

    unconfirm_role_references(rels)

    assert [r.why for r in rels] == ["", ROLE_REFERENCE, "", ROLE_REFERENCE, "", "", ""]
    assert [r.status for r in rels] == [
        "join",
        "shared_domain",
        "join",
        "shared_domain",
        "join",
        "join",
        "join",
    ]
