import pytest

from adapters.warehouse.athena import run_query
from core.analysis.athena import AthenaTarget


class Athena:
    """A query that keeps running and reading more with every look."""

    def __init__(self):
        self.looks = 0
        self.stopped: list[str] = []

    def start_query_execution(self, **_):
        return {"QueryExecutionId": "q1"}

    def get_query_execution(self, QueryExecutionId):
        self.looks += 1
        return {
            "QueryExecution": {
                "Status": {"State": "RUNNING"},
                "Statistics": {"DataScannedInBytes": self.looks * 4 * 1024**3},
            }
        }

    def stop_query_execution(self, QueryExecutionId):
        self.stopped.append(QueryExecutionId)


class Session:
    def __init__(self, athena):
        self.athena = athena

    def client(self, name):
        return self.athena


class GoesOn(Athena):
    """Once stopped, it reads on for two looks, then says it was cancelled."""

    def get_query_execution(self, QueryExecutionId):
        looked = super().get_query_execution(QueryExecutionId)
        if self.stopped and self.looks >= 5:
            looked["QueryExecution"]["Status"]["State"] = "CANCELLED"
        return looked


def test_a_query_scanning_past_its_cap_is_stopped_while_it_runs_and_says_what_was_billed():
    from core.analysis.athena import ScanStopped

    athena = GoesOn()
    target = AthenaTarget(workgroup="primary", output_location="s3://r/")
    with pytest.raises(ScanStopped, match="스캔 상한") as stopped:
        run_query(Session(athena), target, "SELECT 1", poll_s=0, max_scanned_bytes=10 * 1024**3)
    # Stopped on the look that saw 12 GB, not left to finish; what it said it scanned once
    # it ended is what is billed (2026-10-06: 15.5 GB seen at the stop, 66.0 GB billed).
    assert athena.stopped == ["q1"]
    assert stopped.value.scanned_bytes == 5 * 4 * 1024**3
    assert stopped.value.billing_known


def test_a_stopped_query_that_does_not_end_says_the_most_seen_by_the_deadline(monkeypatch):
    from adapters.warehouse import athena as module
    from core.analysis.athena import ScanStopped

    clock = [0.0]
    monkeypatch.setattr(module, "_now", lambda: clock[0])
    monkeypatch.setattr(module, "_sleep", lambda s: clock.__setitem__(0, clock[0] + 10))
    athena = Athena()  # never says it ended
    target = AthenaTarget(workgroup="primary", output_location="s3://r/")
    with pytest.raises(ScanStopped) as stopped:
        run_query(
            Session(athena),
            target,
            "SELECT 1",
            poll_s=0,
            max_scanned_bytes=10 * 1024**3,
            timeout_s=10_000,
        )
    assert stopped.value.scanned_bytes == athena.looks * 4 * 1024**3 > 12 * 1024**3
    assert not stopped.value.billing_known


class Finished(Athena):
    """A query that succeeded with `rows` result rows, in pages of 3."""

    def __init__(self, rows, info=None):
        super().__init__()
        self.rows = rows
        self.info = info or [{"Name": "n"}]

    def get_query_execution(self, QueryExecutionId):
        return {"QueryExecution": {"Status": {"State": "SUCCEEDED"}, "Statistics": {}}}

    def get_paginator(self, operation):
        rows = [["n"]] + [[str(i)] for i in range(self.rows)]
        info = self.info

        class Pages:
            def paginate(self, **_):
                for start in range(0, len(rows), 3):
                    yield {
                        "ResultSet": {
                            "ResultSetMetadata": {"ColumnInfo": info},
                            "Rows": [
                                {"Data": [{"VarCharValue": v} for v in r]}
                                for r in rows[start : start + 3]
                            ],
                        }
                    }

        return Pages()


def test_a_result_cut_at_its_row_limit_says_so_and_a_whole_one_fails_loudly(caplog):
    from core.analysis.athena import QueryTruncated

    target = AthenaTarget(workgroup="primary", output_location="s3://r/")
    sql = 'SELECT n FROM "db"."users"'
    exact = run_query(Session(Finished(5)), target, sql, max_rows=5)
    assert (len(exact.rows), exact.truncated) == (5, False)
    cut = run_query(Session(Finished(6)), target, sql, max_rows=5)
    assert (len(cut.rows), cut.truncated) == (5, True)
    # An analysis query needs every row: a cut one is no answer.
    with pytest.raises(QueryTruncated, match="5행"):
        run_query(Session(Finished(6)), target, sql, max_rows=5, whole=True)
    assert "db.users" in caplog.text


class Clock:
    """The time a poll sees: advanced only by its waits."""

    def __init__(self):
        self.now = 0.0
        self.waits: list[float] = []

    def sleep(self, seconds):
        self.waits.append(round(seconds, 4))
        self.now += seconds


class Lasting(Finished):
    """A query that runs `seconds` by the clock, then succeeds; `throttled` looks first
    turned away by the account's API quota."""

    def __init__(self, clock, seconds, throttled=0):
        super().__init__(rows=1)
        self.clock, self.seconds, self.throttled = clock, seconds, throttled

    def get_query_execution(self, QueryExecutionId):
        from botocore.exceptions import ClientError

        self.looks += 1
        if self.throttled:
            self.throttled -= 1
            raise ClientError({"Error": {"Code": "ThrottlingException"}}, "GetQueryExecution")
        done = self.clock.now >= self.seconds
        state = "SUCCEEDED" if done else "RUNNING"
        return {"QueryExecution": {"Status": {"State": state}, "Statistics": {}}}


def polled(monkeypatch, seconds, throttled=0):
    from adapters.warehouse import athena as module

    clock = Clock()
    monkeypatch.setattr(module, "_sleep", clock.sleep)
    monkeypatch.setattr(module, "_now", lambda: clock.now)
    athena = Lasting(clock, seconds, throttled)
    target = AthenaTarget(workgroup="primary", output_location="s3://r/")
    run_query(Session(athena), target, "SELECT 1")
    return athena.looks, clock.waits


def test_a_short_query_is_looked_at_soon_and_a_long_one_no_oftener_than_a_second(monkeypatch):
    # A plan that takes half a second: looked at 0.2 and 0.5 s after it started.
    looks, waits = polled(monkeypatch, 0.5)
    assert (looks, waits) == (3, [0.2, 0.3])
    # A query of thirty seconds: the waits grow to a second and stay there.
    looks, waits = polled(monkeypatch, 30)
    assert waits[:5] == [0.2, 0.3, 0.45, 0.675, 1.0] and set(waits[5:]) == {1.0}
    # 34 looks in all (1.625 s of growing waits, then 29 of a second), three more than a
    # fixed second's 31.
    assert looks == 34 and sum(waits) >= 30


def test_a_look_the_quota_turns_away_waits_twice_as_long_and_the_query_is_still_read(
    monkeypatch,
):
    looks, waits = polled(monkeypatch, 0.5, throttled=2)
    # Turned away twice (0.4 s, then 0.8 s), then read done.
    assert waits[:2] == [0.4, 0.8] and looks == 3


def test_a_result_says_each_columns_type_a_decimal_with_its_scale():
    target = AthenaTarget(workgroup="primary", output_location="s3://r/")
    info = [{"Name": "n", "Type": "decimal", "Precision": 38, "Scale": 2}]
    found = run_query(Session(Finished(1, info)), target, "SELECT 1")
    assert found.types == ("decimal(38,2)",)
    plain = run_query(Session(Finished(1, [{"Name": "n", "Type": "bigint"}])), target, "SELECT 1")
    assert plain.types == ("bigint",)
    # A result not told its types says none.
    assert run_query(Session(Finished(1)), target, "SELECT 1").types == ("",)


class Valued(Finished):
    """A query that succeeded with the given rows of values, as the engine wrote them."""

    def __init__(self, values, info):
        super().__init__(len(values), info)
        self.values = values

    def get_paginator(self, operation):
        rows = [[c["Name"] for c in self.info], *self.values]
        info = self.info

        class Pages:
            def paginate(self, **_):
                yield {
                    "ResultSet": {
                        "ResultSetMetadata": {"ColumnInfo": info},
                        "Rows": [{"Data": [{"VarCharValue": v} for v in r]} for r in rows],
                    }
                }

        return Pages()


def test_a_float_the_engine_wrote_with_an_exponent_reads_in_plain_digits():
    target = AthenaTarget(workgroup="primary", output_location="s3://r/")
    info = [
        {"Name": "total", "Type": "double"},
        {"Name": "share", "Type": "real"},
        {"Name": "code", "Type": "varchar"},
    ]
    values = [
        ["2.935867722065041E7", "1.0E-5", "1E5"],
        ["9805009.748103876", "0.25", "A1"],
        ["-1.2E7", None, "2.5E3"],
        ["1.0E7", "NaN", ""],
    ]
    found = run_query(Session(Valued(values, info)), target, "SELECT 1")
    assert found.rows == [
        # Its exact value, every digit the engine wrote.
        ["29358677.22065041", "0.00001", "1E5"],
        # A float written plain already, and text, are as they were.
        ["9805009.748103876", "0.25", "A1"],
        ["-12000000", None, "2.5E3"],
        ["10000000", "NaN", ""],
    ]


def test_a_number_past_its_exponent_limit_is_written_as_given():
    from core.literals import plain_number

    assert plain_number("1.7976931348623157E308") == "1.7976931348623157E308"
    assert plain_number("4.9E-324") == "4.9E-324"
    assert plain_number("0.0E0") == "0"
    assert plain_number(" 1.5e2 ") == "150"
    assert plain_number("12") == "12" and plain_number(None) is None


def test_a_query_stopped_at_its_time_says_what_was_billed(monkeypatch):
    """Every byte a query we started scanned is charged: one stopped at its timeout too."""
    from adapters.warehouse import athena as module

    clock = [0.0]
    monkeypatch.setattr(module, "_now", lambda: clock[0])
    monkeypatch.setattr(module, "_sleep", lambda s: clock.__setitem__(0, clock[0] + 1))
    athena = GoesOn()
    target = AthenaTarget(workgroup="primary", output_location="s3://r/")
    with pytest.raises(module.QueryFailed, match="timed out") as stopped:
        run_query(Session(athena), target, "SELECT 1", poll_s=0, timeout_s=2.5)
    assert athena.stopped == ["q1"]
    # Seen at 16 GiB when its time ran out (the 4th look); billed once cancelled, a look on.
    assert stopped.value.scanned_bytes == 5 * 4 * 1024**3


class FailedAfterReading(Athena):
    def get_query_execution(self, QueryExecutionId):
        return {
            "QueryExecution": {
                "Status": {"State": "FAILED", "StateChangeReason": "HIVE_BAD_DATA: x"},
                "Statistics": {"DataScannedInBytes": 7 * 1024**3},
            }
        }


def test_a_query_that_failed_after_reading_says_what_it_scanned():
    from core.analysis.athena import QueryFailed

    target = AthenaTarget(workgroup="primary", output_location="s3://r/")
    with pytest.raises(QueryFailed, match="HIVE_BAD_DATA") as failed:
        run_query(Session(FailedAfterReading()), target, "SELECT 1", poll_s=0)
    assert failed.value.scanned_bytes == 7 * 1024**3
