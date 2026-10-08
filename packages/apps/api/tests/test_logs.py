import json
import logging

from adapters.execution.logs import JsonLines


def test_a_log_is_one_json_line_with_what_happened(caplog):
    record = logging.LogRecord("knoria", logging.INFO, __file__, 1, "request", None, None)
    record.route, record.status, record.ms = "/projects/{project_id}/questions", 202, 41
    line = json.loads(JsonLines().format(record))
    assert line == {
        "level": "INFO",
        "logger": "knoria",
        "message": "request",
        "route": "/projects/{project_id}/questions",
        "status": 202,
        "ms": 41,
    }
    try:
        raise ValueError("no such table")
    except ValueError:
        import sys

        failed = logging.LogRecord(
            "knoria", logging.ERROR, __file__, 1, "run failed", None, sys.exc_info()
        )
    said = json.loads(JsonLines().format(failed))
    assert said["error"] == "ValueError: no such table" and "Traceback" in said["trace"]


def test_each_request_is_logged_by_its_route_not_its_ids(client, as_user, caplog):
    caplog.set_level(logging.INFO, logger="knoria_api.app")
    project = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    client.get(f"/projects/{project}/sources", headers=as_user("alice"))
    [listed] = [
        r for r in caplog.records if getattr(r, "route", "") == "/projects/{project_id}/sources"
    ]
    assert (listed.status, listed.method, listed.project) == (200, "GET", project)
