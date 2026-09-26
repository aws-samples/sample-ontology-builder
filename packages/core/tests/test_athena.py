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
