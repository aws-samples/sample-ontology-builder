import json
import logging
import sys

import pytest
from pydantic import BaseModel, ValidationError, field_validator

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


class Draft(BaseModel):
    synonyms: list[str]
    name: str
    counts: dict[str, int]

    @field_validator("name")
    @classmethod
    def _free(cls, name: str) -> str:
        raise ValueError(f"{name} is taken")


# What the model wrote (BIRD-Interact museum_4's synonyms, written as one text): kept out of
# the lines that raise, whose source a traceback quotes.
WRITTEN = {
    "synonyms": "Conservation Budget Crisis",
    "name": "Budget Crisis Fund",
    "counts": {"Crisis Room 7": "seven hundred"},
}
TEXTS = ("Conservation Budget Crisis", "Budget Crisis Fund", "Crisis Room 7", "seven hundred")
FAILURES = (
    "3 validation errors: synonyms [type=list_type]; name [type=value_error]; "
    "counts.<field> [type=int_parsing]"
)


def logged() -> dict:
    """The JSON line of `log.exception("run failed")` in the handler running it."""
    record = logging.LogRecord(
        "knoria", logging.ERROR, __file__, 1, "run failed", None, sys.exc_info()
    )
    return json.loads(JsonLines().format(record))


def test_a_validation_error_is_logged_by_its_fields_and_kinds_never_what_was_written():
    """Its message quotes each input (`input_value=...`, a validator's words): a term's
    synonyms, a key the model wrote. Said by where and how each check failed, the trace
    keeping its frames."""
    try:
        Draft.model_validate(WRITTEN)
    except ValidationError:
        line = logged()
    assert not [text for text in TEXTS if text in line["error"] + line["trace"]]
    assert line["error"] == f"ValidationError: {FAILURES}"
    assert line["trace"].startswith("Traceback (most recent call last):\n")
    assert "Draft.model_validate(WRITTEN)" in line["trace"]
    assert line["trace"].endswith(f"pydantic_core._pydantic_core.ValidationError: {FAILURES}\n")


def validated_then_unheld() -> None:
    # A ValidationError pydantic raises while another is handled carries no context (it is
    # shown alone): the context here is another error, raised while handling one, no `from`.
    try:
        Draft.model_validate(WRITTEN)
    except ValidationError:
        raise LookupError("no draft held")  # noqa: B904


def validated_for_a_run() -> None:
    try:
        Draft.model_validate(WRITTEN)
    except ValidationError as invalid:
        raise RuntimeError("the draft was not read") from invalid


def validated_in_a_group() -> None:
    try:
        Draft.model_validate(WRITTEN)
    except ValidationError as invalid:
        raise ExceptionGroup("drafts", [invalid]) from None


@pytest.mark.parametrize(
    ("raised", "error", "chained"),
    [
        (
            validated_then_unheld,
            "LookupError: no draft held",
            "During handling of the above exception, another exception occurred:",
        ),
        (
            validated_for_a_run,
            "RuntimeError: the draft was not read",
            "The above exception was the direct cause of the following exception:",
        ),
        (
            validated_in_a_group,
            "ExceptionGroup: drafts (1 sub-exception)",
            "Exception Group Traceback (most recent call last):",
        ),
    ],
    ids=["context", "cause", "group"],
)
def test_a_validation_error_a_traceback_chains_or_groups_is_said_without_what_was_written(
    raised, error, chained
):
    try:
        raised()
    except Exception:
        line = logged()
    assert not [text for text in TEXTS if text in line["error"] + line["trace"]]
    assert line["error"] == error and chained in line["trace"]
    assert line["trace"].count(f"pydantic_core._pydantic_core.ValidationError: {FAILURES}") == 1
    assert "Draft.model_validate(WRITTEN)" in line["trace"]


def test_each_request_is_logged_by_its_route_not_its_ids(client, as_user, caplog):
    caplog.set_level(logging.INFO, logger="knoria_api.app")
    project = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    client.get(f"/projects/{project}/sources", headers=as_user("alice"))
    [listed] = [
        r for r in caplog.records if getattr(r, "route", "") == "/projects/{project_id}/sources"
    ]
    assert (listed.status, listed.method, listed.project) == (200, "GET", project)
    assert json.loads(JsonLines().format(listed))["actor"] == "alice"


def test_a_warning_keeps_the_document_and_the_kind_of_error_it_names():
    """expansion.observe_pending said only its project (1,221 of them, the cause
    unread): the document and the error's kind are kept."""
    record = logging.LogRecord(
        "application.knowledge.expansion_intake",
        logging.WARNING,
        __file__,
        1,
        "expansion.observe_pending",
        None,
        None,
    )
    record.project, record.document, record.error_type = "p", "bundle-document-1", "ValueError"
    line = json.loads(JsonLines().format(record))
    assert (line["document"], line["error_type"], line["project"]) == (
        "bundle-document-1",
        "ValueError",
        "p",
    )


def test_transport_diagnostics_and_correlation_survive_json_serialization(monkeypatch):
    trace = "1-67294f00-123456789012345678901234"
    monkeypatch.setenv("_X_AMZN_TRACE_ID", f"Root={trace};Parent=1234567890123456;Sampled=1")
    record = logging.LogRecord("knoria", logging.WARNING, __file__, 1, "diagnostic", None, None)
    fields = {
        "path": "/api/projects/p/questions/q",
        "bytes": 5_000_000,
        "check": "enforce",
        "configured": True,
        "sent": False,
        "request_id": "invocation-1",
        "question_id": "q",
        "actor": "user-1",
    }
    for key, value in fields.items():
        setattr(record, key, value)
    record.authorization = "private token"
    record.question = "private question"
    line = json.loads(JsonLines().format(record))
    assert {key: line[key] for key in fields} == fields
    assert line["trace_id"] == trace
    assert "authorization" not in line and "question" not in line


def test_asked_question_is_correlated_with_its_verified_caller(
    client, as_user, caplog, monkeypatch
):
    from types import SimpleNamespace

    caplog.set_level(logging.INFO, logger="knoria_api.app")
    project = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    monkeypatch.setattr(
        client.app.state.knowledge, "active", lambda project_id: SimpleNamespace(version=1)
    )
    asked = client.post(
        f"/projects/{project}/questions",
        json={"question": "안녕하세요"},
        headers=as_user("alice"),
    )
    assert asked.status_code == 202
    [record] = [r for r in caplog.records if getattr(r, "route", "").endswith("/questions")]
    line = json.loads(JsonLines().format(record))
    assert line["question_id"] == asked.json()["id"]
    assert line["actor"] == "alice"
