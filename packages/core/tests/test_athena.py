import pytest

from knoria_core.analysis.athena import AthenaTarget, QueryFailed, run_query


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


def test_a_query_scanning_past_its_cap_is_stopped_while_it_runs():
    athena = Athena()
    target = AthenaTarget(workgroup="primary", output_location="s3://r/")
    with pytest.raises(QueryFailed, match="스캔 상한"):
        run_query(Session(athena), target, "SELECT 1", poll_s=0, max_scanned_bytes=10 * 1024**3)
    # Stopped on the look that saw 12 GB, not left to finish.
    assert athena.stopped == ["q1"] and athena.looks == 3


class Finished(Athena):
    """A query that succeeded with `rows` result rows, in pages of 3."""

    def __init__(self, rows):
        super().__init__()
        self.rows = rows

    def get_query_execution(self, QueryExecutionId):
        return {"QueryExecution": {"Status": {"State": "SUCCEEDED"}, "Statistics": {}}}

    def get_paginator(self, operation):
        rows = [["n"]] + [[str(i)] for i in range(self.rows)]

        class Pages:
            def paginate(self, **_):
                for start in range(0, len(rows), 3):
                    yield {
                        "ResultSet": {
                            "ResultSetMetadata": {"ColumnInfo": [{"Name": "n"}]},
                            "Rows": [
                                {"Data": [{"VarCharValue": v} for v in r]}
                                for r in rows[start : start + 3]
                            ],
                        }
                    }

        return Pages()


def test_a_result_cut_at_its_row_limit_says_so_and_a_whole_one_fails_loudly(caplog):
    from knoria_core.analysis.athena import QueryTruncated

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
