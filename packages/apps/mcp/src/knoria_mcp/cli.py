"""stdio for a local MCP client; authenticated Streamable HTTP for a hosted service."""

import argparse
import asyncio
import logging
import os
from urllib.parse import urlsplit

import httpx

from adapters.execution.mcp.api import KnoriaApi
from adapters.execution.mcp.server import ANSWER_WAIT_S, build_server


def main() -> None:
    parser = argparse.ArgumentParser(description="Knoria MCP knowledge service")
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--wait-seconds", type=float, default=ANSWER_WAIT_S)
    args = parser.parse_args()
    if not 0 <= args.wait_seconds <= 8:
        parser.error("--wait-seconds must be between 0 and 8; poll longer jobs with get_question")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if args.transport == "streamable-http":
        import uvicorn

        uvicorn.run("knoria_mcp.remote:create_app", factory=True, host=args.host, port=args.port)
        return
    url = os.environ.get("KNORIA_API_URL", "http://localhost:8400").rstrip("/")
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username
        or parsed.password
    ):
        parser.error("KNORIA_API_URL must be an HTTP(S) API URL without embedded credentials")
    if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        parser.error("A non-local Knoria API must use HTTPS")
    token = os.environ.get("KNORIA_TOKEN", "")
    if not token:
        parser.error("KNORIA_TOKEN must contain a Knoria access token for stdio")

    async def run() -> None:
        async with httpx.AsyncClient(
            base_url=url,
            headers={"authorization": f"Bearer {token}"},
            timeout=httpx.Timeout(15.0, connect=5.0),
            follow_redirects=False,
        ) as client:
            await build_server(KnoriaApi(client), wait_s=args.wait_seconds).run_stdio_async()

    asyncio.run(run())


if __name__ == "__main__":
    main()
