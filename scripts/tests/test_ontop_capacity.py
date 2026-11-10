import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
try:
    from ontop_capacity import report
finally:
    sys.path.pop(0)


def test_preparation_does_not_become_a_cold_translation_or_inflate_its_latency():
    events = [
        {
            "event": "ontop.request",
            "project": "one",
            "phase": "prepare",
            "cold": True,
            "wait_seconds": 4,
            "seconds": 40,
            "rss_bytes": 200,
        },
        {
            "event": "ontop.request",
            "project": "one",
            "phase": "translate",
            "cold": False,
            "wait_seconds": 0.1,
            "seconds": 0.5,
            "rss_bytes": 210,
        },
        {
            "event": "ontop.request",
            "project": "two",
            "cold": True,
            "wait_seconds": 3,
            "seconds": 2,
        },
        {"event": "ontop.request", "phase": "unknown"},
    ]
    got = report([json.dumps(event) for event in events])
    assert got["requests"] == 2 and got["preparations"] == 1
    assert got["legacy_requests"] == 1 and got["unknown_phase_requests"] == 1
    assert got["cold_requests"] == 1 and got["project_switches"] == 1
    assert got["warm_request_p95_seconds"] == 0.5
    assert got["preparation_p95_seconds"] == 44
    assert got["acquire_p95_seconds"] == 3
    assert got["max_observed_rss_bytes"] == 210


def test_empty_logs_are_unmeasured_not_zero_latency():
    got = report(["not an event", "{}"])
    assert got["requests"] == got["preparations"] == 0
    assert got["preparation_p95_seconds"] is None
    assert got["warm_request_p95_seconds"] is None
