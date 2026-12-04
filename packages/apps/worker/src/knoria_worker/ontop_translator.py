"""VPC Lambda: a project's SPARQL in, SQL out, through the Ontop service (which keeps a
process per project's knowledge version: the one asked for, else the active one). It
never runs the SQL."""

import json
import logging
import math
import os
import time
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from adapters.execution import logs
from application.questions.translation import (
    MAX_PREPARE_TIMEOUT_S,
    PREPARE_TIMEOUT_S,
    PROTOCOL_VERSION,
    ready_for,
)
from core.query.sparql import TranslationError, native_head, native_sql

log = logging.getLogger(__name__)
logs.configure()

CONNECT_TIMEOUT_S = 3
CONTEXT_MARGIN_S = 2
TRANSLATE_TIMEOUT_S = 50
MAX_TRANSLATE_TIMEOUT_S = 55
PREPARE_RESPONSE_BYTES = 16_384


def _budget(event: dict[str, Any], context: Any, *, prepare: bool) -> float:
    requested = event.get("timeout_s", PREPARE_TIMEOUT_S if prepare else TRANSLATE_TIMEOUT_S)
    limit = MAX_PREPARE_TIMEOUT_S if prepare else MAX_TRANSLATE_TIMEOUT_S
    if (
        isinstance(requested, bool)
        or not isinstance(requested, int | float)
        or not 1 <= requested <= limit
        or not math.isfinite(requested)
    ):
        raise ValueError("invalid timeout")
    reserve = CONNECT_TIMEOUT_S if prepare else 0
    return _within_context(float(requested), context, reserve=reserve)


def _within_context(timeout: float, context: Any, *, reserve: float = 0) -> float:
    remaining = getattr(context, "get_remaining_time_in_millis", None)
    if remaining is not None:
        milliseconds = remaining()
        if isinstance(milliseconds, bool) or not isinstance(milliseconds, int | float):
            raise ValueError("invalid remaining time")
        try:
            seconds = float(milliseconds) / 1000
        except OverflowError as error:
            raise ValueError("invalid remaining time") from error
        if not math.isfinite(seconds):
            raise ValueError("invalid remaining time")
        timeout = min(timeout, seconds - CONTEXT_MARGIN_S - reserve)
    if timeout < 1:
        raise TimeoutError("insufficient remaining time")
    return timeout


# The router's statuses a preparation tells apart: its budget ran out, or every engine
# was serving (EngineBusy). Any other is "unavailable".
_ROUTER_REFUSALS = {503: "ontop.prepare_busy", 504: "ontop.prepare_timeout"}


def _prepare_error(code: str) -> dict[str, Any]:
    # The router may include mapping or project details in an error body. Preparation
    # reports a fixed status only; neither the body nor the transport exception escapes.
    return {"ready": False, "error": code, "code": code, "protocol": PROTOCOL_VERSION}


def _prepare(event: dict[str, Any], context: Any, timeout: float) -> dict[str, Any]:
    project, version = event.get("project_id"), event.get("version")
    if (
        not isinstance(project, str)
        or not project
        or isinstance(version, bool)
        or not isinstance(version, int)
        or version < 1
    ):
        return _prepare_error("ontop.prepare_invalid_request")
    try:
        url = urlsplit(os.environ["KNORIA_ONTOP_URL"])
        if url.scheme not in ("http", "https") or not url.hostname:
            return _prepare_error("ontop.prepare_unavailable")
        connection_type = HTTPSConnection if url.scheme == "https" else HTTPConnection
        connection = connection_type(url.hostname, url.port, timeout=CONNECT_TIMEOUT_S)
    except KeyError, ValueError, OSError, HTTPException:
        return _prepare_error("ontop.prepare_unavailable")
    try:
        connection.connect()
        timeout = _within_context(timeout, context)
        if connection.sock is None:
            return _prepare_error("ontop.prepare_unavailable")
        connection.sock.settimeout(timeout)
        connection.request(
            "POST",
            url.path.rstrip("/") + "/ontop/prepare",
            body=urlencode({"project": project, "version": version, "timeout_s": timeout}),
            headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
        )
        response = connection.getresponse()
        if response.status != 200:
            refused = _ROUTER_REFUSALS.get(response.status, "ontop.prepare_unavailable")
            return _prepare_error(refused)
        raw = response.read(PREPARE_RESPONSE_BYTES + 1)
        if len(raw) > PREPARE_RESPONSE_BYTES:
            return _prepare_error("ontop.prepare_invalid_response")
        ready = json.loads(raw)
        if (
            not isinstance(ready, dict)
            or not ready_for({"protocol": PROTOCOL_VERSION, **ready}, project, version)
            or not isinstance(ready.get("reused"), bool)
        ):
            return _prepare_error("ontop.prepare_invalid_response")
        return {
            "ready": True,
            "project_id": project,
            "version": version,
            "reused": ready["reused"],
            "protocol": PROTOCOL_VERSION,
        }
    except TimeoutError:
        return _prepare_error("ontop.prepare_timeout")
    except OSError, HTTPException:
        return _prepare_error("ontop.prepare_unavailable")
    except ValueError, UnicodeError:
        return _prepare_error("ontop.prepare_invalid_response")
    finally:
        connection.close()


def _translate(event: dict[str, Any], timeout: float) -> dict[str, str]:
    request = Request(
        os.environ["KNORIA_ONTOP_URL"] + "/ontop/reformulate",
        data=urlencode(
            {
                "query": event["sparql"],
                "project": event["project_id"],
                # The router budgets staging, process startup and reformulation together.
                "timeout_s": timeout,
                # Absent from a caller before versions were asked for: the active one.
                **({"version": str(event["version"])} if event.get("version") else {}),
            }
        ).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            reformulation = response.read().decode()
            # Beside the SQL, the head that maps its columns to the SPARQL's variables (read
            # by nothing yet: measured first).
            return {"sql": native_sql(reformulation), "head": native_head(reformulation)}
    except HTTPError as error:
        return {"error": f"Ontop {error.code}: {error.read().decode()[:500]}"}
    except (URLError, TimeoutError, TranslationError) as error:
        return {"error": str(error)[:500]}


def _operate(event: dict[str, Any], context: Any, prepare: bool) -> tuple[float, dict[str, Any]]:
    if event.get("action") not in (None, "prepare"):
        return 0.0, {"error": "ontop.invalid_action"}
    try:
        timeout = _budget(event, context, prepare=prepare)
    except ValueError:
        return 0.0, (
            _prepare_error("ontop.prepare_invalid_request")
            if prepare
            else {"error": "ontop.invalid_timeout"}
        )
    except TimeoutError:
        return 0.0, (
            _prepare_error("ontop.prepare_timeout")
            if prepare
            else {"error": "ontop.translation_timeout"}
        )
    return timeout, _prepare(event, context, timeout) if prepare else _translate(event, timeout)


def _outcome(result: dict[str, Any], prepare: bool) -> str:
    """A preparation's fixed code, or whether a translation answered: never an error body,
    which can carry the mapping or the query."""
    if prepare:
        return "ready" if result.get("ready") is True else str(result.get("code", "failed"))
    return "sql" if "sql" in result else "error"


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    started = time.monotonic()
    prepare = event.get("action") == "prepare"
    timeout: float = 0.0
    result: dict[str, Any] = {}
    try:
        timeout, result = _operate(event, context, prepare)
        return result
    finally:
        log.info(
            "ontop.operation",
            extra={
                "phase": "prepare" if prepare else "translate",
                "budget_ms": int(timeout * 1000),
                "elapsed_ms": int((time.monotonic() - started) * 1000),
                "protocol": PROTOCOL_VERSION,
                "outcome": _outcome(result, prepare),
            },
        )
