"""DNS-pinned CIMD fetches, isolated so the whole operation can be terminated."""

import json
import subprocess
import sys
from typing import Any
from urllib.parse import urlsplit

from adapters.web.fetcher import Fetcher

FETCH_DEADLINE_SECONDS = 2.0


def fetch_client_metadata(url: str) -> dict[str, Any]:
    # A socket read timeout does not bound DNS, TLS, headers, or a drip-fed body.
    # run() kills AND reaps the child on timeout; no abandoned background thread
    # continues occupying a warm Lambda. No shell or attacker-supplied code is used.
    try:
        result = subprocess.run(
            [sys.executable, "-m", "adapters.mcp_oauth_metadata"],
            input=url,
            capture_output=True,
            text=True,
            timeout=FETCH_DEADLINE_SECONDS,
            check=True,
        )
        value = json.loads(result.stdout)
    except (subprocess.SubprocessError, OSError, ValueError) as error:
        raise ValueError("Client metadata could not be verified within its deadline.") from error
    if not isinstance(value, dict):
        raise ValueError("Client metadata must be an object.")
    return value


def _fetch(url: str) -> dict[str, Any]:
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
        or parsed.query
        or parsed.port not in (None, 443)
        or parsed.path in ("", "/")
        or len(url) > 2048
    ):
        raise ValueError("Client metadata requires a public HTTPS document URL.")
    fetcher = Fetcher(
        hosts={parsed.hostname},
        ports={443},
        per_second=0,
        timeout=2,
        max_bytes=65536,
        max_redirects=0,
        retries=0,
        connections=1,
        user_agent="Knoria-MCP-Authorization/1.0",
    )
    try:
        response = fetcher.get(url)
        if (
            response.status != 200
            or not response.ok
            or response.headers.get("content-type", "").split(";")[0].strip()
            not in {"application/json", "application/oauth-client-metadata+json"}
        ):
            raise ValueError("Client metadata could not be verified.")
        metadata = json.loads(response.body)
        if not isinstance(metadata, dict):
            raise ValueError("Client metadata must be an object.")
        return metadata
    finally:
        fetcher.close()


if __name__ == "__main__":
    try:
        print(json.dumps(_fetch(sys.stdin.read(2049))))
    except Exception:
        # Never include URLs, response bodies or exception details in logs/IPC.
        sys.exit(1)
