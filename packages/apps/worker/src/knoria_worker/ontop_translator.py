"""VPC Lambda: a project's SPARQL in, SQL out, through the Ontop service (which keeps a
process per project's knowledge version: the one asked for, else the active one). It
never runs the SQL."""

import os
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from core.query.sparql import TranslationError, native_head, native_sql


def handler(event: dict[str, Any], context: Any) -> dict[str, str]:
    request = Request(
        os.environ["KNORIA_ONTOP_URL"] + "/ontop/reformulate",
        data=urlencode(
            {
                "query": event["sparql"],
                "project": event["project_id"],
                # Absent from a caller before versions were asked for: the active one.
                **({"version": str(event["version"])} if event.get("version") else {}),
            }
        ).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
    )
    try:
        # Within what the caller gives it (lambda_translator), else the old 50 s: a
        # translation failing fast passes the question on to the next path.
        with urlopen(request, timeout=float(event.get("timeout_s") or 50)) as response:
            reformulation = response.read().decode()
            # Beside the SQL, the head that maps its columns to the SPARQL's variables (read
            # by nothing yet: measured first, 2026-10-05).
            return {"sql": native_sql(reformulation), "head": native_head(reformulation)}
    except HTTPError as error:
        return {"error": f"Ontop {error.code}: {error.read().decode()[:500]}"}
    except (URLError, TimeoutError, TranslationError) as error:
        return {"error": str(error)[:500]}
