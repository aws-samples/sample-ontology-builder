"""query/scan_estimate.py: what a query scans, from its SQL and the knowledge's sizes. A
read keeps the partitions its select's key bounds keep; a rule's parent read on the
counted row's own day keeps the days the query's own bounds keep; a columnar table counts
the columns read (measured), any other the whole partition (an upper bound)."""

import sys
from pathlib import Path

from knoria_core.knowledge.model import ColumnKnowledge, TableKnowledge
from knoria_core.query.scan_estimate import estimate, fits

sys.path.insert(0, str(Path(__file__).parent))
from oracle.generator import RandomChooser, world

GB = 1024**3


def table(name: str, role: str = "event", **more) -> TableKnowledge:
    return TableKnowledge(
        id=f"dw.{name}",
        source_id="s",
        database="dw",
        name=name,
        role=role,
        temporal_partition_keys=["dt"],
        earliest_partition={"dt": "2026-01-01"},
        latest_partition={"dt": "2026-07-31"},
        columns=[
            ColumnKnowledge(name="dt", type="string", role="time", partition_key=True),
            ColumnKnowledge(name="uid", type="string", role="identifier"),
            ColumnKnowledge(name="amt", type="double", role="measure"),
            ColumnKnowledge(name="memo", type="string", role="attribute"),
        ],
        **more,
    )


SALES = table(
    "sales", column_bytes={"dt": 0, "uid": GB, "amt": 2 * GB, "memo": 50 * GB}, scan_floor=0.5
)
FLAGS = table("flags", role="snapshot", partition_bytes=10 * GB)
SNAPSHOT = world(RandomChooser(0)).snapshot.model_copy(
    update={"tables": [SALES, FLAGS], "joins": [], "metrics": []}
)
SQL = (
    "SELECT SUM(t0.amt) FROM dw.sales AS t0 WHERE t0.dt BETWEEN '2026-07-01' AND '2026-07-12'"
    " AND NOT EXISTS (SELECT 1 FROM dw.flags AS p WHERE p.uid = t0.uid AND p.dt = t0.dt)"
)


def test_a_read_keeps_its_key_s_days_and_counts_the_columns_it_reads():
    found = estimate(SNAPSHOT, SQL)
    sales, flags = found.reads
    assert (sales.partitions, sales.measured) == (12, True)
    assert sales.bytes == 12 * (GB + 2 * GB)  # uid and amt read; memo not
    # The rule's parent, read on each counted row's day: the same 12 days, upper bound.
    assert (flags.partitions, flags.measured, flags.bytes) == (12, False, 120 * GB)
    assert sales.by_days and flags.by_days  # kept by days, measured or not
    assert found.refusing_bytes == 18 * GB  # 36 GB times its validated floor, 0.5


def test_what_fits_is_said_from_the_validated_reads():
    assert fits(estimate(SNAPSHOT, SQL), 9 * GB) == 6  # 1.5 GB a day, sure
    assert fits(estimate(SNAPSHOT, SQL), GB) is None  # not one day


def test_a_key_bound_not_read_counts_every_partition_and_refuses_nothing():
    on = "SELECT SUM(t0.amt) FROM dw.sales AS t0 WHERE "
    for where in (
        "(t0.dt BETWEEN '2026-07-01' AND '2026-07-03' OR t0.dt = '2026-07-20')",  # OR
        "date(substr(t0.dt, 1, 10)) = DATE '2026-07-01'",  # a function on the key
        "t0.dt IN ('2026-07-01', upper('x'))",  # a list not all days
    ):
        [read] = estimate(SNAPSHOT, on + where).reads
        assert read.partitions == 212 and not read.measured, where  # 01-01..07-31
        assert estimate(SNAPSHOT, on + where).refusing_bytes == 0


def test_sql_that_does_not_parse_refuses_nothing():
    found = estimate(SNAPSHOT, "SELECT FROM WHERE (((")
    assert found.unparsed and found.refusing_bytes == 0


def test_a_read_of_every_partition_is_not_said_to_fit_a_narrower_period():
    every = "SELECT SUM(t0.amt) FROM dw.sales AS t0"
    found = estimate(SNAPSHOT, every)
    [read] = found.reads
    assert read.partitions == 212 and not read.by_days
    assert fits(found, 9 * GB) is None  # a narrower period reads as much


def test_a_key_s_bounds_are_its_days_whichever_way_they_are_written():
    """`< 08-01` is to 07-31, the form a month is most often written in: read, not taken
    for every partition (2026-10-05: an exclusive bound counted all 212 days, unmeasured,
    so the cost cap did not hold the read)."""

    def days(where):
        r = estimate(SNAPSHOT, f"SELECT SUM(t0.amt) FROM dw.sales AS t0 WHERE {where}").reads[0]
        return r.start, r.end, r.partitions, r.measured

    from datetime import date

    july = (date(2026, 7, 1), date(2026, 7, 31), 31, True)
    assert days("t0.dt >= '2026-07-01' AND t0.dt < '2026-08-01'") == july
    assert days("t0.dt > '2026-06-30' AND t0.dt <= '2026-07-31'") == july
    assert days("t0.dt BETWEEN '2026-07-01' AND '2026-07-31'") == july
    assert days("t0.dt >= DATE '2026-07-01' AND t0.dt < DATE '2026-08-01'") == july
    # An open end is the table's own (its first or newest partition).
    assert days("t0.dt >= '2026-07-20'") == (date(2026, 7, 20), date(2026, 7, 31), 12, True)


def test_a_measuring_read_keeps_its_estimate_one_table_s_by_its_columns_and_its_digest():
    """A table's scan_floor is read from its measuring reads: of one table, estimated by
    its columns' bytes, one sample per distinct SQL text."""
    from knoria_core.query.scan_estimate import read_estimate

    one = "SELECT SUM(amt) FROM dw.sales WHERE dt BETWEEN '2026-07-01' AND '2026-07-12'"
    read = read_estimate(SNAPSHOT, one)
    assert (read.table, read.measured, read.bytes) == ("dw.sales", True, 12 * 2 * GB)
    assert read_estimate(SNAPSHOT, one).sql_digest == read.sql_digest
    other = one.replace("07-12", "07-13")
    assert read_estimate(SNAPSHOT, other).sql_digest != read.sql_digest
    # Two tables, one of them whole: no one table's sample, not by its columns.
    both = read_estimate(SNAPSHOT, SQL)
    assert (both.table, both.measured, both.bytes) == (None, False, 36 * GB + 120 * GB)
    # A table of no size: nothing estimated; SQL that does not parse: nothing either.
    blind = SNAPSHOT.model_copy(update={"tables": [table("sales")]})
    assert read_estimate(blind, one).bytes is None
    assert read_estimate(SNAPSHOT, "SELECT FROM WHERE").bytes is None


def test_an_upper_bound_is_the_partitions_kept_whole_as_often_as_each_is_read():
    """Never the columns' bytes (a columnar read scans by more than its columns); a key
    bounded only by another row's, every partition; a CTE named twice, read twice; a
    table of no size, of no partition count, or outside the knowledge, no bound."""
    from knoria_core.query.scan_estimate import upper_bound

    sized = SNAPSHOT.model_copy(
        update={"tables": [SALES.model_copy(update={"partition_bytes": 4 * GB}), FLAGS]}
    )
    # Sales, 12 days whole (not its measured columns); flags, read on the counted row's
    # day: every one of its 212 partitions.
    assert upper_bound(sized, SQL) == 12 * 4 * GB + 212 * 10 * GB
    twice = (
        "WITH f AS (SELECT uid FROM dw.flags WHERE dt = '2026-07-31') "
        "SELECT * FROM f AS a JOIN f AS b ON a.uid = b.uid"
    )
    assert upper_bound(sized, twice) == 2 * 10 * GB
    assert upper_bound(SNAPSHOT, SQL) is None  # sales has no partition_bytes
    assert upper_bound(sized, "SELECT * FROM dw.elsewhere WHERE dt = '2026-07-31'") is None
    no_first = sized.model_copy(
        update={"tables": [FLAGS.model_copy(update={"earliest_partition": {}})]}
    )
    assert upper_bound(no_first, "SELECT * FROM dw.flags") is None
    assert upper_bound(sized, "SELECT FROM WHERE") is None
