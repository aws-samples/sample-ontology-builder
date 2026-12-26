"""The rows a sum of what they hold leaves out because one of its items is empty there
(core.query.empty_items): found and counted on the rows it reads, told once to the writer of the
query and said by the answer. Made-up tables: the jobs of a boat yard, whose paint and rigging
are not always billed."""

import json
import sys
from pathlib import Path as FilePath

import pytest

from core.analysis.athena import QueryResult
from core.analysis.json_text import JsonField
from core.knowledge.json_columns import with_field_columns
from core.query.empty_items import (
    _SUMS,
    LEVELS_COUNTED,
    LOST_SAID,
    emptied,
    said,
    sent_back,
)

sys.path.insert(0, str(FilePath(__file__).parent))
from test_query_semantics import column, join, loaded, snapshot, table
from trino_duckdb import to_duckdb

JOBS = table(
    "yard.jobs",
    [
        column("job_no", "string", "identifier", empty_share=0.0),
        column("boat_no", "string", "identifier", empty_share=0.0),
        column("kind", "string", "code", values=["hull", "sail", "mast"], empty_share=0.0),
        column("labour", "double", "measure", label="Labour cost", empty_share=0.0),
        column("paint", "double", "measure", label="Paint cost"),  # not measured
        column("rig", "double", "measure", label="Rigging cost", empty_share=0.25),
        column("opened", "timestamp", "time"),
        column("closed", "timestamp", "time"),
        column(
            "note",
            "string",
            "attribute",
            json_fields=[
                JsonField(path=["tow"], kind="number", seen=6, empty_share=0.375),
                JsonField(path=["days"], kind="number", seen=8, empty_share=0.0),
                JsonField(path=["crew"], kind="text", seen=8, empty_share=0.0),
            ],
        ),
    ],
    key_columns=["job_no"],
    key_verified=True,
    label="Repair jobs",
)
BOATS = table(
    "yard.boats",
    [
        column("boat_no", "string", "identifier", empty_share=0.0),
        column("berth", "string", "code"),
        column("mooring", "double", "measure", label="Mooring fee", empty_share=0.0),
    ],
    role="dimension",
    key_columns=["boat_no"],
    key_verified=True,
    label="Boats",
)
JOIN = join("yard.jobs", "yard.boats", ("boat_no", "boat_no"))
KNOWN = snapshot([JOBS, BOATS], [JOIN])
PAINTED = {"j1": 40.0, "j3": 60.0, "j5": 50.0, "j7": 70.0, "j8": 80.0}
RIGGED = {"j1": 10.0, "j2": 20.0, "j5": 30.0, "j6": 15.0, "j7": 25.0, "j8": 5.0}
TOWED = {"j1": 5, "j2": 7, "j5": 9, "j7": 1, "j8": 2}
WHOSE = ["b1", "b1", "b1", "b2", "b2", "b3", "b3", "b9"]  # the last boat is not of the yard
WHAT = ["hull", "hull", "sail", "sail", "mast", "mast", "hull", "hull"]


def note(no: str, n: int) -> str:
    held = {"days": n, "crew": "x" if n == 2 else "2"}
    return json.dumps(held | ({"tow": TOWED[no]} if no in TOWED else {}))


ROWS = {
    "yard.jobs": [
        (no, boat, kind, 100.0 * n, PAINTED.get(no), RIGGED.get(no), f"2026-03-0{n}", None,
         note(no, n))
        for n, (boat, kind) in enumerate(zip(WHOSE, WHAT, strict=True), start=1)
        for no in [f"j{n}"]
    ],
    "yard.boats": [("b1", "north", 11.0), ("b2", "south", 12.0), ("b3", "north", 13.0)],
}  # fmt: skip


def ran(executed: list[str] | None = None, known=KNOWN, rows=ROWS):
    """A runner over the yard's rows, its queries kept in `executed`."""
    db = loaded(known, rows)

    def run(_table, sql, *_args, **options):
        if executed is not None:
            executed.append(sql)
        run.tables.append(_table)
        run.options.append(options)
        result = db.execute(to_duckdb(sql))
        return QueryResult(
            [c[0] for c in result.description],
            [[str(v) if v is not None else None for v in row] for row in result.fetchall()],
            0,
            types=[str(c[1]).lower() for c in result.description],
        )

    run.tables, run.options = [], []
    return run


def lost(sql: str, known=KNOWN, executed=None, read=None, grouped=False) -> list[tuple]:
    """Each sum that loses rows: its items empty there (by their columns, or as written) with
    their rows, those lost, all read."""
    found = emptied(known, sql, ran(executed, read or known), grouped=grouped)

    def named(e):
        return [(", ".join(c.name for _, c in i.columns) or i.written, i.rows) for i in e.items]

    return [(dict(named(e)), e.rows, e.of) for e in found]


def changed(*tables, joins=(JOIN,)):
    return KNOWN.model_copy(update={"tables": list(tables), "joins": list(joins)})


def jobs(**updates):
    """The jobs with columns said otherwise: name -> what of it."""
    return JOBS.model_copy(
        update={
            "columns": [
                c.model_copy(update=updates[c.name]) if c.name in updates else c
                for c in JOBS.columns
            ]
        }
    )


# What is found, and on which rows it is counted.

PAINT, RIG = {"paint": 3}, {"rig": 2}


@pytest.mark.parametrize(
    "sql, found",
    [
        # Added up, averaged, shown row by row; two items or three, one taken away.
        ("SELECT SUM(labour + paint) FROM yard.jobs", (PAINT, 3, 8)),
        ("SELECT AVG(j.labour - j.rig) FROM yard.jobs AS j", (RIG, 2, 8)),
        ("SELECT j.job_no, j.labour + j.paint AS cost FROM yard.jobs AS j", (PAINT, 3, 8)),
        ("SELECT SUM(labour + paint + rig) FROM yard.jobs", ({**PAINT, **RIG}, 4, 8)),
        # Whatever is written about it: brackets, a factor, a cast, its rounding, its sign.
        ("SELECT SUM(1.1 * (labour + (paint + rig))) FROM yard.jobs", ({**PAINT, **RIG}, 4, 8)),
        ("SELECT SUM(ROUND(CAST(labour + rig AS DOUBLE), 1)) FROM yard.jobs", (RIG, 2, 8)),
        ("SELECT SUM(ABS(-rig - labour)) FROM yard.jobs", (RIG, 2, 8)),
        # An item computed of columns is empty where one of them is.
        ("SELECT SUM(labour + 2 * rig / 3) FROM yard.jobs", (RIG, 2, 8)),
        ("SELECT SUM(labour + LEAST(rig, 3)) FROM yard.jobs", (RIG, 2, 8)),
        ("SELECT SUM(labour + CASE kind WHEN 'sail' THEN rig ELSE 2 END) FROM yard.jobs",
         (RIG, 2, 8)),
        # What the rows are kept by: those the rest of the WHERE keeps.
        ("SELECT COUNT(*) FROM yard.jobs WHERE labour + rig > 300", (RIG, 2, 8)),
        ("SELECT COUNT(*) FROM yard.jobs WHERE labour + rig > 300 AND boat_no = 'b1'",
         ({"rig": 1}, 1, 3)),
        ("SELECT COUNT(*) FROM yard.jobs WHERE kind = 'mast' OR labour + rig > 300", (RIG, 2, 6)),
        # Of two sums there, each on the rows the other keeps.
        ("SELECT COUNT(*) FROM yard.jobs WHERE labour + rig > 0 AND labour + paint > 500",
         ({"paint": 2}, 2, 6)),
        # A condition of the figures is of no row's.
        ("SELECT SUM(labour + paint) > 100 OR COUNT(*) = 0 FROM yard.jobs", (PAINT, 3, 8)),
        ("SELECT SUM(labour + paint) > 100 AND COUNT(*) > 0 FROM yard.jobs", (PAINT, 3, 8)),
        # The rows of the branch it stands in, of an IF's, of an aggregate's own FILTER.
        ("SELECT SUM(CASE WHEN kind = 'hull' THEN labour + paint ELSE 0 END) FROM yard.jobs",
         ({"paint": 1}, 1, 4)),
        ("SELECT SUM(IF(kind = 'hull', 0, labour + paint)) FROM yard.jobs", ({"paint": 2}, 2, 4)),
        ("SELECT SUM(labour + paint) FILTER (WHERE kind = 'mast') FROM yard.jobs",
         ({"paint": 1}, 1, 2)),
        ("SELECT SUM(CASE WHEN kind = 'hull' AND labour + paint > 300 THEN 1 ELSE 0 END) "
         "FROM yard.jobs", ({"paint": 1}, 1, 4)),
        # Within a query the answer selects from, and of columns passed up from one.
        ("WITH costed AS (SELECT kind, labour + paint AS cost FROM yard.jobs WHERE labour > 200) "
         "SELECT kind, SUM(cost) FROM costed GROUP BY kind", ({"paint": 2}, 2, 6)),
        ("WITH costed AS (SELECT kind, labour AS a, 2 * paint AS b FROM yard.jobs "
         "WHERE labour > 200) SELECT kind, SUM(a + b) FROM costed GROUP BY kind",
         ({"paint": 2}, 2, 6)),
        ("WITH r AS (SELECT *, ROW_NUMBER() OVER (PARTITION BY boat_no ORDER BY job_no) AS n "
         "FROM yard.jobs) SELECT SUM(labour + paint) FROM r WHERE n = 1", ({"paint": 2}, 2, 4)),
        # A query within one reads those written around it.
        ("WITH a AS (SELECT labour, paint FROM yard.jobs) SELECT s.total FROM (WITH b AS "
         "(SELECT labour, paint FROM a) SELECT SUM(labour + paint) AS total FROM b) AS s",
         (PAINT, 3, 8)),
        (
            "WITH RECURSIVE r (n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r WHERE n < 2), c AS "
            "(SELECT labour, paint FROM yard.jobs) SELECT SUM(labour + paint) FROM c CROSS JOIN r",
            ({"paint": 6}, 6, 16),
        ),
        # An item with a number written for some of its rows has one of its own there.
        ("SELECT SUM(CASE WHEN kind = 'sail' THEN 5 ELSE paint END + rig) FROM yard.jobs",
         ({"paint": 2, "rig": 2}, 4, 8)),
        # One item given a number for want of one, the other not.
        ("SELECT SUM(COALESCE(paint, 0) + rig) FROM yard.jobs", ({"rig": 1}, 1, 8)),
        # Read of another table: nothing of it where no row of it is joined.
        ("SELECT b.berth, SUM(j.labour + b.mooring) FROM yard.jobs AS j LEFT JOIN yard.boats AS b "
         "ON b.boat_no = j.boat_no GROUP BY b.berth", ({"mooring": 1}, 1, 8)),
        ("SELECT SUM(j.labour + b.mooring) FROM yard.boats AS b RIGHT JOIN yard.jobs AS j "
         "ON b.boat_no = j.boat_no", ({"mooring": 1}, 1, 8)),
        ("SELECT SUM(j.labour + b.mooring) FROM yard.jobs AS j FULL JOIN yard.boats AS b "
         "ON b.boat_no = j.boat_no", ({"mooring": 1}, 1, 8)),
        # A field of a JSON text; a text that is no number, read as one.
        ("SELECT SUM(labour + CAST(json_extract_scalar(note, '$.tow') AS DOUBLE)) FROM yard.jobs",
         ({"note.tow": 3}, 3, 8)),
        ("SELECT SUM(labour + TRY_CAST(json_extract_scalar(note, '$.crew') AS DOUBLE)) "
         "FROM yard.jobs", ({"note.crew": 1}, 1, 8)),
        ("SELECT SUM(labour + TRY_CAST(COALESCE(json_extract_scalar(note, '$.crew'), '0') "
         "AS DOUBLE)) FROM yard.jobs", ({"note.crew": 1}, 1, 8)),
        # Beside a scale that has a number for each of its values.
        ("SELECT SUM(labour + paint + CASE kind WHEN 'hull' THEN 3 WHEN 'sail' THEN 2 "
         "WHEN 'mast' THEN 1 END) FROM yard.jobs", (PAINT, 3, 8)),
        # Another query's sum is counted on its own rows, whatever it calls its table.
        ("SELECT job_no, (SELECT SUM(labour + paint) FROM yard.jobs WHERE kind = 'mast') "
         "FROM yard.jobs", ({"paint": 1}, 1, 2)),
        # A number divided by another there is none of on its row.
        ("SELECT SUM(labour + paint / NULLIF(labour - 700, 0)) FROM yard.jobs",
         ({"paint": 4}, 4, 8)),
    ],
)  # fmt: skip
def test_the_rows_a_sum_is_empty_on_are_counted_where_it_is_read(sql, found):
    assert lost(sql) == [found]


@pytest.mark.parametrize(
    "sql",
    [
        # Of one item of the row's, or of figures: those leave their own empty values out.
        "SELECT SUM(paint) FROM yard.jobs",
        "SELECT SUM(paint + 5) FROM yard.jobs",
        "SELECT SUM(paint) + SUM(rig) FROM yard.jobs",
        "SELECT kind, paint - AVG(paint) OVER (PARTITION BY kind) FROM yard.jobs",
        "SELECT SUM(paint * rig) FROM yard.jobs",
        "SELECT job_no, paint - ROW_NUMBER() OVER (ORDER BY rig) FROM yard.jobs",
        # Each item given a number where it has none; tested for having one.
        "SELECT SUM(COALESCE(paint, 0) + COALESCE(rig, 0)) FROM yard.jobs",
        "SELECT SUM(COALESCE(labour + paint, 0)) FROM yard.jobs",
        "SELECT COUNT(*) FROM yard.jobs WHERE (labour + paint) IS NULL",
        "SELECT COUNT(*) FROM yard.jobs WHERE NOT (labour + paint) IS NULL",
        # An order, a group, a join's own condition.
        "SELECT kind FROM yard.jobs ORDER BY labour + paint",
        "SELECT kind, ROW_NUMBER() OVER (ORDER BY labour + paint) FROM yard.jobs",
        "SELECT COUNT(*) FROM yard.jobs GROUP BY labour + paint",
        "SELECT COUNT(*) FROM yard.jobs AS j JOIN yard.boats AS b ON b.boat_no = j.boat_no "
        "AND j.labour + j.paint > 3",
        # The time between two moments: what is not closed has taken no time yet.
        "SELECT AVG(date_diff('day', opened, closed) + paint) FROM yard.jobs",
        # Of no table of the catalog; a query within another's row; another query's as an item.
        "SELECT SUM(labour + paint) FROM yard.other",
        "SELECT b.boat_no, (SELECT SUM(j.labour + j.paint) FROM yard.jobs AS j "
        "WHERE j.boat_no = b.boat_no) FROM yard.boats AS b",
        "SELECT j.labour + (SELECT b.mooring FROM yard.boats AS b WHERE b.boat_no = j.boat_no) "
        "FROM yard.jobs AS j",
        # A scale of its values that leaves one out: value_gaps asks of it, whatever is beside it.
        "SELECT SUM(paint + CASE kind WHEN 'hull' THEN 3 WHEN 'sail' THEN 2 END) FROM yard.jobs",
        # Or that may: no value of its column is listed.
        "SELECT SUM(paint + CASE job_no WHEN 'j1' THEN 3 WHEN 'j2' THEN 2 END) FROM yard.jobs",
        "SELECT SUM(a + b) FROM (SELECT paint AS a, CASE kind WHEN 'hull' THEN 3 WHEN 'sail' "
        "THEN 2 END AS b FROM yard.jobs) AS x",
        "SELECT 1",
        "not a query (",
    ],
)
def test_what_is_no_sum_of_a_row_or_loses_none_is_not_counted(sql):
    executed: list[str] = []
    assert lost(sql, executed=executed, grouped=True) == [] and executed == []


# A figure that has no value by its place, not for want of an item.


@pytest.mark.parametrize(
    "sql",
    [
        # The change from the row before: the first has none, whichever way it is reached.
        "WITH m AS (SELECT kind, SUM(labour) AS l FROM yard.jobs GROUP BY kind), p AS "
        "(SELECT kind, l, LAG(l) OVER (ORDER BY kind) AS before FROM m) SELECT l - before FROM p",
        "WITH p AS (SELECT job_no, paint, LAG(labour) OVER (ORDER BY job_no) AS before "
        "FROM yard.jobs) SELECT job_no, paint - before FROM p",
        "WITH m AS (SELECT kind, SUM(labour) AS l FROM yard.jobs GROUP BY kind) "
        "SELECT x.kind, x.l - y.l FROM m AS x LEFT JOIN m AS y ON y.kind < x.kind",
        "WITH m AS (SELECT kind, SUM(labour) AS l FROM yard.jobs GROUP BY kind) "
        "SELECT x.kind, x.l - y.l FROM m AS x LEFT JOIN m AS y ON y.kind = CONCAT(x.kind, '-')",
        "WITH p AS (SELECT job_no, labour, SUM(labour) OVER (ORDER BY job_no ROWS BETWEEN 1 "
        "PRECEDING AND 1 PRECEDING) AS before FROM yard.jobs) SELECT labour - before FROM p",
        "SELECT now.labour - was.labour FROM yard.jobs AS now LEFT JOIN yard.jobs AS was "
        "ON was.labour = now.labour - 100",
        "SELECT TRY_CAST(now.paint AS DOUBLE) - TRY_CAST(was.paint AS DOUBLE) FROM yard.jobs "
        "AS now LEFT JOIN yard.jobs AS was ON was.labour = now.labour - 100",
        # Of an average or a spread of a group: of no row, or of one, no number and no nought.
        "WITH a AS (SELECT boat_no, AVG(paint) AS p, AVG(labour) AS l FROM yard.jobs "
        "GROUP BY boat_no) SELECT boat_no, l - p FROM a",
        "WITH a AS (SELECT boat_no, SUM(labour) AS l, STDDEV_SAMP(labour) AS s FROM yard.jobs "
        "GROUP BY boat_no) SELECT boat_no, l + 2 * s FROM a",
    ],
)
def test_a_figure_with_no_value_by_its_place_has_lost_none(sql):
    executed: list[str] = []
    assert lost(sql, executed=executed, grouped=True) == [] and executed == []


@pytest.mark.parametrize(
    "sql, found",
    [
        # Two kinds of one figure, each of its own rows: a boat without one has none of it.
        ("WITH h AS (SELECT boat_no, SUM(labour) AS l FROM yard.jobs WHERE kind = 'hull' "
         "GROUP BY boat_no), s AS (SELECT boat_no, SUM(labour) AS l FROM yard.jobs "
         "WHERE kind = 'sail' GROUP BY boat_no) SELECT h.boat_no, h.l + s.l AS cost FROM h "
         "LEFT JOIN s ON s.boat_no = h.boat_no", ([("s.l", 2)], 2, 3)),
        ("WITH b AS (SELECT boat_no, SUM(CASE WHEN kind = 'hull' THEN labour END) AS h, "
         "SUM(CASE WHEN kind = 'mast' THEN labour END) AS m FROM yard.jobs GROUP BY boat_no) "
         "SELECT boat_no, h + m AS cost FROM b", ([("b.m", 2), ("b.h", 1)], 3, 4)),
        ("WITH b AS (SELECT boat_no, MAX(CASE WHEN kind = 'hull' THEN labour END) AS h, "
         "MIN(CASE WHEN kind = 'mast' THEN labour END) AS m FROM yard.jobs GROUP BY boat_no) "
         "SELECT boat_no, h - m AS more FROM b", ([("b.m", 2), ("b.h", 1)], 3, 4)),
        # Told apart by more than the boat, and yet two figures: neither is the other before.
        ("WITH a AS (SELECT boat_no, SUM(labour) AS l, SUM(paint) AS p FROM yard.jobs "
         "GROUP BY boat_no) SELECT x.boat_no, x.l + y.p FROM a AS x LEFT JOIN a AS y "
         "ON y.boat_no = x.boat_no AND y.p < x.l - 560", ([("y.p", 1)], 1, 4)),
        # The rows counted of a table with none for the boat: no column of its is empty.
        ("WITH a AS (SELECT boat_no, COUNT(*) AS n FROM yard.jobs GROUP BY boat_no), b AS "
         "(SELECT boat_no, COUNT(*) AS m FROM yard.boats GROUP BY boat_no) SELECT a.boat_no, "
         "a.n + b.m FROM a LEFT JOIN b ON b.boat_no = a.boat_no", ([("b.m", 1)], 1, 4)),
    ],
)  # fmt: skip
def test_figures_summed_apart_are_items_of_a_written_query_s_sum_alone(sql, found):
    """A spec's figures are told of by its compiler (a group of none is 0, or not known)."""
    items, *counts = found
    [one] = emptied(KNOWN, sql, ran(), grouped=True)
    assert [(i.written, i.rows) for i in one.items] == items and [one.rows, one.of] == counts
    executed: list[str] = []
    assert lost(sql, executed=executed) == [] and executed == []


@pytest.mark.parametrize("boat", ["r.boat_no", "CAST(r.boat_no AS VARCHAR)"])
def test_one_table_read_twice_and_told_apart_by_what_is_equal_has_an_item_missing(boat):
    sql = (
        "SELECT p.boat_no, p.labour + r.labour FROM yard.jobs AS p LEFT JOIN yard.jobs AS r "
        f"ON {boat} = p.boat_no AND r.kind = 'mast' WHERE p.kind = 'hull'"
    )
    assert lost(sql) == [({"labour": 3}, 3, 4)]


# What every row holds, as the analysis measured it: nothing is asked of the data.


@pytest.mark.parametrize(
    "item, of",
    [
        ("labour", "a column with a value on every row"),
        ("CAST(labour AS BIGINT)", "a cast that fails aloud"),
        ("TRY_CAST(labour AS BIGINT)", "a number cast to another"),
        ("TRY_CAST((labour) AS BIGINT)", "a number cast to another, in brackets"),
        ("TRY_CAST(COALESCE(labour, 0) AS BIGINT)", "a number, or a number for want of one"),
        ("2 * labour / 3", "arithmetic of it"),
        ("LN(labour)", "a step that never loses one"),
        ("LEAST(labour, 3)", "the lesser of two that are there"),
        ("labour / NULLIF(7, 0)", "divided by a number written out"),
        ("COALESCE(rig, labour)", "another column for want of one"),
        ("CASE WHEN rig IS NULL THEN 0 ELSE rig END", "0 where it is empty"),
        ("CASE WHEN (rig IS NULL) THEN 0 ELSE rig END", "0 where it is empty, in brackets"),
        ("CASE WHEN rig IS NULL OR kind = 'hull' THEN 0 ELSE rig END", "0 where it is empty"),
        ("CASE WHEN kind = 'hull' OR rig IS NULL THEN 0 ELSE rig END", "0 where it is empty"),
        ("CASE WHEN COALESCE(rig IS NULL, FALSE) THEN 0 ELSE rig END", "as the compiler writes it"),
        ("IF(rig IS NULL, 0, rig)", "0 where it is empty, by an IF"),
        ("CASE kind WHEN 'hull' THEN 3 WHEN 'sail' THEN 2 WHEN 'mast' THEN 1 END", "a whole scale"),
        ("CASE kind WHEN 'hull' THEN 3 ELSE 2 END", "a scale with a number for the rest"),
        ("IF(kind = 'hull', labour, 0)", "a branch of each row"),
        ("CAST(json_extract_scalar(note, '$.days') AS DOUBLE)", "a field every object holds"),
        ("TRY_CAST(json_extract_scalar(note, '$.days') AS DOUBLE)", "a field that is a number"),
        (
            "TRY_CAST(COALESCE(json_extract_scalar(note, '$.days'), '0') AS DOUBLE)",
            "a field that is a number, or one written as text",
        ),
    ],
)
def test_items_that_are_there_on_every_row_are_not_counted(item, of):
    executed: list[str] = []
    assert lost(f"SELECT SUM(labour + {item}) FROM yard.jobs", executed=executed) == []
    assert executed == [], of
    # Nor where a query below computes it, and passes it up.
    passed = f"SELECT SUM(a + b) FROM (SELECT labour AS a, {item} AS b FROM yard.jobs) AS x"
    assert lost(passed, executed=executed) == [] and executed == [], of


@pytest.mark.parametrize(
    "item",
    [
        "paint",  # not measured
        "TRY_CAST(job_no AS DOUBLE)",  # a text cast to a number may fail
        "TRY_CAST(json_extract_scalar(note, '$.crew') AS DOUBLE)",
        "TRY_CAST(COALESCE(json_extract_scalar(note, '$.days'), 'none') AS DOUBLE)",
        "labour / NULLIF(CAST(labour AS DOUBLE), 0)",  # where it is 0, there is no quotient
        "labour / NULLIF(3, 3)",
        "COALESCE(rig, paint)",
        "CASE WHEN rig IS NULL THEN 0 ELSE paint END",
        "CASE WHEN rig IS TRUE THEN 0 ELSE rig END",  # tested for something else
        "CASE WHEN rig IS NULL THEN 0 WHEN rig > 5 THEN labour END",  # no number for the rest
        "CASE WHEN rig IS NULL AND kind = 'hull' THEN 0 ELSE rig END",
        "IF(kind = 'hull', labour)",
        "json_array_length(note)",
    ],
)
def test_an_item_that_may_have_no_value_is_counted(item):
    executed: list[str] = []
    lost(f"SELECT SUM(labour + {item}) FROM yard.jobs", executed=executed)
    assert len(executed) == 1


@pytest.mark.parametrize(
    "where, counted",
    [
        ("rig IS NOT NULL", 0),
        ("NOT rig IS NULL AND kind = 'hull'", 0),
        ("NOT (rig IS NULL)", 0),
        ("NOT (rig IS NULL OR paint IS NULL)", 0),
        ("(rig IS NOT NULL)", 0),
        ("rig IS NOT NULL OR kind = 'hull'", 1),
        ("rig IS NULL", 1),
        ("paint IS NOT NULL", 1),
    ],
)
def test_the_rows_kept_to_have_a_value_have_it(where, counted):
    executed: list[str] = []
    lost(f"SELECT SUM(labour + rig) FROM yard.jobs WHERE {where}", executed=executed)
    assert len(executed) == counted
    executed.clear()
    lost(
        "SELECT SUM(a + b) FROM (SELECT labour AS a, rig AS b FROM yard.jobs "
        f"WHERE {where}) AS x", executed=executed,
    )  # fmt: skip
    assert len(executed) == counted


@pytest.mark.parametrize("item", ["labour", "CAST(json_extract_scalar(note, '$.days') AS DOUBLE)"])
def test_a_sample_of_one_partition_does_not_speak_for_the_others(item):
    """A column added since is empty in the days before: the analysis sampled the newest."""
    sql = f"SELECT SUM({item} + 2 * {item}) FROM yard.jobs"
    executed: list[str] = []
    assert lost(sql, executed=executed) == [] and executed == []
    by_day = changed(jobs(opened={"partition_key": True}), BOATS)
    assert lost(sql, known=by_day, executed=executed) == [] and len(executed) == 1


@pytest.mark.parametrize("share, counted", [(0.0, 0), (0.1, 1), (None, 1)])
def test_a_scale_has_a_number_wherever_what_it_reads_has_a_value(share, counted):
    known = changed(jobs(kind={"empty_share": share}), BOATS)
    scale = "CASE kind WHEN 'hull' THEN 3 WHEN 'sail' THEN 2 WHEN 'mast' THEN 1 END"
    executed: list[str] = []
    lost(f"SELECT SUM(labour + {scale}) FROM yard.jobs", known=known, executed=executed)
    assert len(executed) == counted


MOORED = "SELECT SUM(j.labour + b.mooring) FROM {read}"
LEFT = "yard.jobs AS j LEFT JOIN yard.boats AS b ON b.boat_no = j.boat_no"


@pytest.mark.parametrize(
    "read, join_, counted",
    [
        # A row of each table in every row joined.
        ("yard.jobs AS j JOIN yard.boats AS b ON b.boat_no = j.boat_no", {}, 0),
        ("yard.boats AS b RIGHT JOIN yard.boats AS c ON c.boat_no = b.boat_no "
         "JOIN yard.jobs AS j ON j.boat_no = c.boat_no", {}, 1),
        # Joined where there is one: each job was measured to find its boat, or was not.
        (LEFT, {"coverage": 1.0}, 0),
        (LEFT, {"coverage": 0.99}, 1),
        (LEFT, {}, 1),
        # By that relationship alone, and all of it.
        (f"{LEFT} AND b.berth = 'north'", {"coverage": 1.0}, 1),
        (f"{LEFT} AND b.mooring > 11", {"coverage": 1.0}, 1),
        ("yard.jobs AS j LEFT JOIN yard.boats AS b ON b.berth = j.kind", {"coverage": 1.0}, 1),
        ("yard.boats AS b LEFT JOIN yard.jobs AS j ON b.boat_no = j.boat_no",
         {"coverage": 1.0}, 1),
        ("yard.jobs AS j FULL JOIN yard.boats AS b ON b.boat_no = j.boat_no",
         {"coverage": 1.0}, 1),
        # The second table joined, from the first.
        (f"{LEFT} LEFT JOIN yard.boats AS c ON c.boat_no = j.boat_no", {"coverage": 1.0}, 0),
    ],
)  # fmt: skip
def test_a_table_joined_has_a_row_where_the_relationship_was_measured_to_find_one(
    read, join_, counted
):
    known = changed(JOBS, BOATS, joins=[JOIN.model_copy(update=join_)])
    executed: list[str] = []
    lost(MOORED.format(read=read), known=known, executed=executed)
    assert len(executed) == counted


def test_a_relationship_with_another_table_says_nothing_of_the_one_joined():
    """Each job has its boat; the job joined by the boat's number is another matter."""
    known = changed(JOBS, BOATS, joins=[JOIN.model_copy(update={"coverage": 1.0})])
    executed: list[str] = []
    lost(
        "SELECT SUM(j.labour + k.labour) FROM yard.jobs AS j JOIN yard.boats AS b "
        "ON b.boat_no = j.boat_no LEFT JOIN yard.jobs AS k ON k.boat_no = j.boat_no",
        known=known, executed=executed,
    )  # fmt: skip
    assert len(executed) == 1


@pytest.mark.parametrize(
    "item, side, counted",
    [
        ("j.labour", "RIGHT", 0),
        ("b.mooring", "RIGHT", 1),
        ("b.mooring", "LEFT", 0),
        ("j.labour", "LEFT", 1),
        ("j.labour", "FULL", 1),
        ("b.mooring", "FULL", 1),
    ],
)
def test_the_side_an_outer_join_keeps_has_a_row_in_each(item, side, counted):
    executed: list[str] = []
    lost(
        f"SELECT SUM({item} + 2 * {item}) FROM yard.boats AS b {side} JOIN yard.jobs AS j "
        "ON b.boat_no = j.boat_no", executed=executed,
    )  # fmt: skip
    assert len(executed) == counted


def test_a_field_of_a_table_joined_where_there_is_one_may_be_empty():
    """Every job says its days; a boat with no job has none."""
    executed: list[str] = []
    lost(
        "SELECT SUM(b.mooring + CAST(json_extract_scalar(j.note, '$.days') AS DOUBLE)) FROM "
        "yard.boats AS b LEFT JOIN yard.jobs AS j ON j.boat_no = b.boat_no", executed=executed,
    )  # fmt: skip
    assert len(executed) == 1


@pytest.mark.parametrize(
    "below, counted",
    [
        # A group has at least a row, and what each of its rows holds, its figures do.
        ("SUM(labour) AS l, MIN(labour) AS m FROM yard.jobs GROUP BY boat_no", 0),
        ("SUM(labour) AS l, COUNT(rig) AS m FROM yard.jobs GROUP BY boat_no", 0),
        ("SUM(labour) AS l, SUM(rig) AS m FROM yard.jobs GROUP BY boat_no", 1),
        # All the rows there are may be none.
        ("SUM(labour) AS l, MIN(labour) AS m FROM yard.jobs", 1),
    ],
)
def test_a_figure_of_a_group_is_there_where_each_of_its_rows_has_what_it_reads(below, counted):
    executed: list[str] = []
    lost(f"SELECT a.l + a.m FROM (SELECT {below}) AS a", executed=executed, grouped=True)
    assert len(executed) == counted


def test_a_table_joined_from_a_key_that_may_be_empty_or_on_a_condition_may_have_none():
    whole = JOIN.model_copy(update={"coverage": 1.0})
    sql = MOORED.format(read=LEFT)
    for known in (
        changed(jobs(boat_no={"empty_share": 0.125}), BOATS, joins=[whole]),
        changed(jobs(boat_no={"empty_share": None}), BOATS, joins=[whole]),
        changed(
            JOBS, BOATS,
            joins=[whole.model_copy(update={"parent_conditions": [
                {"column": "berth", "op": "=", "value": "north"}
            ]})],
        ),
    ):  # fmt: skip
        executed: list[str] = []
        lost(sql, known=known, executed=executed)
        assert len(executed) == 1


# What is counted, by how many queries, and what is not.


def test_one_query_a_level_counts_each_of_its_sums_once():
    executed: list[str] = []
    sql = (
        "SELECT SUM(labour + paint), AVG(labour + paint), SUM(rig + labour), "
        "SUM(CASE WHEN kind = 'hull' THEN labour + paint END) FROM yard.jobs"
    )
    assert lost(sql, executed=executed) == [(PAINT, 3, 8), (RIG, 2, 8), ({"paint": 1}, 1, 4)]
    assert len(executed) == 1


@pytest.mark.parametrize("where", ["{} AND kind = 'hull'", "({} AND kind = 'hull') AND labour > 1"])
def test_a_condition_beside_a_sum_of_the_where_is_asked_once(where):
    executed: list[str] = []
    sql = f"SELECT COUNT(*) FROM yard.jobs WHERE {where.format('labour + paint > 300')}"
    assert lost(sql, executed=executed) == [({"paint": 1}, 1, 4)]
    [counting] = executed
    assert counting.count("'hull'") == 1


def test_no_more_than_so_many_sums_of_a_level_are_counted():
    each = ", ".join(f"SUM(labour + {n} * paint)" for n in range(1, _SUMS + 3))
    executed: list[str] = []
    assert len(lost(f"SELECT {each} FROM yard.jobs", executed=executed)) == _SUMS
    assert len(executed) == 1


def test_a_sum_read_alike_at_two_levels_is_told_once():
    sql = (
        "WITH a AS (SELECT labour + paint AS cost FROM yard.jobs), "
        "b AS (SELECT labour + paint AS cost FROM yard.jobs) "
        "SELECT SUM(a.cost), SUM(b.cost) FROM a CROSS JOIN b"
    )
    assert lost(sql) == [(PAINT, 3, 8)]


def test_no_more_than_so_many_levels_are_counted():
    parts = " UNION ALL ".join(
        f"SELECT SUM(labour + paint + {n} * rig) AS cost FROM yard.jobs"
        for n in range(LEVELS_COUNTED + 2)
    )
    executed: list[str] = []
    assert len(lost(parts, executed=executed)) == LEVELS_COUNTED == len(executed)


def test_counting_reads_no_more_than_the_answer_did_and_costs_it_nothing_where_it_fails():
    sql = "SELECT SUM(labour + paint) FROM yard.jobs"
    run = ran()
    assert [e.rows for e in emptied(KNOWN, sql, run, 4096)] == [3]
    assert run.options == [{"max_scanned_bytes": 4096}] and run.tables == ["yard.jobs"]
    run = ran()
    assert emptied(KNOWN, sql, run) and run.options == [{}]

    def refused(*_args, **_options):
        raise RuntimeError("not today")

    assert emptied(KNOWN, sql, refused) == [] == emptied(KNOWN, sql, None)
    # One level that cannot be counted leaves the next one to be.
    calls = []

    def once(*args, **options):
        calls.append(args)
        if len(calls) == 1:
            raise RuntimeError("not this one")
        return ran()(*args, **options)

    both = f"WITH a AS ({sql.replace('SUM(labour + paint)', 'labour + paint AS cost')}) " \
        "SELECT (SELECT SUM(cost) FROM a), SUM(labour + rig) FROM yard.jobs"  # fmt: skip
    assert [(e.rows, e.of) for e in emptied(KNOWN, both, once)] == [(2, 8)]


def test_the_rows_a_rule_leaves_out_are_not_counted_among_those_read():
    known = changed(jobs(kind={"excludes_rows_when": "sail"}), BOATS)
    executed: list[str] = []
    assert lost("SELECT SUM(labour + paint) FROM yard.jobs", known=known, executed=executed) == [
        ({"paint": 2}, 2, 6)
    ]
    assert "sail" in executed[0]


def test_a_field_read_as_a_column_of_its_own_is_found_by_its_name():
    sql = "SELECT SUM(labour + CAST(json_extract_scalar(note, '$.tow') AS DOUBLE)) FROM yard.jobs"
    assert lost(sql, known=with_field_columns(KNOWN), read=KNOWN) == [({"note.tow": 3}, 3, 8)]


def test_an_item_of_two_columns_names_those_that_are_empty():
    """Rigging times paint: both, each on its own rows; neither where the other alone is."""
    [one] = emptied(KNOWN, "SELECT SUM(labour + paint * rig) FROM yard.jobs", ran())
    assert [(i.written, [c.name for _, c in i.columns], i.rows) for i in one.items] == [
        ("jobs.paint * jobs.rig", ["paint", "rig"], 4)
    ]
    [one] = emptied(KNOWN, "SELECT SUM(labour + labour * rig) FROM yard.jobs", ran())
    assert [[c.name for _, c in i.columns] for i in one.items] == [["rig"]]


def test_a_row_with_no_item_at_all_has_lost_nothing():
    """The fourth job has neither paint nor rigging: nothing of it is left out."""
    assert lost("SELECT SUM(paint + rig) FROM yard.jobs") == [({"paint": 2, "rig": 1}, 3, 8)]
    # Whatever number stands in for one: given 0, it holds none of its own either.
    zero = "CASE WHEN rig IS NULL THEN 0 ELSE rig END"
    for given in ("COALESCE(rig, 0)", zero, "TRY_CAST(COALESCE(rig, 0) AS DOUBLE)"):
        assert lost(f"SELECT SUM(paint + {given}) FROM yard.jobs") == [({"paint": 2}, 2, 8)]


def test_the_most_lost_comes_first():
    sql = "SELECT SUM(labour + rig), SUM(labour + paint) FROM yard.jobs"
    assert [e.rows for e in emptied(KNOWN, sql, ran())] == [3, 2]


# What is told of them, and to whom.


def test_the_writer_is_told_the_rows_and_what_is_empty_in_its_own_terms():
    lost_ = emptied(KNOWN, "SELECT SUM(labour + paint + 2 * rig) FROM yard.jobs", ran())
    told = sent_back(KNOWN, lost_)
    assert told.startswith(LOST_SAID) and "읽은 8행 중 4행" in told
    assert "yard.jobs.paint (Paint cost) 3행; yard.jobs.rig (Rigging cost) 2행" in told
    assert "case" in told and "같은 스펙을" in told and "COALESCE" not in told
    written = sent_back(KNOWN, lost_, sql=True)
    assert "jobs.paint = yard.jobs.paint (Paint cost) 3행" in written
    assert "2 * jobs.rig = yard.jobs.rig (Rigging cost) 2행" in written
    assert "COALESCE" in written and "같은 SQL을" in written
    # An item is named as the value it is, without the cast or the sign it is read by.
    lost_ = emptied(KNOWN, "SELECT SUM(labour - (-CAST(paint AS BIGINT))) FROM yard.jobs", ran())
    assert "비어 있는 값: jobs.paint = " in sent_back(KNOWN, lost_, sql=True)


def test_a_count_of_no_row_is_told_by_its_table():
    sql = (
        "WITH a AS (SELECT boat_no, SUM(labour) AS l FROM yard.jobs GROUP BY boat_no), b AS "
        "(SELECT boat_no, COUNT(*) AS m FROM yard.boats GROUP BY boat_no) "
        "SELECT a.boat_no, a.l + b.m FROM a LEFT JOIN b ON b.boat_no = a.boat_no"
    )
    lost_ = emptied(KNOWN, sql, ran(), grouped=True)
    assert "b.m = yard.boats (Boats) 1행" in sent_back(KNOWN, lost_, sql=True)
    [note] = said(KNOWN, lost_)
    assert note.params == {"items": "Boats", "rows": "1", "of": "4"}


def many(*empty: tuple[int, int]):
    """The jobs many times over: `rows`, and those of them with no paint."""
    [(rows, bare)] = empty
    return {
        "yard.jobs": [
            (f"j{n}", "b1", "hull", 1.0, None if n < bare else 2.0, 3.0, None, None, None)
            for n in range(rows)
        ]
    }


@pytest.mark.parametrize("rows, bare, told", [(200, 2, True), (200, 1, False), (99, 1, True)])
def test_few_of_many_rows_are_said_by_the_answer_and_not_sent_back(rows, bare, told):
    sql = "SELECT SUM(labour + paint) FROM yard.jobs"
    lost_ = emptied(KNOWN, sql, ran(rows=many((rows, bare))))
    assert bool(sent_back(KNOWN, lost_)) is told
    [note] = said(KNOWN, lost_)
    assert note.code == "figure.rows_left_out"
    assert note.params == {"items": "Paint cost", "rows": str(bare), "of": str(rows)}


def test_no_more_than_two_sums_are_told_of_and_one_for_the_same_items():
    sql = (
        "SELECT SUM(labour + paint), SUM(CASE WHEN kind = 'hull' THEN labour + paint END), "
        "SUM(labour + rig), SUM(labour + paint + rig) FROM yard.jobs"
    )
    lost_ = emptied(KNOWN, sql, ran())
    assert len(lost_) == 4
    assert [n.params["items"] for n in said(KNOWN, lost_)] == [
        "Paint cost, Rigging cost",
        "Paint cost",
    ]
    assert sent_back(KNOWN, lost_).count("- 읽은") == 2
    assert said(KNOWN, []) == [] and sent_back(KNOWN, []) == ""
    # Two of the same items: the one of the more rows, for both.
    sql = sql.replace(", SUM(labour + rig), SUM(labour + paint + rig)", "")
    lost_ = emptied(KNOWN, sql, ran())
    assert len(lost_) == 2
    assert [n.params for n in said(KNOWN, lost_)] == [
        {"items": "Paint cost", "rows": "3", "of": "8"}
    ]
    assert sent_back(KNOWN, lost_).count("- 읽은") == 1


def test_a_column_of_two_items_is_named_once():
    lost_ = emptied(KNOWN, "SELECT SUM(labour + rig + 2 * rig) FROM yard.jobs", ran())
    assert [n.params["items"] for n in said(KNOWN, lost_)] == ["Rigging cost"]
