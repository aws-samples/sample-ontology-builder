"""Times of day written in a condition (definition table cond.moment): a TIMESTAMP, or a text that
writes a time, is compared as the moments the two say, never as text.

The world is a night's watch: the meteors that were seen, each with the time it was seen at, held
in each of the ways a column holds one. What the engine reads in a text or a literal, and which
rows each condition keeps, was asked of Trino 478 on 2026-12-28 (literal VALUES, no table) and is
written here with the answers; the tests' executor is held to them, and the interpreter too."""

import re
import sys
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pytest
from sqlglot import exp

from core.query.key_days import as_period
from core.query.plan.errors import ResolveError, Unsupported
from core.query.refusals import SAID
from core.query.spec import Condition, ConditionTree, Dimension, Measure, QuerySpec
from core.sqltree import compact_instant, iso_instant

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from test_query_semantics import column, compiled, every_bucket, run, snapshot, table
from trino_duckdb import to_duckdb

# A text, the time Trino makes of it with its T and its Z taken out (TRY_CAST AS TIMESTAMP(3), what
# these conditions read before), and the time it is read as. It makes a day's midnight of a day
# with something after it, leaves out the zone a time says, and rounds the last moment of a day up
# to the next. DuckDB makes other times of a few (a trailing blank, an hour 24, two blanks): none of
# the texts whose reading is written here.
ISO = [
    ("2026-07-31T04:58:44.921Z", "2026-07-31 04:58:44.921", "2026-07-31 04:58:44.921"),
    ("2026-07-31 04:58:44", "2026-07-31 04:58:44", "2026-07-31 04:58:44"),
    ("2026-07-31T04:58", "2026-07-31 04:58:00", "2026-07-31 04:58:00"),
    ("2026-07-31 04:58Z", "2026-07-31 04:58:00", "2026-07-31 04:58:00"),
    ("  2026-07-31 04:58:44 ", "2026-07-31 04:58:44", "2026-07-31 04:58:44"),
    ("2026-07-31T23:59:59.9999999", "2026-08-01 00:00:00", "2026-07-31 23:59:59.999999"),
    ("0001-01-01 00:00:00", "0001-01-01 00:00:00", "0001-01-01 00:00:00"),
    ("2026-07-31", "2026-07-31 00:00:00", None),
    ("2026-07-31 ", "2026-07-31 00:00:00", None),
    ("2026-07-31T", "2026-07-31 00:00:00", None),
    ("2026-07-31Z", "2026-07-31 00:00:00", None),
    ("2026-07-31 +09:00", "2026-07-31 00:00:00", None),
    ("2026-07-31T04:58:44+09:00", "2026-07-31 04:58:44", None),
    ("2026-07-31 04:58:44 +09:00", "2026-07-31 04:58:44", None),
    ("2026-07-31 04:58:44 UTC", None, None),
    ("2026-07-31T04:58:44Asia/Seoul", "2026-07-31 04:58:44", None),
    ("2026-07-31T24:00:00", None, None),
    ("2026-07-31 4:58", "2026-07-31 04:58:00", None),
    ("2026-07-31 04", None, None),
    ("2026-7-31 04:58:44", "2026-07-31 04:58:44", None),
    ("2026-07-31 04:58:60", None, None),
    ("2026-02-30 04:58:44", None, None),
    ("2026-07-31  04:58:44", None, None),
    ("2026-07-31 04:58:44 Z", "2026-07-31 04:58:44", None),
    ("+2026-07-31 04:58:44", "2026-07-31 04:58:44", None),
    ("12026-07-31 04:58:44", "+12026-07-31 04:58:44", None),
    ("20260731045844", None, None),
    ("n/a", None, None),
    ("", None, None),
]
# The same of a text without marks (TRY(date_parse(…, '%Y%m%d%H%i%s'))).
COMPACT = [
    ("20260731045844", "2026-07-31 04:58:44", "2026-07-31 04:58:44"),
    (" 20260731045844 ", None, "2026-07-31 04:58:44"),
    ("20260731235959", "2026-07-31 23:59:59", "2026-07-31 23:59:59"),
    ("20260731", None, None),
    ("202607310458", None, None),
    ("20260731240000", None, None),
    ("20260731046000", None, None),
    ("20260230045844", None, None),
    ("20260731045844Z", None, None),
    ("20260731T045844", None, None),
    ("2026-07-31 04:58:44", None, None),
    ("n/a", None, None),
    ("", None, None),
]


@pytest.mark.parametrize(("read", "texts"), [(iso_instant, ISO), (compact_instant, COMPACT)])
def test_a_text_is_read_as_the_time_it_writes_and_else_as_none(read, texts):
    db = duckdb.connect()
    db.execute("CREATE TABLE written (n INTEGER, t VARCHAR)")
    db.executemany("INSERT INTO written VALUES (?, ?)", [(n, t) for n, (t, *_) in enumerate(texts)])
    of = read(exp.column("t")).sql("trino")
    found = db.execute(to_duckdb(f"SELECT {of} FROM written ORDER BY n")).fetchall()
    assert [None if v is None else str(v)[:26].rstrip("0").rstrip(".:") for (v,) in found] == [
        None if t is None else t.rstrip("0").rstrip(".:") for *_, t in texts
    ]


# --- Which rows a condition keeps ---------------------------------------------------------------

SEEN = {
    "a": "2026-07-30 23:59:59",
    "b": "2026-07-31 00:00:00",
    "c": "2026-07-31 09:00:00",
    "d": "2026-07-31 09:00:00.500",
    "e": "2026-07-31 18:00:00",
    "f": "2026-07-31 23:59:59.999",
    "g": "2026-08-01 00:00:00",
    "h": "2026-07-31",  # a day alone
    "i": "n/a",
    "j": None,
}


def _bare(text: str) -> str:
    return re.sub(r"[-: ]", "", text[:19])


# How each column holds a time: its type, a value it was seen to hold, and a row's. (Without marks
# there is no part of a second: no row `d`; a TIMESTAMP holds no text: neither `h` nor `i`.)
HELD = {
    "timestamp": ("timestamp", None, datetime.fromisoformat),
    "timestamp with time zone": (
        "timestamp with time zone",
        None,
        lambda t: datetime.fromisoformat(t).replace(tzinfo=UTC),
    ),
    "iso": ("string", "2026-07-30 04:58:44", str),
    "iso_z": (
        "string",
        "2026-07-30T04:58:44.921Z",
        lambda t: f"{t.replace(' ', 'T')}Z" if ":" in t else t,
    ),
    "compact": ("string", "20260730045844", lambda t: t if t == "n/a" else _bare(t)),
}
NOT_HELD = {"timestamp": "hi", "timestamp with time zone": "hi", "compact": "d"}
NINE, SIX = "2026-07-31 09:00:00", "2026-07-31 18:00:00"
# A condition, the rows it keeps of those above, and `h` where whole days are asked of texts.
KEPT = [
    (">=", NINE, "cdefg"),
    (">=", "2026-07-31T09:00:00", "cdefg"),
    (">=", "2026-07-31T09:00:00Z", "cdefg"),
    (">=", "20260731090000", "cdefg"),
    (">", NINE, "defg"),
    (">", "2026-07-31 09:00:00.25", "defg"),
    ("<", "2026-07-31 09:00", "ab"),
    ("<=", NINE, "abc"),
    ("=", NINE, "c"),
    ("!=", NINE, "abdefghij"),
    ("in", [NINE, "2026-07-31T18:00:00"], "ce"),
    ("not in", [NINE, "2026-07-31T18:00:00"], "abdfghij"),
    ("between", [NINE, SIX], "cde"),
    ("between", ["2026-07-31", NINE], "bc"),
    ("between", ["20260731", NINE], "bc"),
    ("between", [NINE, "2026-07-31"], "cdef"),
    ("between", ["2026-07-30 23:59:59", "20260731"], "abcdef"),
    ("between", ["20260731", "2026-07-31T23:59:59.999"], "bcdefh"),
    ("between", ["2026-07-31 00:00:00", "2026-07-31"], "bcdefh"),
    ("between", ["20260731", "20260731"], "bcdefh"),
    ("between", ["2026-07-30 23:59:59", "2026-07-31 24:00"], "abcdefg"),
    ("<", "2026-07-31 24:00:00", "abcdefh"),
    ("<=", "2026-07-31 23:59:59.999999", "abcdefh"),
    ("<=", "2026-07-31T23:59:59.9999999", "abcdefh"),
    (">=", "2026-07-31 00:00", "bcdefgh"),
    ("between", ["2026-07-31 00:00:00", "2026-07-31T23:59:59.999"], "bcdefh"),
    ("<=", "20260731", "abcdefh"),
    (">", "2026-07-30", "bcdefgh"),
    ("!=", "2026-07-31", "agij"),
    ("not in", ["2026-07-30", "2026-08-01"], "bcdefhij"),
]


def watch(held: str, *, seen: tuple[str, ...] | None = None, **extra):
    kind, value, _ = HELD[held]
    values = list(seen if seen is not None else (value,) if value else ())
    return table(
        "sky.meteors",
        [
            column("meteor_id", "string", "identifier"),
            column("seen_at", kind, "time", values=values),
            column("trail", "string", "code"),
            *extra.pop("more", []),
        ],
        key_columns=["meteor_id"],
        key_verified=True,
        **extra,
    )


def rows_of(held: str) -> dict[str, list[tuple]]:
    write = HELD[held][2]
    at = {k: t for k, t in SEEN.items() if k not in NOT_HELD.get(held, "")}
    return {"sky.meteors": [(k, None if t is None else write(t), "long") for k, t in at.items()]}


def seen(op: str, value, name: str = "seen_at") -> Condition:
    return Condition(table="sky.meteors", column=name, op=op, value=value)


COUNT = Measure(table="sky.meteors", aggregation="count", label="n")


def listed(*filters) -> QuerySpec:
    """Each meteor the conditions keep, counted once."""
    each = Dimension(table="sky.meteors", column="meteor_id", label="meteor")
    return QuerySpec(answerable=True, measures=[COUNT], dimensions=[each], filters=list(filters))


def kept(held: str, *filters) -> str:
    found = run(snapshot([watch(held)]), listed(*filters), rows_of(held))
    assert all(n == 1 for _, n in found)
    return "".join(sorted(letter for letter, _ in found))


@pytest.mark.parametrize("held", HELD)
def test_a_condition_keeps_the_rows_whose_moments_it_holds(held):
    """The rows Trino 478 keeps, one by one: whatever a column writes its times as, and whatever
    the condition does. A text of a day alone (h) and one of no time (i) are rows of no value (j):
    a complement keeps them and nothing else does, but a range of whole days a day of its own."""
    absent = NOT_HELD.get(held, "")
    for op, value, letters in KEPT:
        want = "".join(k for k in letters if k not in absent)
        assert kept(held, seen(op, value)) == want, (op, value)
        out = differ(snapshot([watch(held)]), listed(seen(op, value)), rows_of(held))
        assert out.kind == "match", (op, value, out.detail)


def test_each_kind_of_end_is_of_the_row_wherever_the_condition_stands():
    """In a tree, in a figure's own conditions, and in a tree's complement."""
    either = ConditionTree(any_of=[seen("<", NINE), seen("=", SIX)])
    neither = ConditionTree(none_of=[seen("<", NINE), seen("=", SIX)])
    for held in HELD:
        absent = NOT_HELD.get(held, "")
        assert kept(held, either) == "abe"
        assert kept(held, neither) == "".join(k for k in "cdfghij" if k not in absent), held
        own = COUNT.model_copy(update={"filters": [seen(">=", SIX)]})
        counted = QuerySpec(answerable=True, measures=[own])
        assert run(snapshot([watch(held)]), counted, rows_of(held)) == [(3,)]


def test_the_rows_a_complement_keeps_for_want_of_a_value_are_said():
    """A text that writes no day is of none of those a condition leaves out: kept, as a row of no
    value is, and said to be."""
    for held in HELD:
        for op, value in [("!=", "2026-07-31"), ("!=", NINE), ("not in", [NINE, SIX])]:
            notes = compiled(snapshot([watch(held)]), listed(seen(op, value))).notes
            assert [n.code for n in notes if n.code == "filter.null_kept"], (held, op, value)


# --- What is written, and what the engine is given ----------------------------------------------


@pytest.mark.parametrize(
    ("value", "literal"),
    [
        (NINE, f"CAST('{NINE}' AS TIMESTAMP)"),
        ("2026-07-31 09:00", "CAST('2026-07-31 09:00' AS TIMESTAMP)"),
        ("2026-07-31 09:00:00.921", "CAST('2026-07-31 09:00:00.921' AS TIMESTAMP)"),
        # Trino casts none of these (INVALID_CAST_ARGUMENT), but the one with a blank and a Z.
        ("2026-07-31T09:00:00", f"CAST('{NINE}' AS TIMESTAMP)"),
        ("2026-07-31T09:00", f"CAST('{NINE}' AS TIMESTAMP)"),
        ("2026-07-31T09:00:00Z", f"CAST('{NINE}' AS TIMESTAMP)"),
        ("2026-07-31 09:00:00+00:00", f"CAST('{NINE}' AS TIMESTAMP)"),
        ("2026-07-31 24:00:00", "CAST('2026-08-01 00:00:00' AS TIMESTAMP)"),
        # As a TIMESTAMP of milliseconds, the engine's own, 2026-08-01 00:00:00.
        (
            "2026-07-31 23:59:59.999999",
            "CAST('2026-07-31 23:59:59.999999' AS TIMESTAMP(6))",
        ),
        (
            "2026-07-31T23:59:59.9999999",
            "CAST('2026-07-31 23:59:59.999999' AS TIMESTAMP(6))",
        ),
    ],
)
def test_a_time_is_a_literal_the_engine_reads_as_it_is_meant(value, literal):
    sql = compiled(snapshot([watch("timestamp")]), listed(seen(">=", value))).sql
    assert f'"seen_at" >= {literal}' in " ".join(sql.split())


def test_a_time_that_says_its_zone_is_one_of_that_zone_to_a_column_that_says_its_own():
    """Whatever zone the engine's session is of. One that says none is the session's, UTC."""
    known = snapshot([watch("timestamp with time zone")])
    for value, literal in [
        (NINE, f"CAST('{NINE}' AS TIMESTAMP)"),
        ("2026-07-31T09:00:00Z", f"CAST('{NINE} UTC' AS TIMESTAMP WITH TIME ZONE)"),
        ("2026-07-31T18:00:00+09:00", f"CAST('{NINE} UTC' AS TIMESTAMP WITH TIME ZONE)"),
        (
            "2026-07-31T18:00:00.2500009+09:00",
            f"CAST('{NINE}.250000 UTC' AS TIMESTAMP(6) WITH TIME ZONE)",
        ),
    ]:
        sql = compiled(known, listed(seen(">=", value))).sql
        assert f'"seen_at" >= {literal}' in " ".join(sql.split()), value


def test_a_day_s_condition_is_written_as_it_was():
    """Of days alone, by a column of a time's own type or of days: the same text as ever."""
    kinds = {
        "date": watch("iso", more=[column("on_day", "date", "time")]),
        "timestamp": watch("iso", more=[column("on_day", "timestamp", "time")]),
        "text": watch("iso", more=[column("on_day", "string", "time", values=["2026-07-30"])]),
        "bare": watch("iso", more=[column("on_day", "string", "time", values=["20260730"])]),
    }
    of = 't0."on_day"'
    first, last, after = (f"CAST('2026-07-{d} 00:00:00' AS TIMESTAMP)" for d in (30, 31, "XX"))
    after = "CAST('2026-08-01 00:00:00' AS TIMESTAMP)"
    for kind, op, value, said in [
        ("date", "!=", "2026-07-31", f"({of} IS NULL OR NOT ({of} = CAST('2026-07-31' AS DATE)))"),
        ("date", "<=", "2026-07-31", f"{of} <= CAST('2026-07-31' AS DATE)"),
        (
            "timestamp",
            "!=",
            "2026-07-31",
            f"({of} IS NULL OR NOT ((({of} >= {last} AND {of} < {after}))))",
        ),
        (
            "timestamp",
            "between",
            ["2026-07-30", "2026-07-31"],
            f"({of} >= {first} AND {of} < {after})",
        ),
        ("text", "!=", "2026-07-31", f"({of} IS NULL OR NOT ({of} = '2026-07-31'))"),
        ("bare", "!=", "2026-07-31", f"({of} IS NULL OR NOT ({of} = '20260731'))"),
        ("bare", "not in", ["2026-07-31"], f"({of} IS NULL OR NOT ({of} IN ('20260731')))"),
    ]:
        sql = compiled(snapshot([kinds[kind]]), listed(seen(op, value, "on_day"))).sql
        assert said in " ".join(sql.split()), (kind, op)


# --- Whole days ---------------------------------------------------------------------------------

WHOLE = [
    ("between", ["2026-07-30 00:00:00", "2026-07-31T23:59:59"], ["2026-07-30", "2026-07-31"]),
    ("between", ["2026-07-30", "2026-07-31 23:59:59.999"], ["2026-07-30", "2026-07-31"]),
    (">=", "2026-07-31T00:00:00Z", "2026-07-31"),
    ("<", "2026-07-31 00:00", "2026-07-31"),
    ("<", "2026-07-31 24:00:00", "2026-08-01"),
    ("<=", "20260731235959", "2026-07-31"),
    (">", "2026-07-31T23:59:59.9999999Z", "2026-07-31"),
]


@pytest.mark.parametrize(("op", "times", "days"), WHOLE)
def test_a_range_from_a_day_s_first_moment_to_a_day_s_last_is_one_of_days_to_a_text(
    op, times, days
):
    """The same SQL as of the days, so a text of days alone answers it, a partition of them is
    pruned by it and a series of its days begins and ends where they do."""
    daily = every_bucket(
        Dimension(table="sky.meteors", column="seen_at", time_grain="day", label="day")
    )
    for texts in (("2026-07-30 04:58:44",), ("20260730045844",), ("2026-07-30",), ("20260730",)):
        known = snapshot([watch("iso", seen=texts)])
        # (in a tree: a question's own days are its period, key_days)
        asked = [ConditionTree(any_of=[seen(op, value)]) for value in (times, days)]
        said, meant = (compiled(known, listed(c)).sql for c in asked)
        assert said == meant, texts
        if op != "between":
            by_day = [
                QuerySpec(
                    answerable=True, measures=[COUNT], dimensions=[daily], filters=[seen(op, v)]
                )
                for v in (times, days)
            ]
            said, meant = (compiled(known, spec).sql for spec in by_day)
            assert said == meant, texts


def test_the_days_a_question_writes_once_with_their_times_are_its_period():
    """As a partition key's day is: a count of days after the table's newest is no value, however
    the days are written. One of none, of part of a day, of days with no last or of an alternative
    is of its rows alone, and 0."""
    first_and_newest = {"earliest_date": "2026-07-30", "newest_date": "2026-08-01"}
    known, rows = snapshot([watch("iso", **first_and_newest)]), rows_of("iso")
    later = ["2026-09-01 00:00:00", "2026-09-02 23:59:59"]
    for filters, count in [
        ([seen("between", later)], None),
        ([seen("between", ["2026-09-01", "2026-09-02T23:59:59.999Z"])], None),
        ([ConditionTree(all_of=[seen("between", later)])], None),
        ([seen("between", ["2026-09-01", "2026-09-02"])], None),
        ([seen("between", later), seen("between", later)], None),
        ([seen("between", ["2026-09-02 00:00:00", "2026-09-01 23:59:59"])], 0),
        ([seen("between", ["2026-09-01 00:00:00", "2026-09-02 23:59:00"])], 0),
        ([seen(">=", later[0])], 0),
        ([ConditionTree(any_of=[seen("between", later)])], 0),
    ]:
        spec = QuerySpec(answerable=True, measures=[COUNT], filters=filters)
        assert run(known, spec, rows) == [(count,)], filters
        out = differ(known, spec, rows)
        assert out.kind == "match", (filters, out.detail)


def test_an_end_without_marks_is_the_time_it_writes_and_never_its_whole_day():
    """Read as a day alone it made the question's period of it: every row after 09:00 counted. A
    day alone written so is one still, and its last moment the range's end."""
    for held in ("iso", "compact"):
        known = snapshot([watch(held)])
        for ends, letters in [
            (["2026-07-30 00:00:00", "20260731090000"], "abc"),
            (["20260731090000", "2026-07-31 23:59:59.999"], "cdef"),
            (["20260731090000", "20260731"], "cdef"),
            (["20260731000000", "2026-07-31 09:00:00"], "bc"),
        ]:
            asked = listed(seen("between", ends))
            assert as_period(known, asked) == asked, ends
            want = "".join(k for k in letters if k not in NOT_HELD.get(held, ""))
            assert kept(held, *asked.filters) == want, (held, ends)
            out = differ(known, asked, rows_of(held))
            assert out.kind == "match", (held, ends, out.detail)
        for ends in [["20260730", "2026-07-31 23:59:59"], ["2026-07-30T00:00", "20260731"]]:
            period = as_period(known, listed(seen("between", ends))).period
            assert (str(period.start), str(period.end)) == ("2026-07-30", "2026-07-31"), ends


def test_a_day_in_a_list_of_times_is_left_to_another_path():
    """Its midnight, or any time of it: neither is said."""
    for held in HELD:
        known, asked = snapshot([watch(held)]), listed(seen("in", ["2026-07-31", NINE]))
        with pytest.raises(Unsupported) as left:
            compiled(known, asked)
        assert left.value.params == {"field": "time.days_among_times"}
        out = differ(known, asked, rows_of(held))
        assert (out.kind, out.undefined) == ("unplanned", "time.days_among_times")


def test_a_word_beside_a_time_leaves_the_values_the_texts_they_are():
    """What is no day and no time (the column's own word for a meteor nobody saw) makes the list one
    of texts: the rows that hold them as they are written. A TIMESTAMP holds no word."""
    for held in ("iso", "compact"):
        known, nine = snapshot([watch(held)]), HELD[held][2](NINE)
        absent = NOT_HELD.get(held, "")
        for op, letters in [("in", "ci"), ("not in", "abdefghj")]:
            asked = listed(seen(op, [nine, "n/a"]))
            assert kept(held, seen(op, [nine, "n/a"])) == "".join(
                k for k in letters if k not in absent
            )
            assert differ(known, asked, rows_of(held)).kind == "match", (held, op)
    with pytest.raises(ResolveError, match=r"filter\.value_type"):
        compiled(snapshot([watch("timestamp")]), listed(seen("in", [NINE, "n/a"])))


def test_a_moment_beside_a_day_s_edge_is_no_whole_day():
    """A second in, a second short, or the edge of the other end: the moment that is written."""
    for op, value in [
        (">=", "2026-07-31 00:00:01"),
        (">", "2026-07-31 00:00:00"),
        ("<=", "2026-07-31 00:00:00"),
        ("<", "2026-07-31 23:59:59"),
        ("<=", "2026-07-31 23:59:58"),
        ("<=", "2026-07-31 23:59"),
        ("<=", "2026-07-31 23:59:59.5"),
        ("=", "2026-07-31 00:00:00"),
        ("between", ["2026-07-31 00:00:00", "2026-07-31 12:00:00"]),
        ("between", ["2026-07-30 12:00:00", "2026-07-31 23:59:59"]),
    ]:
        in_a_tree = listed(ConditionTree(any_of=[seen(op, value)]))
        assert "REGEXP_EXTRACT" in compiled(snapshot([watch("iso")]), in_a_tree).sql, (op, value)
        with pytest.raises(ResolveError, match=r"filter\.value_type"):
            compiled(snapshot([watch("iso", seen=("2026-07-30",))]), listed(seen(op, value)))


# --- What is refused, and what is left to another path ------------------------------------------


def times_refused():
    """A spec of each refusal made of a time of day alone, and what it is asked of
    (test_plan_check.py)."""
    yield listed(seen(">=", "2026-07-31T09:00:00+09:00")), snapshot([watch("timestamp")])


@pytest.mark.parametrize("held", ["timestamp", "iso", "compact"])
def test_a_time_by_another_clock_is_sent_back_where_the_column_says_none(held):
    known = snapshot([watch(held)])
    for op, value in [
        (">=", "2026-07-31T09:00:00+09:00"),
        ("<", "2026-07-31 09:00-0330"),
        ("!=", "2026-07-31T09:00:00+09"),
        ("between", [NINE, "2026-07-31T18:00:00+09:00"]),
        ("not in", [NINE, "2026-07-31T18:00:00+09:00"]),
    ]:
        with pytest.raises(ResolveError) as refused:
            compiled(known, listed(seen(op, value)))
        given = value if isinstance(value, str) else value[1]
        assert (refused.value.code, refused.value.params) == (
            "filter.value_zone",
            {"value": given, "column": "seen_at"},
        )
        assert differ(known, listed(seen(op, value)), rows_of(held)).kind == "refused_both"


def test_the_words_of_such_a_time_end_with_what_to_write():
    """In each language: the time as the column shows it, with no offset; and an example."""
    for language, said in [
        ("ko", "시차 없이"),
        ("en", "without an offset"),
        ("ja", "時差を付けずに"),
    ]:
        text = SAID[language]["filter.value_zone"]
        assert said in text.split("{{column}}")[1] and "2026-07-31 09:00:00" in text


@pytest.mark.parametrize("held", ["timestamp with time zone", "iso_z"])
def test_a_time_by_another_clock_is_compared_at_utc_where_the_column_says_its_zone(held):
    """18:00 nine hours ahead of UTC is 09:00 there."""
    known = snapshot([watch(held)])
    for op, value, letters in [
        (">=", "2026-07-31T18:00:00+09:00", "cdefg"),
        (">=", "2026-07-31T09:00:00+09:00", "bcdefg"),  # a midnight, but of no day it says
        ("<", "2026-07-31T05:30:00-0330", "ab"),
        ("=", "2026-07-31 18:00+09", "c"),
        ("between", ["2026-07-31T09:00:00+09:00", "2026-08-01T08:59:59+09:00"], "bcde"),
        (">", "2026-07-31T18:00:00.250000+09:00", "defg"),
    ]:
        assert kept(held, seen(op, value)) == letters, (op, value)
        assert differ(known, listed(seen(op, value)), rows_of(held)).kind == "match", (op, value)


def test_what_no_clock_or_calendar_has_is_refused():
    for held in HELD:
        for value in [
            "2026-07-31 25:00:00",
            "2026-07-31 24:00:01",
            "2026-07-31 09:60:00",
            "2026-07-31T09:00:60",
            "2026-02-30 09:00:00",
            "20260731250000",
            "2026-07-31T09:00:00+24:00",
            "0001-01-01T00:00:00+09:00" if held in ("timestamp with time zone", "iso_z") else "",
        ]:
            if value:
                known, spec = snapshot([watch(held)]), listed(seen(">=", value))
                with pytest.raises(ResolveError) as refused:
                    compiled(known, spec)
                assert refused.value.code == "filter.value_type", (held, value)
                assert refused.value.params["value"] == value
                assert differ(known, spec, rows_of(held)).kind == "refused_both", (held, value)


def test_a_timestamp_is_asked_what_is_a_time_and_nothing_else():
    """Written as Python's own reader takes a time and the engine does not: an error of its own."""
    for value in ["2026-07-31T09", "2026-W31-5", "20260731T090000", "2026-07-31 09:00:00,5"]:
        with pytest.raises(ResolveError, match=r"filter\.value_type"):
            compiled(snapshot([watch("timestamp")]), listed(seen(">=", value)))


@pytest.mark.parametrize("texts", [("2026-07-30",), ("20260730",)])
def test_a_time_of_day_asked_of_days_alone_is_no_value_of_theirs(texts):
    known = snapshot([watch("iso", seen=texts)])
    rows = {"sky.meteors": [("a", texts[0], "long")]}
    for op, value in [(">=", NINE), ("!=", NINE), ("between", ["2026-07-31", SIX])]:
        with pytest.raises(ResolveError) as refused:
            compiled(known, listed(seen(op, value)))
        given = value if isinstance(value, str) else value[1]
        assert refused.value.code == "filter.value_type"
        assert refused.value.params == {"value": given, "column": "seen_at", "type": "YYYY-MM-DD"}
        assert differ(known, listed(seen(op, value)), rows).kind == "refused_both"


@pytest.mark.parametrize(
    "texts",
    [
        (),  # none seen
        ("2026-07-30 04:58:44", "20260730045844"),
        ("2026-07-30 04:58:44", "2026-07-30"),
        ("2026-07-30 04:58:44 UTC",),
        ("2026-07-30 04:58:44", "2026-07-30 05:00:00 UTC"),
        ("2026-07-30T04:58:44+09:00",),
        ("2026-07-30T24:00:00",),
    ],
)
def test_a_text_not_seen_to_write_one_form_of_a_time_is_left_to_another_path(texts):
    """No text is compared with a time as text: there is no telling which of them come before it.
    Whole days are read of either form all the same."""
    known = snapshot([watch("iso", seen=texts)])
    rows = {"sky.meteors": [("a", "2026-07-31 10:00:00", "long")]}
    in_a_tree = listed(ConditionTree(any_of=[seen(">=", NINE)]))
    with pytest.raises(Unsupported) as left:
        compiled(known, in_a_tree)
    assert (left.value.code, left.value.params) == ("plan.unplanned", {"field": "time.text_form"})
    out = differ(known, in_a_tree, rows)
    assert (out.kind, out.undefined) == ("unplanned", "time.text_form")
    days = listed(ConditionTree(any_of=[seen(">=", "2026-07-31 00:00:00")]))
    assert run(known, days, rows) == [("a", 1)]


def test_a_partition_is_read_as_its_newest_value_is_written():
    """As its days are: what an older one was seen to be written as says nothing of it now."""
    hour = column("seen_hour", "string", "time", values=["20260730"], partition_key=True)
    known = snapshot([watch("iso", more=[hour], latest_partition={"seen_hour": NINE})])
    rows = {"sky.meteors": [("a", None, "long", NINE), ("b", None, "long", "2026-07-31 08:59:59")]}
    asked = listed(seen(">=", "2026-07-31T09:00:00", "seen_hour"))
    assert run(known, asked, rows) == [("a", 1)]
    assert differ(known, asked, rows).kind == "match"


def test_a_partition_of_months_is_asked_no_time():
    """202607 is neither before nor after a time of 2026-07-31; asked of a day it is a text."""
    known = snapshot(
        [
            watch(
                "iso",
                more=[column("seen_month", "string", "time", partition_key=True)],
                latest_partition={"seen_month": "202607"},
            )
        ]
    )
    with pytest.raises(Unsupported, match=r"time\.text_form"):
        compiled(known, listed(seen(">=", NINE, "seen_month")))
    sql = compiled(known, listed(seen("<=", "20260731", "seen_month"))).sql
    assert "\"seen_month\" <= '20260731'" in sql


def test_days_without_marks_are_days_of_any_column_but_as_one_of_them_writes_its_own():
    """A sentinel that is no day stays the text it is."""
    for texts, op, value, said in [
        (("2026-07-30",), "<=", "20260731", "\"seen_at\" <= '2026-07-31'"),
        (("20260730",), "<=", "20260731", "\"seen_at\" <= '20260731'"),
        (("20260730",), "!=", "00000000", "\"seen_at\" = '00000000'"),
        (("2026-07-30",), "!=", "00000000", "\"seen_at\" = '00000000'"),
    ]:
        asked = listed(ConditionTree(any_of=[seen(op, value)]))
        assert said in compiled(snapshot([watch("iso", seen=texts)]), asked).sql, (texts, value)
    # Told as the column writes it.
    told = compiled(snapshot([watch("iso", seen=("20260730",))]), listed(seen("<=", "20260731")))
    assert "seen_at <= 20260731" in told.explain


def test_a_rule_s_value_is_the_one_its_rows_hold_whatever_the_column_s_form():
    """A rule leaves out the rows of the value it names, a text of a time as one of any other."""
    never = "9999-12-31 23:59:59"
    for texts in ([], [never]):
        ended = column("ended_at", "string", "time", values=texts, excludes_rows_when=never)
        rows = {
            "sky.meteors": [
                ("a", NINE, "long", never),
                ("b", NINE, "long", "2026-07-31 09:00:03"),
                ("c", NINE, "long", None),
                ("d", NINE, "long", "2026-07-31"),
            ]
        }
        found = run(snapshot([watch("iso", more=[ended])]), listed(), rows)
        assert sorted(found) == [("b", 1), ("c", 1), ("d", 1)]
