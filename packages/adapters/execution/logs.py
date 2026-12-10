"""Logs as one JSON object per line, for CloudWatch Logs Insights to query.

Every event carries its logger and level; a request or a worker action adds what it
was (route, action, project) and how it went (status, milliseconds). Messages name
what failed; values the customer's data holds are not logged.
"""

import json
import logging
import os
import re
import sys
import traceback
from typing import Any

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
            kind, error, _ = record.exc_info
            line["error"] = f"{kind.__name__ if kind else ''}: {error}"[:1000]
            line["trace"] = "".join(traceback.format_exception(*record.exc_info))[-4000:]
        return json.dumps(line, ensure_ascii=False, default=str)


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
