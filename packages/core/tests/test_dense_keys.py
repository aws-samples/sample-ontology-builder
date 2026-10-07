"""Two tables whose keys are both dense sequences hold the same values whether or not
they are one subject: a guild's members numbered 1..N and a day's rows numbered 1..N are
contained in each other as a detail table's rows are in its entity's. Values cannot tell
them apart, so neither a join nor a shared axis is published on such a pair without
independent evidence: a column named after the other table, both joining one parent, or
a confirmed edit. Without it the pair is unconfirmed, with a code the steward reads.

The engine is the oracle for what a false tie costs (DuckDB runs the compiled SQL).
"""

import sys
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import linkbench
from test_query_semantics import compiled

from knoria_core.analysis import link, link_relationships
from knoria_core.query.plan import PlanRefusal

N = 600

# How each table's key is named: every one "id"; a key named after its own table (a
# detail table's after its entity); every one "id" and references named for nothing.
CONVENTIONS = ("id", "no", "opaque")
# How the keys are written and numbered.
VARIANTS = ("bigint", "int", "text", "from_1001", "gapped", "near_dense")


def _keys(variant: str, rows: int, side: str) -> str:
    start = 1001 if variant == "from_1001" else 1
    drop = {"gapped": 10, "near_dense": 3 if side == "b" else 0}.get(variant, 0)
    total = int(rows / (1 - drop / 100)) if drop else rows
    keep = f"WHERE hash(i, '{side}gap') % 100 >= {drop}" if drop else ""
    kind = {"int": "INTEGER", "text": "VARCHAR"}.get(variant, "BIGINT")
    return (
        f"SELECT CAST(i + {start} AS {kind}) AS k, i FROM range({total}) t(i) {keep} "
        f"ORDER BY i LIMIT {rows}"
    )


def _key(convention: str, table: str) -> str:
    return f"{table}_no" if convention == "no" else "id"


def warehouse(case: str, variant: str, convention: str) -> duckdb.DuckDBPyConnection:
    """Tables a and b (as `case` relates them), and c and d referring to a."""
    db = duckdb.connect()
    db.execute("SET threads = 1")
    db.execute("CREATE SCHEMA tpch")
    a_key = _key(convention, "a")
    db.execute(
        f"CREATE TABLE tpch.a AS SELECT k AS {a_key}, 'a-' || (hash(i, 'a') % 97) AS label "
        f"FROM ({_keys(variant, N, 'a')})"
    )
    if case == "extension":
        # b details a: its rows keyed by a's keys, named as a names them.
        db.execute(
            f"CREATE TABLE tpch.b AS SELECT {a_key}, 'b-' || (hash({a_key}, 'b') % 89) AS note "
            f"FROM tpch.a"
        )
    else:
        rows = N if case == "independent" else int(N * 1.03)
        db.execute(
            f"CREATE TABLE tpch.b AS SELECT k AS {_key(convention, 'b')}, "
            f"'b-' || (hash(i, 'b') % 89) AS note FROM ({_keys(variant, rows, 'b')})"
        )
    for other in ("c", "d"):
        ref = f"ref_{other}" if convention == "opaque" else _key("no", "a")
        db.execute(
            f"CREATE TABLE tpch.{other} AS SELECT i + 1 AS {_key(convention, other)}, "
            f"(SELECT {a_key} FROM tpch.a ORDER BY hash({a_key}, i) LIMIT 1) AS {ref} "
            f"FROM range(900) t(i)"
        )
    return db


def between_a_and_b(db) -> list[link_relationships.Relationship]:
    result = link.discover(linkbench.profiles(db), {}, linkbench.querier(db))
    pair = {"tpch.a", "tpch.b"}
    return [r for r in result.relationships if {r.child_table, r.parent_table} == pair]


def published(rel: link_relationships.Relationship) -> bool:
    """As the knowledge is assembled from it: a join, or a single pair of shared values."""
    return rel.status == "join" or (
        rel.status == "shared_domain" and len(rel.pairs) == 1 and link_relationships.confirmed(rel)
    )


@pytest.mark.parametrize("variant", VARIANTS)
@pytest.mark.parametrize("convention", CONVENTIONS)
@pytest.mark.parametrize("case", ["independent", "independent_near"])
def test_two_tables_numbering_their_own_rows_are_not_tied_by_it(case, convention, variant):
    rels = between_a_and_b(warehouse(case, variant, convention))

    # Not a candidate at all where their names say they are not one another's (a_no,
    # b_no); measured and left unconfirmed where the names say nothing (id).
    assert not any(published(r) for r in rels)
    assert {r.why for r in rels} <= {link_relationships.DENSE_KEYS}


@pytest.mark.parametrize("variant", VARIANTS)
def test_a_detail_table_keyed_by_its_entitys_key_as_the_entity_names_it_is_joined(variant):
    rels = between_a_and_b(warehouse("extension", variant, "no"))

    assert any(r.status == "join" and published(r) for r in rels)


@pytest.mark.parametrize("convention", ["id", "opaque"])
def test_a_detail_table_keyed_by_a_bare_row_number_waits_for_a_confirmation(convention):
    # The cost of the rule: its key says nothing of its entity, and its values are any
    # other table's row numbers. It is kept, unconfirmed, for the steward to confirm.
    rels = between_a_and_b(warehouse("extension", "bigint", convention))

    assert rels and not any(published(r) for r in rels)
    assert {r.why for r in rels} == {link_relationships.DENSE_KEYS}


def test_a_count_over_a_tie_of_two_row_numberings_is_refused_not_a_wrong_number():
    """The live CSV case's shape: 1,500 and 8,174 rows numbered from 1, no join between
    them, their players the subject they share. Compiled on the axis published before,
    the members' rows count 1,500 (a day's rows 1..1,500); the rows of the players who
    are members are 4,087."""
    from knoria_core.knowledge.model import (
        ColumnKnowledge,
        KnowledgeSnapshot,
        SharedAxis,
        TableKnowledge,
        UnconfirmedPair,
    )
    from knoria_core.query.spec import Measure, QuerySpec, RowsIn

    db = duckdb.connect()
    db.execute("CREATE SCHEMA g")
    db.execute(
        "CREATE TABLE g.members AS SELECT i + 1 AS id, (i * 2)::BIGINT AS player_id "
        "FROM range(1500) t(i)"
    )
    db.execute(
        "CREATE TABLE g.daily AS SELECT i + 1 AS id, (hash(i, 'p') % 3000)::BIGINT AS player_id "
        "FROM range(8174) t(i)"
    )
    truth = db.execute(
        "SELECT count(*) FROM g.daily WHERE player_id IN (SELECT player_id FROM g.members)"
    ).fetchone()[0]

    def table(name: str) -> TableKnowledge:
        return TableKnowledge(
            id=f"g.{name}",
            source_id="s",
            database="g",
            name=name,
            role="event",
            key_columns=["id"],
            columns=[
                ColumnKnowledge(name="id", type="bigint", role="identifier"),
                ColumnKnowledge(name="player_id", type="bigint", role="identifier"),
            ],
        )

    pair = dict(table="g.members", column="id", other_table="g.daily", other_column="id")
    before = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[table("members"), table("daily")],
        joins=[],
        shared_domains=[SharedAxis(id="x", shared=51, overlap=1.0, **pair)],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(aggregation="count", table="g.daily", label="건수")],
        rows_in=[RowsIn(table="g.members", present=True)],
    )
    # Phase 1 compiled it on that axis and counted 1,500 where the truth is 4,087; the
    # plan ties a count of rows only through an identifier, never two row numberings.
    assert truth == 4087
    with pytest.raises(PlanRefusal) as tied:
        compiled(before, spec)
    assert tied.value.code == "rows_in.tie"

    # As assembled now: not an axis, an unconfirmed pair; the refusal says why, by code.
    now = before.model_copy(
        update={
            "shared_domains": [],
            "unconfirmed_pairs": [
                UnconfirmedPair(
                    id="x", shared=51, overlap=1.0, reason=link_relationships.DENSE_KEYS, **pair
                )
            ],
        }
    )
    with pytest.raises(PlanRefusal) as refused:
        compiled(now, spec)
    assert refused.value.code == "rows_in.subject"
    # The refusal says why the pair is no tie (unit h: phase 1 named it, the plan does not
    # yet): test_an_unconfirmed_pair_is_named_as_why_no_tie_is_made.
    UNCONFIRMED.append((now, spec))


UNCONFIRMED: list = []


@pytest.mark.xfail(
    strict=True, reason="unit (h): the plan's refusal does not name an unconfirmed pair's reason"
)
def test_an_unconfirmed_pair_is_named_as_why_no_tie_is_made():
    if not UNCONFIRMED:
        test_a_count_over_a_tie_of_two_row_numberings_is_refused_not_a_wrong_number()
    now, spec = UNCONFIRMED[0]
    with pytest.raises(PlanRefusal, match=link_relationships.DENSE_KEYS):
        compiled(now, spec)


def star(n: int, convention: str) -> tuple[duckdb.DuckDBPyConnection, set, set]:
    """n tables: a quarter dimensions, the rest facts with three references each and
    their own row numbers, and a 1:1 extension of the first dimension. Keys from a seed
    of each dimension's own. The foreign keys, and the pairs one subject's either way."""
    db = duckdb.connect()
    db.execute("SET threads = 1")
    db.execute("CREATE SCHEMA tpch")
    dims = [f"dim{d}" for d in range(max(2, n // 4))]
    facts = [f"fact{f}" for f in range(n - len(dims))]
    ref = {"id": "{p}_id", "no": "{p}_no", "opaque": "ref{k}"}[convention]
    for d, dim in enumerate(dims):
        db.execute(
            f"CREATE TABLE tpch.{dim} AS SELECT i + {1 + 100_000 * (d + 1)} AS "
            f"{_key(convention, dim)}, 'n-' || (hash(i, '{dim}') % 97) AS label "
            f"FROM range(200) t(i)"
        )
    key = _key(convention, dims[0])
    db.execute(
        f"CREATE TABLE tpch.{dims[0]}_ext AS SELECT {key}, "
        f"'x-' || (hash({key}, 'x') % 91) AS note FROM tpch.{dims[0]}"
    )
    fks = set()
    for f, fact in enumerate(facts):
        parents = [dims[(f * 3 + k) % len(dims)] for k in range(3)]
        refs = ", ".join(
            f"(hash(i, '{fact}{k}') % 200 + {1 + 100_000 * (dims.index(p) + 1)})::BIGINT "
            f"AS {ref.format(p=p, k=k)}"
            for k, p in enumerate(parents)
        )
        db.execute(
            f"CREATE TABLE tpch.{fact} AS SELECT i + 1 AS {_key(convention, fact)}, {refs}, "
            f"(hash(i, '{fact}amt') % 100000)::BIGINT AS amount FROM range(2000) t(i)"
        )
        fks |= {(fact, p) for p in parents}
    ext = f"{dims[0]}_ext"
    # The extension and its dimension, either way; and a reference to the dimension
    # names its extension's rows as well (its keys are the dimension's).
    one = {(ext, dims[0]), (dims[0], ext)} | {(f, ext) for f, p in fks if p == dims[0]}
    return db, fks, one


@pytest.mark.parametrize("convention", CONVENTIONS)
def test_a_star_of_tables_numbering_their_rows_gets_only_true_joins_and_no_false_axes(convention):
    db, fks, one = star(12, convention)

    result = link.discover(linkbench.profiles(db), {}, linkbench.querier(db))

    def pair(r):
        return (r.child_table.split(".")[1], r.parent_table.split(".")[1])

    joins = {pair(r) for r in result.relationships if r.status == "join"}
    axes = {
        pair(r)
        for r in result.relationships
        if r.status == "shared_domain" and len(r.pairs) == 1 and link_relationships.confirmed(r)
    }
    # Precision 1.0 on joins and axes: every published tie is a foreign key, or the
    # extension's.
    assert joins <= fks | one, sorted(joins - fks - one)
    assert axes <= one, sorted(axes)
    if convention != "opaque":
        # Recall: references named for their parent are joined. Named for nothing,
        # they are not (a known limit, as linkbench records it).
        assert fks <= joins
    if convention == "no":
        # The extension, keyed as its dimension names its key: joined.
        assert joins & {(ext, dim) for ext, dim in one if dim.startswith("dim")}


def test_the_knowledge_keeps_an_unconfirmed_pair_with_why_and_shows_it_only_where_both_are_seen():
    from knoria_core.knowledge.assemble import assemble
    from knoria_core.query.firewall import DataScope, visible
    from knoria_core.sources.catalog import Catalog, Column, Table

    db = warehouse("independent", "bigint", "id")
    profiles = linkbench.profiles(db)
    result = link.discover(profiles, {}, linkbench.querier(db))
    catalog = Catalog(
        captured_at=datetime.now(UTC),
        databases=["tpch"],
        tables=[
            Table(
                database=p.database,
                name=p.table,
                columns=[Column(name=c.name, type=c.type) for c in p.columns],
            )
            for p in profiles
        ],
    )
    snapshot = assemble(
        project_id="p",
        version=1,
        source_id="s",
        run_id="r",
        catalog=catalog,
        profiles={f"{p.database}.{p.table}": p for p in profiles},
        relationships=result.relationships,
        interpretations={},
    )

    ab = {"tpch.a", "tpch.b"}
    assert not any({j.child_table, j.parent_table} == ab for j in snapshot.joins)
    assert not any({d.table, d.other_table} == ab for d in snapshot.shared_domains)
    held = [p for p in snapshot.unconfirmed_pairs if {p.table, p.other_table} == ab]
    assert held and {p.reason for p in held} == {link_relationships.DENSE_KEYS}
    # A member kept from b sees no pair naming it.
    kept = visible(snapshot, DataScope(tables=frozenset({"tpch.a", "tpch.c", "tpch.d"})))
    assert all("tpch.b" not in (p.table, p.other_table) for p in kept.unconfirmed_pairs)
