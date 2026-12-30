"""Every row of a result handed over as it is read (adapters.warehouse.athena.hand_over): from the
file Athena left it in, or by its own reads where there is no such file, never held here."""

import io
from collections.abc import Iterator

import pytest
from botocore.exceptions import ClientError, ReadTimeoutError
from botocore.response import StreamingBody

from adapters.warehouse import athena as module
from adapters.warehouse.athena import hand_over
from core.analysis.athena import (
    AthenaTarget,
    QueryFailed,
    QueryResult,
    QueryTimedOut,
    QueryTruncated,
    RowsRefused,
    ScanStopped,
    handing,
)
from core.stopping import Cancelled

TARGET = AthenaTarget(workgroup="primary", output_location="s3://results/athena/")
INFO = [
    {"Name": "d0", "Type": "varchar"},
    {"Name": "m0", "Type": "bigint"},
    {"Name": "m1", "Type": "decimal", "Precision": 38, "Scale": 9},
    {"Name": "m2", "Type": "double"},
]
# As Athena writes it: every value in quotes, and nothing at all where it is NULL.
FILE = (
    '"d0","m0","m1","m2"\n'
    '"plain","9223372036854775807","12345678901234567890.123456789","2.935867722065041E7"\n'
    '"a, ""quoted"" one","-1","0.100000000","1.0E-5"\n'
    '"two\nlines\r\nand \rmore",,,"NaN"\n'
    ',"0","0.000000000",\n'
    '"","0","0.000000000","0.0"\n'
    '"한글","0","0.000000000","0.0"\n'
)
ROWS = [
    ["plain", "9223372036854775807", "12345678901234567890.123456789", "29358677.22065041"],
    ['a, "quoted" one', "-1", "0.100000000", "0.00001"],
    ["two\nlines\r\nand \rmore", None, None, "NaN"],
    [None, "0", "0.000000000", None],
    ["", "0", "0.000000000", "0.0"],
    ["한글", "0", "0.000000000", "0.0"],
]


class Athena:
    """A query that succeeded, its result in `file` and by GetQueryResults."""

    def __init__(self, *, file=FILE, rows=ROWS, info=INFO, location="s3://results/athena/q1.csv"):
        self.file, self.rows, self.info = file, rows, info
        self.kept = {"OutputLocation": location}
        self.states = ["SUCCEEDED"]
        self.stopped: list[str] = []
        self.read: list[str] = []
        self.denied = False

    # The session's clients: one stand-in for both.
    def client(self, name):
        return self

    def start_query_execution(self, **_):
        return {"QueryExecutionId": "q1"}

    def get_query_execution(self, QueryExecutionId):
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return {
            "QueryExecution": {
                "Status": {"State": "CANCELLED" if self.stopped else state},
                "Statistics": {"DataScannedInBytes": 700},
                "ResultConfiguration": self.kept,
            }
        }

    def stop_query_execution(self, QueryExecutionId):
        self.stopped.append(QueryExecutionId)

    def _page(self, rows):
        return {
            "ResultSet": {
                "ResultSetMetadata": {"ColumnInfo": self.info},
                "Rows": [
                    {"Data": [{} if v is None else {"VarCharValue": v} for v in r]} for r in rows
                ],
            }
        }

    def get_query_results(self, QueryExecutionId, MaxResults):
        assert MaxResults == 1
        self.read.append("columns")
        return self._page([[c["Name"] for c in self.info]])

    def get_paginator(self, operation):
        self.read.append("pages")
        return self

    def paginate(self, QueryExecutionId) -> Iterator[dict]:
        whole = [[c["Name"] for c in self.info], *self.rows]
        for start in range(0, len(whole), 2):
            yield self._page(whole[start : start + 2])

    def get_object(self, Bucket, Key):
        self.read.append(f"{Bucket}/{Key}")
        if self.denied:
            raise ClientError({"Error": {"Code": "AccessDenied"}}, "GetObject")
        body = self.file.encode()
        return {"Body": StreamingBody(io.BytesIO(body), len(body))}


class Taken:
    def __init__(self):
        self.columns: list[str] | None = None
        self.types: tuple[str, ...] = ()
        self.rows: list[list[str | None]] = []

    def begin(self, columns, types):
        assert self.columns is None and not self.rows
        self.columns, self.types = columns, types

    def take(self, row):
        assert self.columns is not None
        self.rows.append(row)


def test_every_row_is_read_from_the_file_the_engine_left_as_it_was_written():
    athena, taken = Athena(), Taken()
    found = hand_over(athena, TARGET, "SELECT 1", taken)
    assert taken.rows == ROWS
    assert taken.columns == ["d0", "m0", "m1", "m2"]
    assert taken.types == ("varchar", "bigint", "decimal(38,9)", "double")
    # The rows are nobody's to hold: what is said of them is.
    assert found.rows == [] and found.columns == taken.columns and found.types == taken.types
    assert (found.scanned_bytes, found.billing_known) == (700, True)
    assert athena.read == ["columns", "results/athena/q1.csv"]


@pytest.mark.parametrize("why", ["denied", "managed", "encrypted"])
def test_a_result_with_no_file_to_read_is_read_by_the_engines_own_calls(why):
    def with_last(*values):
        return [[*row[:3], value] for row, value in zip(ROWS, values, strict=True)]

    athena = Athena(rows=with_last("2.9E7", "1", "2", "3", "4", None))
    if why == "denied":
        athena.denied = True
    elif why == "managed":
        athena.kept = {}
    else:
        athena.kept["EncryptionConfiguration"] = {"EncryptionOption": "CSE_KMS"}
    taken = Taken()
    hand_over(athena, TARGET, "SELECT 1", taken)
    assert taken.rows == with_last("29000000", "1", "2", "3", "4", None)
    assert athena.read[-1] == "pages"


def test_a_row_of_one_null_is_an_empty_line():
    athena = Athena(file='"d0"\n"a"\n\n""\n', info=INFO[:1])
    taken = Taken()
    hand_over(athena, TARGET, "SELECT 1", taken)
    assert taken.rows == [["a"], [None], [""]]


def test_a_value_longer_than_the_readers_own_limit_is_read_whole_and_the_limit_put_back():
    import csv

    before = csv.field_size_limit()
    long = "x" * (before + 1)
    athena, taken = Athena(file=f'"d0"\n"{long}"\n', info=INFO[:1]), Taken()
    hand_over(athena, TARGET, "SELECT 1", taken)
    assert taken.rows == [[long]]
    assert csv.field_size_limit() == before


def test_an_empty_result_has_its_columns_and_no_row():
    athena, taken = Athena(file='"d0","m0","m1","m2"\n'), Taken()
    hand_over(athena, TARGET, "SELECT 1", taken)
    assert taken.columns == ["d0", "m0", "m1", "m2"] and taken.rows == []


def test_a_stop_is_heard_while_the_rows_are_read_and_says_what_was_billed(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(module, "_now", lambda: clock.__setitem__(0, clock[0] + 1) or clock[0])
    athena, taken = Athena(), Taken()
    with pytest.raises(Cancelled) as stopped:
        hand_over(athena, TARGET, "SELECT 1", taken, stopped=lambda: bool(taken.rows))
    assert 0 < len(taken.rows) < len(ROWS)
    assert stopped.value.scanned_bytes == 700


def test_a_file_that_ends_before_its_time_is_no_result():
    class Broken(io.RawIOBase):
        def __init__(self):
            self.left = [FILE.encode()[:120]]

        def readable(self):
            return True

        def readinto(self, buffer):
            if not self.left:
                raise ReadTimeoutError(endpoint_url="https://results")
            chunk = self.left.pop()
            buffer[: len(chunk)] = chunk
            return len(chunk)

    athena = Athena()
    athena.get_object = lambda **_: {"Body": Broken()}
    with pytest.raises(QueryFailed, match="could not be read") as failed:
        hand_over(athena, TARGET, "SELECT 1", Taken())
    assert failed.value.transient and failed.value.scanned_bytes == 700


def test_a_query_past_its_time_or_its_cap_hands_nothing_over(monkeypatch):
    monkeypatch.setattr(module, "_sleep", lambda _s: None)
    slow, taken = Athena(), Taken()
    slow.states = ["RUNNING"]
    with pytest.raises(QueryTimedOut):
        hand_over(slow, TARGET, "SELECT 1", taken, timeout_s=-1)
    wide = Athena()
    wide.states = ["RUNNING"]
    with pytest.raises(ScanStopped):
        hand_over(wide, TARGET, "SELECT 1", taken, max_scanned_bytes=600)
    assert slow.stopped == wide.stopped == ["q1"]
    assert taken.columns is None and taken.rows == []


class Full(Taken):
    def take(self, row):
        raise RowsRefused("no more")


def test_who_takes_the_rows_may_refuse_them_the_file_is_let_go_and_the_query_billed():
    athena, closed = Athena(), []
    body = StreamingBody(io.BytesIO(FILE.encode()), len(FILE.encode()))
    close = body.close
    body.close = lambda: closed.append(True) or close()
    athena.get_object = lambda **_: {"Body": body}
    with pytest.raises(RowsRefused, match="no more") as refused:
        hand_over(athena, TARGET, "SELECT 1", Full())
    assert closed
    assert (refused.value.scanned_bytes, refused.value.billing_known) == (700, True)
    # And by one that holds the rows it hands over.
    held = QueryResult(["a"], [["1"]], 5)
    with pytest.raises(RowsRefused) as refused:
        handing(lambda sql: held, Full())("SELECT 1")
    assert refused.value.scanned_bytes == 5 and not refused.value.transient


def test_a_query_that_holds_its_rows_hands_them_over_alike():
    taken = Taken()
    held = QueryResult(["a"], [["1"], ["2"]], 5, types=("bigint",))
    found = handing(lambda sql: held, taken)("SELECT 1")
    assert taken.rows == [["1"], ["2"]] and taken.types == ("bigint",)
    assert found.rows == [] and found.scanned_bytes == 5
    # Cut at what it may hold, it is no whole result.
    cut = QueryResult(["a"], [["1"]], 5, truncated=True)
    with pytest.raises(QueryTruncated):
        handing(lambda sql: cut, Taken())("SELECT 1")
