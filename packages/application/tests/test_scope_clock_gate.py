from types import SimpleNamespace

from application.questions.newest_data import NewestData


def test_data_clock_refresh_is_lazy_and_reused_after_execution_requests_it():
    reads = []
    owner = SimpleNamespace(
        _newest_due=lambda *_: True,
        _newest=lambda *args: reads.append(args) or {"table": {"date": "2026-10-30"}},
    )
    snapshot = SimpleNamespace(version=1, tables=[SimpleNamespace(id="table")])
    measured = NewestData._measured_beside(owner, "project", snapshot, {})
    assert reads == []
    assert measured() == {"table": {"date": "2026-10-30"}}
    assert measured() == {"table": {"date": "2026-10-30"}}
    assert reads == [("project", snapshot)]
