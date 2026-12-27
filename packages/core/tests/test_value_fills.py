"""What tells the values of a code apart where nobody said what they mean: the columns the rows of
each leave empty and never do (analysis/value_fills.py), counted of the data with the profile, kept
by the column, cut to what a person may see, and shown beside the values a question may name."""

import re
from datetime import UTC, datetime

import duckdb
import pytest
import sqlglot
from test_publication_integrity import known
from test_query_semantics import column, snapshot, table
from test_row_values import HILL, WHOLE

from adapters.warehouse.profile import profile_table
from core.analysis.athena import QueryFailed, QueryResult
from core.analysis.interpret import evidence
from core.analysis.profile import (
    MAX_QUERIES_PER_TABLE,
    ColumnProfile,
    PartitionPin,
    ScanMeter,
    TableProfile,
    ValueCount,
    ValueFill,
)
from core.analysis.value_fills import (
    MOST_BYTES,
    MOST_CODES,
    MOST_COLUMNS,
    MOST_VALUES,
    code_columns,
    fills_sql,
    partly_filled,
    with_fills,
)
from core.knowledge.assemble import assemble
from core.knowledge.model import STORED, CodeDomain, ColumnKnowledge, KnowledgeSnapshot, ValueLabel
from core.knowledge.publication import requires_review
from core.knowledge.semantics import FILLS_SHOWN, fills_shown
from core.query import direct, intent, sparql
from core.query.firewall import EVERYTHING, DataScope, visible
from core.sources.catalog import Catalog, Column, Table

SHOWN = "in_rows_of_each_value"


def profiled(name: str, *values: str, of: int = 48, filled: int | None = None, type_="string"):
    """A column of a sample of `of` rows, `filled` of them (all, unless said) with a value of it."""
    n = of if filled is None else filled
    counts = [ValueCount(value=v, count=max(n // max(len(values), 1), 1)) for v in values]
    return ColumnProfile(
        name=name, type=type_, non_null=n, distinct=len(values), values_complete=True, values=counts
    )


def sampled(*columns: ColumnProfile, rows: int = 48, **more) -> TableProfile:
    return TableProfile(
        database="d",
        table="sale",
        status="profiled",
        sample_rows=rows,
        columns=list(columns),
        **more,
    )


# --- which columns are read ---------------------------------------------------------------------


def test_a_code_is_a_column_of_a_few_values_that_are_no_moment_no_object_and_not_one_alone():
    many = [str(i) for i in range(MOST_VALUES + 1)]
    pin = PartitionPin(values={"day": "2026-01-02"}, partition_count=2, first={}, last={})
    found = sampled(
        profiled("way", "R", "T"),
        profiled("most", *many[:MOST_VALUES]),
        profiled("more", *many),
        profiled("one", "x"),
        profiled("none"),
        profiled("made", "2026-01-01", "2026-01-02", type_="date"),
        profiled("at", "2026-01-01 00:00:00", "2026-01-02 00:00:00", type_="timestamp(3)"),
        profiled("said", '{"a": 1}', "plain"),
        profiled("listed", " [1]", "plain"),
        profiled("day", "2026-01-01", "2026-01-02"),
        profiled("cut", "a", "b").model_copy(update={"values_complete": False}),
        partition=pin,
    )
    assert code_columns(found) == ["way", "most"]
    # A value only the whole partition showed is one of the code's too.
    seen = profiled("one", "x").model_copy(update={"rare": [ValueCount(value="y", count=3)]})
    assert code_columns(sampled(seen)) == ["one"]
    assert (
        len(code_columns(sampled(*(profiled(f"c{i}", "a", "b") for i in range(40))))) == MOST_CODES
    )


def test_a_partly_filled_column_holds_a_value_in_some_rows_and_not_in_all():
    pin = PartitionPin(values={"day": "2026-01-02"}, partition_count=2, first={}, last={})
    found = sampled(
        profiled("way", "R", "T"),
        profiled("hall", "h1", filled=33),
        profiled("never", filled=0),
        profiled("always", "x"),
        profiled("almost", "x", filled=47),
        profiled("day", "x", filled=3),
        partition=pin,
    )
    assert partly_filled(found, ["way"]) == ["hall", "almost"]
    many = sampled(*(profiled(f"c{i}", "a", filled=9) for i in range(MOST_COLUMNS + 5)))
    assert len(partly_filled(many, [])) == MOST_COLUMNS


def test_no_more_is_read_for_it_than_is_worth_the_scan():
    hall, note, memo = (profiled(n, "x", filled=9) for n in ("hall", "note", "memo"))
    way = profiled("way", "R", "T")

    def read(**more) -> list[str]:
        return partly_filled(sampled(way, hall, note, memo, **more), ["way"])

    # A format that keeps its columns apart: the smallest of them first, in the table's order.
    sizes = {"way": 10, "hall": MOST_BYTES // 2, "note": MOST_BYTES, "memo": 5}
    assert read(column_bytes=sizes) == ["hall", "memo"]
    assert read(column_bytes={**sizes, "way": MOST_BYTES}) == []
    assert read(column_bytes={"way": 1}) == ["hall", "note", "memo"]
    # The code it is counted by is read once: a code partly filled itself costs no more.
    assert partly_filled(sampled(hall, column_bytes={"hall": MOST_BYTES}), ["hall"]) == ["hall"]
    # One read whole for any of them: every partition's bytes, or none of it.
    assert read(partition_bytes=MOST_BYTES) == ["hall", "note", "memo"]
    assert read(partition_bytes=MOST_BYTES + 1) == []


# --- what is counted ----------------------------------------------------------------------------


def on_duck(sql: str) -> str:
    """The query as DuckDB runs it: a map's entries as rows."""
    made = sqlglot.transpile(sql, read="trino", write="duckdb")[0]
    rows = r"LATERAL (SELECT UNNEST(\1) AS k, UNNEST(\2) AS v) AS m"
    made, n = re.subn(r"UNNEST\(MAP\((\[.*?\]), (\[.*?\])\)\) AS m\(k, v\)", rows, made)
    assert n == 1, made
    return made


# 33 sales in a hall and 15 online, which have none: an empty text is no value either. The names
# are those the query gives its own, and `v` says nothing of them.
SALES = [("R", "x" if i % 2 else "y", "h1", "n" if i % 4 == 0 else None) for i in range(33)] + [
    ("T", "x" if i % 2 else "y", "" if i % 2 else None, "n" if i % 4 == 0 else None)
    for i in range(15)
]
SALE = Table(
    database="d",
    name="sale",
    columns=[Column(name=n, type="string") for n in ("k", "v", "c0", "n")],
)


@pytest.fixture
def warehouse():
    con = duckdb.connect()
    con.execute("CREATE SCHEMA d; CREATE TABLE d.sale (k TEXT, v TEXT, c0 TEXT, n TEXT)")
    con.executemany("INSERT INTO d.sale VALUES (?, ?, ?, ?)", SALES)
    yield con
    con.close()


def answered(con, sql: str) -> list[list[str | None]]:
    rows = con.execute(on_duck(sql)).fetchall()
    return [[None if v is None else str(v) for v in row] for row in rows]


def test_the_rows_of_each_value_are_counted_with_those_that_hold_each_column(warehouse):
    sql = fills_sql(SALE, "", ["k", "v"], ["c0", "n", "k"])
    sqlglot.parse_one(sql, dialect="trino")
    assert sql.count('FROM "d"."sale"') == 1
    assert sorted(answered(warehouse, sql)) == [
        ["k", "R", "33", "33,9,33"],
        ["k", "T", "15", "0,4,15"],
        ["v", "x", "23", "16,0,23"],
        ["v", "y", "25", "17,13,25"],
    ]
    # Of the rows of its partition alone.
    some = fills_sql(SALE, " WHERE \"v\" = 'x'", ["k"], ["c0"])
    assert sorted(answered(warehouse, some)) == [["k", "R", "16", "16"], ["k", "T", "7", "0"]]


def test_a_row_with_no_value_of_a_code_or_no_short_one_is_of_none_of_its_values(warehouse):
    left = [(None, "x", "h1", None), ("", "x", "h1", None), ("a" * 101, "x", "h1", None)]
    warehouse.executemany("INSERT INTO d.sale VALUES (?, ?, ?, ?)", left)
    rows = sorted(answered(warehouse, fills_sql(SALE, "", ["k", "v"], ["c0"])))
    assert [row[:3] for row in rows[:2]] == [["k", "R", "33"], ["k", "T", "15"]]
    assert [row[1:] for row in rows[2:]] == [["x", "26", "19"], ["y", "25", "17"]]


def test_a_code_of_many_values_in_the_partition_comes_back_with_none(warehouse):
    warehouse.execute("INSERT INTO d.sale SELECT 'R', 'z' || i, 'h1', NULL FROM range(11) t(i)")
    # `v` holds thirteen now, whatever the sample showed of it.
    sql = fills_sql(SALE, "", ["k", "v"], ["c0"])
    assert {code for code, *_ in answered(warehouse, sql)} == {"k"}


# --- what is told of it -------------------------------------------------------------------------


def told(*rows: tuple[str, int, str], columns: str = "hall") -> dict[str, tuple[str, str]]:
    """What is told of a code by the rows of its values and how many hold each column: by value,
    those always empty and those never."""
    found = with_fills(
        sampled(profiled("way", "R", "T")),
        columns.split(),
        [["way", value, str(n), held] for value, n, held in rows],
    )
    [way] = found.columns
    return {
        v: (" ".join(f.always_empty), " ".join(f.never_empty)) for v, f in way.value_fills.items()
    }


def test_a_value_is_told_by_what_its_rows_always_leave_empty_and_never_do():
    assert told(("R", 33, "33"), ("T", 15, "0")) == {"R": ("", "hall"), "T": ("hall", "")}
    # Each column by itself, in the table's order, the values of the most rows first.
    both = told(("T", 15, "0,15,7"), ("R", 33, "33,0,9"), columns="hall link note")
    assert both == {"R": ("link", "hall"), "T": ("hall", "link")}
    assert list(both) == ["R", "T"]
    assert list(told(("b", 20, "20"), ("a", 20, "0"))) == ["a", "b"]
    assert list(told(("a", 15, "0"), ("b", 33, "33"))) == ["b", "a"]


@pytest.mark.parametrize(
    ("rows", "why"),
    [
        ((("R", 33, "33"), ("T", 15, "1")), "one of its rows holds it"),
        ((("R", 33, "20"), ("T", 15, "0")), "no value's rows do hold it"),
        ((("R", 33, "33"), ("T", 15, "15")), "every row does"),
        ((("R", 33, "0"), ("T", 15, "0")), "no row does"),
        ((("R", 400, "8"), ("T", 15, "0")), "it is empty anyway"),
        ((("R", 400, "400"), ("T", 4, "0")), "four rows say nothing"),
        ((("R", 400, "160"), ("S", 3, "3"), ("T", 30, "0")), "nor do three that hold it"),
        ((("R", 2_000, "0"), ("T", 5, "5")), "five rows in two thousand may be by chance"),
    ],
)
def test_a_column_the_values_do_not_differ_in_is_not_told(rows, why):
    assert told(*rows) == {}, why


def test_a_few_rows_left_out_by_mistake_do_not_make_a_column_another_values():
    # 97 of a hundred: the column is theirs, and they do leave it empty at times.
    assert told(("R", 100, "97"), ("T", 15, "0")) == {"T": ("hall", "")}
    assert told(("R", 100, "94"), ("T", 15, "0")) == {}
    # Nor is one that may be by chance said of the value it is of.
    assert told(("R", 300, "300"), ("S", 6, "6"), ("T", 15, "0")) == {
        "R": ("", "hall"),
        "T": ("hall", ""),
    }


def test_a_code_is_not_told_by_itself_and_others_are_left_as_they_were():
    way, other = profiled("way", "R", "T"), profiled("other", "a", "b", filled=33)
    rows = [["way", "R", "33", "33,33"], ["way", "T", "15", "15,0"], ["gone", "R", "33", "0,0"]]
    found = with_fills(sampled(way, other), ["way", "other"], [*rows, ["way", None, "30", "0,0"]])
    assert [c.name for c in found.columns if c.value_fills] == ["way"]
    assert found.columns[0].value_fills == {
        "R": ValueFill(never_empty=["other"]),
        "T": ValueFill(always_empty=["other"]),
    }
    assert found.columns[1] == other


# --- read with the profile ----------------------------------------------------------------------

OF_FILLS = "of_code"


def profile_of(con, *, refuse: bool = False, table: Table = SALE):
    """The table profiled as an analysis does, on DuckDB, and the queries it asked."""
    asked: list[str] = []
    scanned: list[int] = []

    def query(_session, _target, sql, **_):
        asked.append(sql)
        if refuse and OF_FILLS in sql:
            raise QueryFailed("the engine is busy", scanned_bytes=70)
        code = sql.replace("md5(to_utf8(v))", "md5(v)")
        code = code.replace("\x00rows", "___rows___")
        code = code if "UNNEST" not in code else on_duck(code)
        cursor = con.execute(code)
        rows = [[None if v is None else str(v) for v in row] for row in cursor.fetchall()]
        rows = [["\x00rows" if v == "___rows___" else v for v in row] for row in rows]
        return QueryResult([c[0] for c in cursor.description], rows, 7)

    found = profile_table(None, None, table, ScanMeter(consume=scanned.append), query=query)
    assert sum(scanned) == found.scanned_bytes and len(asked) == found.queries
    return found, asked


HALLS = SALE.model_copy(
    update={"name": "halls", "columns": [Column(name=n, type="string") for n in ("way", "hall")]}
)


@pytest.fixture
def halls(warehouse):
    warehouse.execute("CREATE TABLE d.halls AS SELECT k AS way, c0 AS hall FROM d.sale")
    return warehouse


def test_an_analysis_reads_it_once_a_table_and_says_no_less_where_it_cannot(halls):
    found, asked = profile_of(halls, table=HALLS)
    assert sum(OF_FILLS in sql for sql in asked) == 1
    [way, hall] = found.columns
    assert way.value_fills == {
        "R": ValueFill(never_empty=["hall"]),
        "T": ValueFill(always_empty=["hall"]),
    }
    assert hall.value_fills == {} and found.status == "profiled"
    # Refused, the rest of the profile stands; what it scanned is counted all the same.
    without, asked = profile_of(halls, refuse=True, table=HALLS)
    assert sum(OF_FILLS in sql for sql in asked) == 1
    assert without.status == "profiled" and without.scanned_bytes == found.scanned_bytes + 63
    assert [c.model_copy(update={"value_fills": {}}) for c in found.columns] == without.columns


def test_a_table_with_no_code_or_no_column_partly_filled_is_not_asked(halls):
    halls.execute("CREATE TABLE d.full_ AS SELECT way, 'h' AS hall FROM d.halls")
    halls.execute("CREATE TABLE d.plain AS SELECT 'x' AS way, hall FROM d.halls")
    for name in ("full_", "plain"):
        _, asked = profile_of(halls, table=HALLS.model_copy(update={"name": name}))
        assert not any(OF_FILLS in sql for sql in asked)


def test_a_table_past_its_queries_is_not_asked_one_more(halls, monkeypatch):
    import adapters.warehouse.profile as reader

    monkeypatch.setattr(reader, "MAX_QUERIES_PER_TABLE", 2)
    found, asked = profile_of(halls, table=HALLS)
    assert MAX_QUERIES_PER_TABLE > 2 and len(asked) == 2 and not found.columns[0].value_fills


def test_the_model_that_reads_a_table_is_told_no_more_than_before(halls):
    found, _ = profile_of(halls, table=HALLS)
    bare = [c.model_copy(update={"value_fills": {}}) for c in found.columns]
    before = found.model_copy(update={"columns": bare})
    assert evidence(HALLS, found, [], {}) == evidence(HALLS, before, [], {})


# --- kept by the knowledge ----------------------------------------------------------------------

FILLS = {
    "R": ValueFill(never_empty=["hall", "clerk"]),
    "T": ValueFill(always_empty=["hall", "clerk"], never_empty=["link"]),
}


def test_the_column_keeps_it_and_one_from_before_is_written_as_it_was(halls):
    found, _ = profile_of(halls, table=HALLS)

    def of(profiles):
        return assemble(
            project_id="p",
            version=1,
            source_id="s",
            run_id="r",
            catalog=Catalog(captured_at=datetime.now(UTC), databases=["d"], tables=[HALLS]),
            profiles=profiles,
            relationships=[],
            interpretations={},
        )

    read = {c.name: c.value_fills for t in of({"d.halls": found}).tables for c in t.columns}
    assert read == {"way": found.columns[0].value_fills, "hall": {}}
    assert {str(c.value_fills) for t in of({}).tables for c in t.columns} == {"{}"}
    for bare in (found.columns[1], *of({}).tables[0].columns):
        assert "value_fills" not in bare.model_dump()
    kept = of({"d.halls": found})
    again = KnowledgeSnapshot.model_validate_json(kept.model_dump_json(), context=STORED)
    assert again.tables[0].columns[0].value_fills == found.columns[0].value_fills


def test_counts_that_move_wait_for_no_reviewer():
    before = known()
    [sales] = before.tables

    def of(**measured):
        one = ColumnKnowledge(name="way", type="string", **measured)
        return before.model_copy(update={"tables": [sales.model_copy(update={"columns": [one]})]})

    assert not requires_review(of(), of(value_fills=FILLS))
    assert requires_review(of(), of(value_fills=FILLS, label="Way"))


# --- cut to what a person may see ---------------------------------------------------------------


def _sale(**more) -> KnowledgeSnapshot:
    """Sales by way, of which nobody said what R and T are."""
    way = column("way", "string", "code", values=["R", "T"], **{"value_fills": FILLS, **more})
    others = [
        column("id", "string", "identifier"),
        column("hall", "string", "dimension"),
        column("clerk", "string", "attribute"),
        column("link", "string", "attribute"),
        column("batch", "string", "other"),
    ]
    return snapshot([table("d.sale", [way, *others], key_columns=["id"], key_verified=True)])


def _way(seen: KnowledgeSnapshot, name: str = "way") -> ColumnKnowledge:
    return next(c for t in seen.tables for c in t.columns if c.name == name)


def test_a_column_kept_from_a_person_is_not_named_by_what_it_is_empty_in():
    def without(*names: str) -> dict[str, ValueFill]:
        denied = frozenset(f"d.sale.{n}" for n in names)
        return _way(visible(_sale(), DataScope(denied_columns=denied))).value_fills

    assert without("hall") == {
        "R": ValueFill(never_empty=["clerk"]),
        "T": ValueFill(always_empty=["clerk"], never_empty=["link"]),
    }
    # A value there is nothing left to say of is not said.
    assert without("hall", "clerk") == {"T": ValueFill(never_empty=["link"])}
    assert without("hall", "clerk", "link") == {} and without("id") == FILLS
    assert _way(visible(_sale(), EVERYTHING)).value_fills == FILLS


def test_a_person_kept_to_some_rows_is_not_told_what_the_others_leave_empty():
    fills = {"value_fills": {"1": ValueFill(always_empty=["note"])}}
    tables = [
        t.model_copy(update={"columns": [c.model_copy(update=fills) for c in t.columns]})
        for t in WHOLE.tables
    ]
    whole = WHOLE.model_copy(update={"tables": tables})
    seen = {(t.id, c.name): c.value_fills for t in visible(whole, HILL).tables for c in t.columns}
    assert seen["d.sale", "note"] == {} and seen["d.sale", "shop_id"] == {}
    assert seen["d.product", "name"]  # A table no rule reaches is read whole.


# --- shown with the values a question may name --------------------------------------------------


def _of(known: KnowledgeSnapshot, name: str = "way") -> dict:
    [of] = known.tables
    return fills_shown(known, of, _way(known, name))


BOTH = {
    "R": {"never_empty": ["hall", "clerk"]},
    "T": {"never_empty": ["link"], "always_empty": ["hall", "clerk"]},
}


def test_a_code_nobody_explained_is_shown_with_what_tells_its_values_apart():
    assert _of(_sale()) == {SHOWN: BOTH}
    # One of them explained leaves the other to be told.
    assert _of(_sale(value_labels={"R": ValueLabel(meaning="in a hall")})) == {SHOWN: BOTH}
    named = CodeDomain(
        id="ways", table="d.way", code_column="c", label_column="n", values={"R": "h"}
    )
    asked = _sale(code_domain="ways")
    assert _of(asked.model_copy(update={"code_domains": [named]})) == {SHOWN: BOTH}
    assert _of(_sale(value_fills={})) == {}


def test_one_whose_every_value_is_explained_is_shown_as_before():
    labels = {v: ValueLabel(meaning=v) for v in ("R", "T")}
    assert _of(_sale(value_labels=labels)) == {}
    named = CodeDomain(
        id="ways", table="d.way", code_column="c", label_column="n", values={"R": "h"}
    )
    asked = _sale(code_domain="ways", value_labels={"T": ValueLabel(meaning="online")})
    assert _of(asked.model_copy(update={"code_domains": [named]})) == {}


@pytest.mark.parametrize("role", ["identifier", "time", "measure", "other"])
def test_what_is_no_category_is_not_told_by_it(role):
    known = _sale()
    ways = [_way(known).model_copy(update={"role": role}), *known.tables[0].columns[1:]]
    of = known.tables[0].model_copy(update={"columns": ways})
    assert fills_shown(known, of, ways[0]) == {}


def test_a_column_no_question_reads_is_not_named_and_no_more_than_a_few_are():
    many = [f"c{i}" for i in range(FILLS_SHOWN + 3)]
    fills = {
        "R": ValueFill(always_empty=["batch"]),
        "T": ValueFill(always_empty=["batch", *many], never_empty=["hall"]),
    }
    few = many[:FILLS_SHOWN]
    assert _of(_sale(value_fills=fills)) == {
        SHOWN: {"T": {"never_empty": ["hall"], "always_empty": few}}
    }
    assert _of(_sale(value_fills={"R": fills["R"]})) == {}


def test_every_path_is_shown_it_beside_the_values():
    known = _sale()

    def way(catalog: dict, key: str, name: str) -> dict:
        [of] = catalog["tables"]
        return next(c for c in of["columns"] if c[key] == name)

    assert way(intent.catalog(known), "name", "way")[SHOWN] == BOTH
    assert way(direct.catalog(known), "name", "way")[SHOWN] == BOTH
    # The one that writes by properties is told of them as it names them.
    written = sparql.vocabulary(known)
    [of] = written["tables"]
    [told] = [c for c in of["columns"] if SHOWN in c]
    named = {c["property"] for c in of["columns"]}
    assert set(told[SHOWN]["T"]["always_empty"]) <= named
    assert [p.rsplit("way", 1)[-1] for p in (told["property"],)] == [""]
    # Knowledge from before is shown as it was.
    for catalog in (intent.catalog, direct.catalog, sparql.vocabulary):
        assert SHOWN not in str(catalog(_sale(value_fills={})))


def test_a_table_shown_by_its_keys_alone_tells_it_only_with_the_values():
    from core.query.prompt_knowledge import detail
    from core.query.seeds import Seeds

    def shown(question: str, *seeds: str) -> list[ColumnKnowledge]:
        found = Seeds(columns=frozenset(seeds))
        seen = detail(_sale(), {"d.sale"}, question, compact=True, whole={"d.other"}, seeds=found)
        return [c for c in seen.tables[0].columns if c.name == "way"]

    [asked] = shown("sales by way")
    assert asked.values == ["R", "T"] and asked.value_fills == FILLS
    # Kept for another reason than its words, it is a name and a type.
    [kept] = shown("sales by hall", "d.sale.way")
    assert kept.values == [] and kept.value_fills == {}
    assert shown("sales by hall") == []
