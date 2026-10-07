"""A benchmark of join discovery on a TPC-H shaped schema, run offline in DuckDB.

Eight tables with TPC-H's keys: dense surrogates counted from 1 (every small integer is
some table's key), the eight foreign keys between them, and integer columns that are not
keys (sizes, quantities, line numbers) whose values those keys also hold. Keys are
integers, or the same numbers written as text, as a warehouse loading everything as
strings keeps them.

Athena's two table reads the link stage relies on (the profile's sample and the hash
sketch) are emulated as the reviewer's reproduction did (a Bernoulli sample of at most
SAMPLE_ROWS rows, the values of lowest md5); every other query the stage writes runs as
written, read into DuckDB by sqlglot.
"""

import hashlib
import re
import threading

import duckdb
import sqlglot

from knoria_core.analysis import link, link_sketches
from knoria_core.analysis.athena import QueryResult
from knoria_core.analysis.profile import (
    MAX_VALUE_LENGTH,
    SAMPLE_ROWS,
    VALUES_PER_COLUMN,
    ColumnProfile,
    TableProfile,
    ValueCount,
    sample_percent,
)

# The eight foreign keys, (child table, child columns) -> (parent table, parent columns).
TRUTH = {
    ("lineitem", ("l_orderkey",), "orders", ("o_orderkey",)),
    ("lineitem", ("l_partkey", "l_suppkey"), "partsupp", ("ps_partkey", "ps_suppkey")),
    ("partsupp", ("ps_partkey",), "part", ("p_partkey",)),
    ("partsupp", ("ps_suppkey",), "supplier", ("s_suppkey",)),
    ("orders", ("o_custkey",), "customer", ("c_custkey",)),
    ("customer", ("c_nationkey",), "nation", ("n_nationkey",)),
    ("supplier", ("s_nationkey",), "nation", ("n_nationkey",)),
    ("nation", ("n_regionkey",), "region", ("r_regionkey",)),
}
# True as well, implied by the composite: a line's part and its supplier.
IMPLIED = {
    ("lineitem", ("l_partkey",), "part", ("p_partkey",)),
    ("lineitem", ("l_suppkey",), "supplier", ("s_suppkey",)),
}


def generate(db: duckdb.DuckDBPyConnection, *, text_keys: bool, scale: int = 1) -> None:
    """TPC-H's shape at about a hundredth of scale factor 1 (`scale` multiplies it), its
    choices drawn from a hash of the row number so that every run is the same."""
    parts, suppliers, customers, orders = 2000 * scale, 100 * scale, 1500 * scale, 15000 * scale
    key = "VARCHAR" if text_keys else "BIGINT"

    def pick(salt: str, n: int, of: str = "i") -> str:
        """0 .. n-1, drawn from the row."""
        return f"(hash({of}, '{salt}') % {n})::BIGINT"

    def k(value: str) -> str:
        return f"CAST({value} AS {key})"

    db.execute("CREATE SCHEMA IF NOT EXISTS tpch")
    statements = [
        f"CREATE TABLE tpch.region AS SELECT {k('i')} AS r_regionkey, 'R' || i AS r_name "
        "FROM range(5) t(i)",
        f"CREATE TABLE tpch.nation AS SELECT {k('i')} AS n_nationkey, 'N' || i AS n_name, "
        f"{k('i % 5')} AS n_regionkey FROM range(25) t(i)",
        f"CREATE TABLE tpch.supplier AS SELECT {k('i')} AS s_suppkey, 'S' || i AS s_name, "
        f"{k(pick('sn', 25))} AS s_nationkey, {pick('sa', 10000)} - 999.5 AS s_acctbal "
        f"FROM range(1, {suppliers + 1}) t(i)",
        f"CREATE TABLE tpch.customer AS SELECT {k('i')} AS c_custkey, 'C' || i AS c_name, "
        f"{k(pick('cn', 25))} AS c_nationkey, {pick('ca', 10000)} - 999.5 AS c_acctbal "
        f"FROM range(1, {customers + 1}) t(i)",
        f"CREATE TABLE tpch.part AS SELECT {k('i')} AS p_partkey, 'part ' || i AS p_name, "
        f"1 + {pick('ps', 50)} AS p_size, 900 + i / 10 AS p_retailprice "
        f"FROM range(1, {parts + 1}) t(i)",
        # Four suppliers for each part, spread as TPC-H spreads them.
        f"CREATE TABLE tpch.partsupp AS SELECT {k('p')} AS ps_partkey, "
        f"{k(f'(p + j * ({suppliers} // 4 + (p - 1) // {suppliers})) % {suppliers} + 1')} "
        "AS ps_suppkey, "
        f"1 + {pick('pa', 9999, 'p * 4 + j')} AS ps_availqty, "
        f"1 + {pick('pc', 1000, 'p * 4 + j')} AS ps_supplycost "
        f"FROM range(1, {parts + 1}) a(p), range(4) b(j)",
        # Two customers in three place orders, as in TPC-H.
        f"CREATE TABLE tpch.orders AS SELECT {k('i')} AS o_orderkey, "
        f"{k('c + (c - 1) // 2')} AS o_custkey, "
        f"900 + {pick('ot', 500000)} AS o_totalprice, 0 AS o_shippriority "
        f"FROM (SELECT i, 1 + {pick('oc', customers * 2 // 3)} AS c "
        f"FROM range(1, {orders + 1}) t(i))",
        f"CREATE TABLE tpch.lineitem AS SELECT {k('o')} AS l_orderkey, ps_partkey AS l_partkey, "
        "ps_suppkey AS l_suppkey, n AS l_linenumber, "
        f"1 + {pick('lq', 50, 'o * 8 + n')} AS l_quantity, "
        f"900 + {pick('le', 100000, 'o * 8 + n')} AS l_extendedprice "
        f"FROM range(1, {orders + 1}) a(o), range(1, 8) b(n), "
        "(SELECT *, row_number() OVER (ORDER BY ps_partkey, ps_suppkey) - 1 AS offer "
        "FROM tpch.partsupp) s "
        f"WHERE n <= 1 + {pick('ln', 7, 'o')} AND s.offer = {pick('lp', parts * 4, 'o * 8 + n')}",
    ]
    for statement in statements:
        db.execute(statement)


def dbgen(db: duckdb.DuckDBPyConnection, *, text_keys: bool, sf: float = 0.01) -> None:
    """TPC-H itself, from DuckDB's tpch extension (when it can be loaded)."""
    db.execute("LOAD tpch")
    db.execute(f"CALL dbgen(sf={sf})")
    db.execute("CREATE SCHEMA IF NOT EXISTS tpch")
    for (name,) in db.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
    ).fetchall():
        columns = [
            c
            for (c,) in db.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = 'main' "
                f"AND table_name = '{name}' ORDER BY ordinal_position"
            ).fetchall()
        ]
        chosen = ", ".join(
            f"CAST({c} AS VARCHAR) AS {c}" if text_keys and c.endswith("key") else c
            for c in columns
        )
        db.execute(f"CREATE TABLE tpch.{name} AS SELECT {chosen} FROM main.{name}")


def _athena_type(duck: str) -> str:
    d = duck.upper()
    if d in {"INTEGER", "BIGINT"}:
        return "bigint"
    if d.startswith("DECIMAL"):
        return d.lower()
    if d in {"DATE", "DOUBLE"}:
        return d.lower()
    return "string"


def profiles(db: duckdb.DuckDBPyConnection) -> list[TableProfile]:
    found = []
    names = [
        n
        for (n,) in db.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'tpch' ORDER BY 1"
        ).fetchall()
    ]
    for table in names:
        columns = db.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'tpch' "
            f"AND table_name = '{table}' ORDER BY ordinal_position"
        ).fetchall()
        rows = db.execute(f"SELECT count(*) FROM tpch.{table}").fetchone()[0]
        percent = sample_percent(rows, SAMPLE_ROWS)
        sample = f" USING SAMPLE {percent}% (bernoulli, 7)" if percent < 100 else ""
        read = ", ".join(f"CAST({c} AS VARCHAR)" for c, _ in columns)
        data = db.execute(f"SELECT {read} FROM tpch.{table}{sample} LIMIT {SAMPLE_ROWS}").fetchall()
        out = []
        for i, (name, kind) in enumerate(columns):
            counts: dict[str, int] = {}
            for row in data:
                v = row[i]
                if v is not None and 1 <= len(v) <= MAX_VALUE_LENGTH:
                    counts[v] = counts.get(v, 0) + 1
            kept = sorted(counts, key=lambda v: hashlib.md5(v.encode()).digest())[
                :VALUES_PER_COLUMN
            ]
            out.append(
                ColumnProfile(
                    name=name,
                    type=_athena_type(kind),
                    non_null=sum(counts.values()),
                    distinct=len(counts),
                    values_complete=len(counts) <= VALUES_PER_COLUMN,
                    values=sorted(
                        (ValueCount(value=v, count=counts[v]) for v in kept),
                        key=lambda v: (-v.count, v.value),
                    ),
                )
            )
        found.append(
            TableProfile(
                database="tpch",
                table=table,
                status="profiled",
                partition_rows=rows,
                sample_percent=percent,
                sample_rows=len(data),
                columns=out,
            )
        )
    return found


def querier(db: duckdb.DuckDBPyConnection):
    """The link stage's queries, as Athena would answer them."""
    lock = threading.Lock()

    def query(sql: str) -> QueryResult:
        with lock:
            if "from_big_endian_64" in sql:
                table = re.search(r'FROM "tpch"\."(\w+)"', sql).group(1)
                rows = []
                for column, limit in re.findall(r"WHEN '(\w+)' THEN (-?\d+)", sql):
                    for (v,) in db.execute(
                        f"SELECT DISTINCT CAST({column} AS VARCHAR) FROM tpch.{table} "
                        f"WHERE {column} IS NOT NULL"
                    ).fetchall():
                        if 1 <= len(v) <= 100 and link_sketches.hash64(v) <= int(limit):
                            rows.append([column, v])
                return QueryResult(["k", "v"], rows, 0)
            if "UNNEST(MAP" in sql and " IN (" in sql:
                # A lookup of values in a table's columns (link_sketches.lookup_sql).
                table = re.search(r'FROM "tpch"\."(\w+)"', sql).group(1)
                keys = re.findall(r"'(\w+)'", re.search(r"ARRAY\[([^\]]*)\]", sql).group(1))
                asked = set(re.findall(r"'([^']*)'", sql.rsplit(" IN (", 1)[1]))
                rows = [
                    [column, v]
                    for column in keys
                    for (v,) in db.execute(
                        f"SELECT DISTINCT CAST({column} AS VARCHAR) FROM tpch.{table}"
                    ).fetchall()
                    if v in asked
                ]
                return QueryResult(["k", "v"], rows, 0)
            [duck] = sqlglot.transpile(sql, read="trino", write="duckdb")
            result = db.execute(duck)
            return QueryResult(
                [d[0] for d in result.description],
                [[None if v is None else str(v) for v in r] for r in result.fetchall()],
                0,
            )

    return query


def score(result: link.LinkResult) -> dict[str, object]:
    """Precision over every join found, recall over the eight foreign keys."""

    def key(r):
        pairs = sorted((p.child, p.parent) for p in r.pairs)
        return (
            r.child_table.split(".")[1],
            tuple(c for c, _ in pairs),
            r.parent_table.split(".")[1],
            tuple(p for _, p in pairs),
        )

    def norm(t):
        child, cs, parent, ps = t
        pairs = sorted(zip(cs, ps, strict=True))
        return (child, tuple(c for c, _ in pairs), parent, tuple(p for _, p in pairs))

    truth = {norm(t) for t in TRUTH}
    right = truth | {norm(t) for t in IMPLIED}
    joins = {key(r) for r in result.relationships if r.status == "join"}
    good = joins & right
    return {
        "joins": len(joins),
        "precision": len(good) / len(joins) if joins else 1.0,
        "recall": len(joins & truth) / len(truth),
        "false": sorted(joins - right),
        "missed": sorted(truth - joins),
    }


# The foreign keys under names that say nothing: only their values are left to read.
OPAQUE = {
    ("lineitem", "l_orderkey"): "l_ref_a",
    ("lineitem", "l_partkey"): "l_ref_b",
    ("lineitem", "l_suppkey"): "l_ref_c",
    ("partsupp", "ps_partkey"): "ps_ref_a",
    ("partsupp", "ps_suppkey"): "ps_ref_b",
    ("orders", "o_custkey"): "o_ref_a",
    ("customer", "c_nationkey"): "c_ref_a",
    ("supplier", "s_nationkey"): "s_ref_a",
    ("nation", "n_regionkey"): "n_ref_a",
}


# Each table's own key, and each reference: the parent it names.
_KEYS = {
    "region": "r_regionkey",
    "nation": "n_nationkey",
    "supplier": "s_suppkey",
    "customer": "c_custkey",
    "part": "p_partkey",
    "orders": "o_orderkey",
}
_REFERENCES = {
    ("lineitem", "l_orderkey"): ("orders", "of"),
    ("lineitem", "l_partkey"): ("part", "sold"),
    ("lineitem", "l_suppkey"): ("supplier", "sold_by"),
    ("partsupp", "ps_partkey"): ("part", "offered"),
    ("partsupp", "ps_suppkey"): ("supplier", "offering"),
    ("orders", "o_custkey"): ("customer", "buyer"),
    ("customer", "c_nationkey"): ("nation", "home"),
    ("supplier", "s_nationkey"): ("nation", "home"),
    ("nation", "n_regionkey"): ("region", "in"),
}
_STEMS = {"orders": "order"}

# How warehouses name keys: each is a way the same schema is written.
CONVENTIONS = ("tpch", "id", "seq", "no", "role", "opaque")


def names(convention: str) -> dict[tuple[str, str], str]:
    """(table, TPC-H column) -> its name under `convention` ("tpch": as TPC-H names it,
    a table's letters before each; "id", "seq": every table's own key of one name and a
    reference named after its parent before it; "no": a key named after its table, the
    same in the tables that refer to it; "role": "seq" with a role before the parent's
    name, buyer_customer_seq; "opaque": references named for nothing)."""
    if convention == "tpch":
        return {}
    if convention == "opaque":
        return dict(OPAQUE)
    renamed: dict[tuple[str, str], str] = {}
    for table, column in _KEYS.items():
        stem = _STEMS.get(table, table)
        renamed[(table, column)] = {"id": "id", "seq": "seq", "no": f"{stem}_no"}.get(
            convention, "seq"
        )
    for (table, column), (parent, role) in _REFERENCES.items():
        stem = _STEMS.get(parent, parent)
        renamed[(table, column)] = {
            "id": f"{stem}_id",
            "seq": f"{stem}_seq",
            "no": f"{stem}_no",
            "role": f"{role}_{stem}_seq",
        }[convention]
    return renamed


# Where keys begin: counted from 1, from one seed for every table (an identity seed,
# ids moved from another system), or from a seed of each table's own.
SEEDS = ("none", "common", "per_table")
_SEED = 100_000


def _seeded(db: duckdb.DuckDBPyConnection, renamed: dict, seeds: str, text_keys: bool) -> None:
    """Each table's key, and every reference to it, moved by the table's seed."""
    if seeds == "none":
        return
    kind = "VARCHAR" if text_keys else "BIGINT"
    for n, (table, column) in enumerate(_KEYS.items()):
        seed = _SEED if seeds == "common" else _SEED * (n + 1) + 7 * n
        moved = [(table, column)] + [
            (child, ref) for (child, ref), (parent, _) in _REFERENCES.items() if parent == table
        ]
        for t, c in moved:
            name = renamed.get((t, c), c)
            db.execute(
                f'UPDATE tpch.{t} SET "{name}" = CAST(CAST("{name}" AS BIGINT) + {seed} AS {kind})'
            )


def run(
    *,
    text_keys: bool,
    source: str = "shaped",
    convention: str = "tpch",
    seeds: str = "none",
    line_number: str | None = None,
) -> tuple[dict[str, object], link.LinkResult, list[TableProfile]]:
    """`line_number`: a name for each line's number within its order (1 to 7, repeated
    across orders), as a warehouse may call it by the name of the tables' own keys."""
    db = duckdb.connect()
    if source == "dbgen":
        dbgen(db, text_keys=text_keys)
    else:
        generate(db, text_keys=text_keys)
    renamed = names(convention)
    if line_number:
        renamed[("lineitem", "l_linenumber")] = line_number
    for (table, column), name in renamed.items():
        db.execute(f'ALTER TABLE tpch.{table} RENAME COLUMN {column} TO "{name}"')
    _seeded(db, renamed, seeds, text_keys)
    found = profiles(db)
    result = link.discover(found, {}, querier(db))
    # Scored under TPC-H's names, whatever the columns were called.
    back = {(f"tpch.{t}", n): c for (t, c), n in renamed.items()}
    for r in result.relationships:
        r.pairs = [
            p.model_copy(
                update={
                    "child": back.get((r.child_table, p.child), p.child),
                    "parent": back.get((r.parent_table, p.parent), p.parent),
                }
            )
            for p in r.pairs
        ]
    return score(result), result, found


def subjects(
    *, text_keys: bool, step: int = 37, extension: str = "user_ext", rows: int = 4000
) -> tuple[dict[str, object], link.LinkResult]:
    """A subject's id issued by one table (users, from 20,025,000,000 up, every `step`-th
    number: 1 is issued without gaps), kept 1:1 by an extension of it, and named by two
    tables of events about the subjects (non-unique there): the events refer to the
    users; the extension may stay a shared domain or join 1:1."""
    db = duckdb.connect()
    kind = "VARCHAR" if text_keys else "BIGINT"
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        f"CREATE TABLE tpch.users AS SELECT CAST(20025000000 + i * {step} AS {kind}) AS guid, "
        f"hash(i, 'nm') % 1000 AS score FROM range({rows}) t(i)"
    )
    db.execute(
        f"CREATE TABLE tpch.{extension} AS "
        f"SELECT CAST(20025000000 + i * {step} AS {kind}) AS guid, "
        f"hash(i, 'lv') % 90 AS level FROM range({rows}) t(i)"
    )
    # Events enough beside a large issuer that its sketch keeps some of them: a small day
    # of events beside a huge key is the sketch's own limit, not this one's.
    scale = max(1, rows // 4000)
    for table, events in (("orders", 30000 * min(scale, 10)), ("logins", 20000 * min(scale, 10))):
        db.execute(
            f"CREATE TABLE tpch.{table} AS SELECT i AS row_no, "
            f"CAST(20025000000 + (hash(i, '{table}') % {rows}) * {step} AS {kind}) AS guid, "
            f"hash(i, 'a') % 500 AS amount FROM range({events}) t(i)"
        )
    found = profiles(db)
    result = link.discover(found, {}, querier(db))
    joins = {
        (r.child_table.split(".")[1], r.parent_table.split(".")[1])
        for r in result.relationships
        if r.status == "join"
    }
    truth = {("orders", "users"), ("logins", "users")}
    # Either way round, the extension and its users are one subject's rows: the events
    # naming both by the same guid say so, whatever the extension is called.
    extended = {(extension, "users"), ("users", extension)}
    allowed = truth | extended | {("orders", extension), ("logins", extension)}
    found = (joins & truth) | ({("users", extension)} if joins & extended else set())
    truth |= {("users", extension)}
    return {
        "joins": sorted(joins),
        "precision": len(joins & allowed) / len(joins) if joins else 1.0,
        "recall": len(found) / len(truth),
        "false": sorted(joins - allowed),
        "missed": sorted(truth - found),
    }, result


def code_tables(
    *, text_keys: bool, extension: bool = False
) -> tuple[dict[str, object], link.LinkResult]:
    """Small code tables numbering their rows alike (status and grade 1 to 5, channel and
    month 1 to 12) beside customers and orders that refer to them; with `extension`, a
    customer_detail table 1:1 with the customers, numbered by the same seq."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    kind = "VARCHAR" if text_keys else "BIGINT"

    def k(v: str) -> str:
        return f"CAST({v} AS {kind})"

    for table, n in (("status", 5), ("grade", 5), ("channel", 12), ("month", 12)):
        db.execute(
            f"CREATE TABLE tpch.{table} AS SELECT {k('i')} AS seq, '{table[0]}' || i AS {table}_nm "
            f"FROM range(1, {n + 1}) t(i)"
        )
    db.execute(
        f"CREATE TABLE tpch.customer AS SELECT {k('i')} AS seq, {k('1 + hash(i, 1) % 5')} "
        "AS grade_seq FROM range(1, 1501) t(i)"
    )
    db.execute(
        f"CREATE TABLE tpch.orders AS SELECT {k('i')} AS seq, {k('1 + hash(i, 2) % 1500')} "
        f"AS customer_seq, {k('1 + hash(i, 3) % 5')} AS status_seq, "
        f"{k('1 + hash(i, 4) % 12')} AS channel_seq FROM range(1, 20001) t(i)"
    )
    truth = {
        ("orders", "customer"),
        ("orders", "status"),
        ("orders", "channel"),
        ("customer", "grade"),
    }
    allowed = set(truth)
    if extension:
        db.execute(
            f"CREATE TABLE tpch.customer_detail AS SELECT {k('i')} AS seq, "
            "hash(i, 5) % 90 AS age FROM range(1, 1501) t(i)"
        )
        truth |= {("customer_detail", "customer")}
        allowed |= {("customer_detail", "customer"), ("customer", "customer_detail")}
        # Orders may reach the customer through its detail as well.
        allowed |= {("orders", "customer_detail")}
    result = link.discover(profiles(db), {}, querier(db))
    joins = {
        (r.child_table.split(".")[1], r.parent_table.split(".")[1])
        for r in result.relationships
        if r.status == "join"
    }
    found = joins & truth
    if extension and ("customer", "customer_detail") in joins:
        found |= {("customer_detail", "customer")}
    return {
        "joins": sorted(joins),
        "precision": len(joins & allowed) / len(joins) if joins else 1.0,
        "recall": len(found) / len(truth),
        "false": sorted(joins - allowed),
        "missed": sorted(truth - found),
    }, result


def one_day_of_events(
    *, text_keys: bool, rows: int = 1_200_000, events: int = 300, step: int = 37
) -> tuple[dict[str, object], link.LinkResult]:
    """A day of events (a few hundred logins) naming a subject's id issued by a huge
    table (users, `rows` ids from 20,025,000,000 up, every `step`-th number): the
    events refer to the users, but the users' hash sketch keeps a few hundred of their
    ids, and the day's few hundred rarely are among them."""
    db = duckdb.connect()
    kind = "VARCHAR" if text_keys else "BIGINT"
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        f"CREATE TABLE tpch.users AS SELECT CAST(20025000000 + i * {step} AS {kind}) AS guid, "
        f"hash(i, 'nm') % 1000 AS score FROM range({rows}) t(i)"
    )
    db.execute(
        f"CREATE TABLE tpch.logins AS SELECT i AS row_no, "
        f"CAST(20025000000 + (hash(i, 'logins') % {rows}) * {step} AS {kind}) AS guid, "
        f"hash(i, 'a') % 500 AS amount FROM range({events}) t(i)"
    )
    result = link.discover(profiles(db), {}, querier(db))
    joins = {
        (r.child_table.split(".")[1], r.parent_table.split(".")[1])
        for r in result.relationships
        if r.status == "join"
    }
    truth = {("logins", "users")}
    return {
        "joins": sorted(joins),
        "precision": len(joins & truth) / len(joins) if joins else 1.0,
        "recall": len(joins & truth) / len(truth),
        "false": sorted(joins - truth),
        "missed": sorted(truth - joins),
    }, result
