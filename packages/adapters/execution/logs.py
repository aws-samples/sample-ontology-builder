"""Logs as one JSON object per line, for CloudWatch Logs Insights to query.

Every event carries its logger and level; a request or a worker action adds what it
was (route, action, project) and how it went (status, milliseconds). Messages name
what failed; values the customer's data holds are not logged. An error logged is said by
its message and its traceback, a pydantic ValidationError's by where and how each check
failed (core.validation_errors.failures), never the input its own message quotes.
"""

import json
import logging
import os
import re
import sys
import traceback
from types import TracebackType
from typing import Any

from pydantic import ValidationError

from core.validation_errors import error_text, failures

_FIELDS = (
    "route",
    "method",
    "status",
    "ms",
    "action",
    "project",
    "outcome",
    # What a warning names of what it failed on (expansion_intake: the document, the
    # kind of error).
    "document",
    "error_type",
    # A CSP violation (csp_reports.py): the three fields it is kept as.
    "blocked_origin",
    "directive",
    "document_path",
    # Transport diagnostics contain sizes, flags and paths, never bodies or headers.
    "bytes",
    "path",
    "check",
    "configured",
    "sent",
    # Correlation uses opaque IDs, not names, email addresses or question text.
    "request_id",
    "trace_id",
    "question_id",
    "turn_id",
    "actor",
    "subject",
    "peak_mb",
    "resident_mb",
    # Fixed operation phases and numeric budgets, never model or mapping text.
    "phase",
    "budget_ms",
    "elapsed_ms",
    "protocol",
    # MCP request names (knoria_mcp.lambda_handler.request_shape), never their parameters.
    "http_method",
    "rpc_methods",
)


class JsonLines(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, Any] = {
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        line |= {f: getattr(record, f) for f in _FIELDS if hasattr(record, f)}
        # Lambda supplies this per invocation. Read only X-Ray's root identifier,
        # never a caller-provided header or the rest of the environment.
        if "trace_id" not in line:
            trace = re.search(
                r"(?:^|;)Root=(1-[0-9a-f]{8}-[0-9a-f]{24})(?:;|$)",
                os.environ.get("_X_AMZN_TRACE_ID", ""),
            )
            if trace:
                line["trace_id"] = trace.group(1)
        if record.exc_info:
            kind, error, tb = record.exc_info
            said = error if error is None else error_text(error)
            line["error"] = f"{kind.__name__ if kind else ''}: {said}"[:1000]
            line["trace"] = _trace(error, tb)[-4000:]
        return json.dumps(line, ensure_ascii=False, default=str)


def _trace(error: BaseException | None, tb: TracebackType | None) -> str:
    """The traceback as traceback.format_exception writes it, frames and messages, each
    ValidationError in it (the error, a cause, a context, a group's) said by its failures.
    A TracebackException prints the message it read when it was made (its private `_str`,
    no public way to set it): those made here for this trace are rewritten before it is
    formatted."""
    shown = traceback.TracebackException(type(error), error, tb, compact=True)
    pending: list[tuple[traceback.TracebackException, BaseException]] = (
        [(shown, error)] if error is not None else []
    )
    while pending:
        part, raised = pending.pop()
        if isinstance(raised, ValidationError):
            part._str = failures(raised)  # type: ignore[attr-defined]
        pending += [
            (nested, of)
            for nested, of in (
                (part.__cause__, raised.__cause__),
                (part.__context__, raised.__context__),
            )
            if nested is not None and of is not None
        ]
        if part.exceptions is not None and isinstance(raised, BaseExceptionGroup):
            pending += zip(part.exceptions, raised.exceptions, strict=True)
    return "".join(shown.format())


def configure(level: int = logging.INFO) -> None:
    """JSON lines on stdout, once per process (Lambda keeps the process between calls)."""
    root = logging.getLogger()
    if any(isinstance(h.formatter, JsonLines) for h in root.handlers):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLines())
    root.handlers = [handler]
    root.setLevel(level)
    # Chatty libraries at warning: their requests are not what happened (the Encryption
    # SDK's info lines say a message's encryption context).
    for name in ("botocore", "boto3", "urllib3", "aws_encryption_sdk"):
        logging.getLogger(name).setLevel(logging.WARNING)
