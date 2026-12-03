"""A suffix most tables end their own key with (customer_no, product_no, order_no) is how
the warehouse names keys, not a name: a reference ending in it names its parent by what
comes before it. a_no of a table referring to a is not b's b_no, whatever values the two
share; customer_no is customer's."""

import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import linkbench
from test_dense_keys import warehouse

from core.analysis import link


def joins(db) -> set[tuple[str, str, str, str]]:
    result = link.discover(linkbench.profiles(db), {}, linkbench.querier(db))
    return {
        (
            r.child_table.split(".")[1],
            r.pairs[0].child,
            r.parent_table.split(".")[1],
            r.pairs[0].parent,
        )
        for r in result.relationships
        if r.status == "join" and len(r.pairs) == 1
    }


@pytest.mark.parametrize("variant", ["bigint", "text", "gapped"])
def test_a_reference_is_not_joined_to_a_table_its_name_does_not_name(variant):
    # c and d refer to a by a_no; b numbers its rows alike, b_no. Only a is theirs.
    found = joins(warehouse("independent", variant, "no"))

    references = {j for j in found if j[0] in ("c", "d") and j[1] == "a_no"}
    assert references == {("c", "a_no", "a", "a_no"), ("d", "a_no", "a", "a_no")}


def shop(db, *, customers: int, products: int, suffix: dict[str, str]) -> None:
    """customer and product numbered alike from 1, orders referring to both by name:
    each key ends in its table's own suffix."""
    db.execute("CREATE SCHEMA tpch")
    c, p, o = (f"{t}_{suffix[t]}" for t in ("customer", "product", "order"))
    db.execute(
        f"CREATE TABLE tpch.customer AS SELECT i + 1 AS {c}, 'c' || i AS customer_nm "
        f"FROM range({customers}) t(i)"
    )
    db.execute(
        f"CREATE TABLE tpch.product AS SELECT i + 1 AS {p}, 'p' || i AS product_nm "
        f"FROM range({products}) t(i)"
    )
    db.execute(
        f"CREATE TABLE tpch.orders AS SELECT i + 1 AS {o}, "
        f"(hash(i, 'c') % {customers} + 1)::BIGINT AS {c}, "
        f"(hash(i, 'p') % {products} + 1)::BIGINT AS {p} FROM range(6000) t(i)"
    )


@pytest.mark.parametrize(
    "suffix",
    [
        {"customer": "no", "product": "no", "order": "no"},
        # A mixed warehouse: half its keys end in one suffix, half in another.
        {"customer": "no", "product": "id", "order": "no"},
        {"customer": "id", "product": "no", "order": "id"},
    ],
    ids=["one suffix", "mixed, customer_no", "mixed, product_no"],
)
@pytest.mark.parametrize("sizes", [(800, 800), (800, 830)], ids=["equal", "3% apart"])
def test_references_named_for_their_parent_by_the_warehouses_suffix_are_joined_to_it(suffix, sizes):
    db = duckdb.connect()
    db.execute("SET threads = 1")
    shop(db, customers=sizes[0], products=sizes[1], suffix=suffix)
    c, p = f"customer_{suffix['customer']}", f"product_{suffix['product']}"

    found = {j for j in joins(db) if j[0] == "orders" and j[1] in (c, p)}

    assert found == {("orders", c, "customer", c), ("orders", p, "product", p)}


def abbreviated(db, tables: list[str], rows: dict[str, int], refs: dict[str, str]) -> None:
    """Tables of short names keyed `<name>_no` (usr_no of usr), and a member table
    referring to some of them by the key's own name; the member keyed by nothing."""
    db.execute("CREATE SCHEMA tpch")
    for t in tables:
        db.execute(
            f"CREATE TABLE tpch.{t} AS SELECT i + 1 AS {t}_no, '{t}' || i AS {t}_nm "
            f"FROM range({rows[t]}) t(i)"
        )
    picks = ", ".join(
        f"(hash(i, '{t}') % {rows[t]} + 1)::BIGINT AS {name}" for name, t in refs.items()
    )
    db.execute(f"CREATE TABLE tpch.mbr AS SELECT {picks} FROM range(5000) t(i)")


@pytest.mark.parametrize("sizes", [(700, 700), (700, 730)], ids=["equal", "4% apart"])
def test_two_tables_sharing_the_suffix_are_enough_to_learn_it_and_a_true_reference_stays(sizes):
    # The fewest tables the suffix can mislead between: a reference to one, and another
    # it would agree with by the suffix alone (usr_no of mbr is not gld's gld_no).
    db = duckdb.connect()
    db.execute("SET threads = 1")
    abbreviated(db, ["usr", "gld"], {"usr": sizes[0], "gld": sizes[1]}, {"usr_no": "usr"})

    found = {j for j in joins(db) if j[0] == "mbr"}

    assert found == {("mbr", "usr_no", "usr", "usr_no")}


def test_a_reference_by_an_abbreviation_of_its_parent_table_is_read_as_naming_it():
    # cust_no of orders is customer's customer_no to a reader. The suffix alone does not
    # say so, nor the prefix (a table's prefix is read only as up to three of its
    # letters, l_orderkey of lineitem); what comes before the suffix, a contraction of
    # the customer table's name, does (link_keys.abbreviated_reference). Joined, and
    # not by the suffix alone: an abbreviation of no table joins nothing.
    db = duckdb.connect()
    db.execute("SET threads = 1")
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.customer AS SELECT i + 1 AS customer_no, 'c' || i AS customer_nm "
        "FROM range(800) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.orders AS SELECT i + 1 AS order_no, "
        "(hash(i, 'c') % 800 + 1)::BIGINT AS cust_no FROM range(6000) t(i)"
    )

    assert {j for j in joins(db) if j[1] == "cust_no"} == {
        ("orders", "cust_no", "customer", "customer_no")
    }
    db.execute("ALTER TABLE tpch.orders RENAME COLUMN cust_no TO vend_no")
    assert not {j for j in joins(db) if j[1] == "vend_no"}


def test_a_table_is_named_by_its_word_in_any_form_read_from_the_letters():
    from core.analysis.link_keys import names_table, same_word

    assert same_word("order", "orders") and same_word("category", "categories")
    assert same_word("address", "addresses") and same_word("member", "members")
    # A digit is no ending, nor is a word of three letters any but itself.
    assert not same_word("t001", "t002") and not same_word("fact0", "fact5")
    assert not same_word("car", "cards") and not same_word("order", "ordinals")
    assert names_table("guild_member", "guild_members") and names_table("member", "guild_members")
