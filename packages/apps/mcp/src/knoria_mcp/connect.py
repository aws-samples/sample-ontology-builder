"""A remote MCP client with browser login, PKCE and in-memory credentials.

Run through the workspace's locked environment; see docs/engineering/mcp.md.
The default action lists accessible projects. A question runs only with --question.
"""

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import webbrowser
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from urllib.parse import parse_qs, urlsplit

import httpx2
import uvicorn
from fastapi import FastAPI, Request
from mcp import ClientSession
from mcp.client.auth import AuthorizationCodeResult, OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthToken
from pydantic import AnyUrl
from starlette.responses import PlainTextResponse


class SessionTokens:
    """Credentials live only until this process exits."""

    def __init__(self, client: OAuthClientInformationFull | None = None):
        self.client = client
        self.tokens: OAuthToken | None = None

    async def get_tokens(self) -> OAuthToken | None:
        return self.tokens

    async def set_tokens(self, tokens: OAuthToken) -> None:
        self.tokens = tokens

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        return self.client

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self.client = client_info


def quick_config(url: str, token: OAuthToken) -> str:
    """Only the MCP access token goes to Quick, never the refresh token or ID token."""
    if not token.access_token or token.token_type.lower() != "bearer":
        raise ValueError("A bearer access token is required.")
    return json.dumps(
        {
            "mcpServers": {
                "Knoria": {
                    "url": url,
                    "headers": {
                        "Authorization": f"Bearer {token.access_token}",
                    },
                }
            }
        },
        indent=2,
    )


def copy_private_config(text: str) -> None:
    """Send the configuration to the OS clipboard, never stdout or a temporary file."""
    commands = (
        [["pbcopy"]]
        if sys.platform == "darwin"
        else [["clip.exe"]]
        if sys.platform == "win32"
        else [["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]]
    )
    command = next((cmd for cmd in commands if shutil.which(cmd[0])), None)
    if command is None:
        raise RuntimeError("No clipboard tool is available on this desktop.")
    result = subprocess.run(
        command, input=text, text=True, capture_output=True, check=False, timeout=10
    )
    if result.returncode:
        raise RuntimeError("The clipboard could not be updated.")


class BrowserLogin:
    def __init__(self, port: int):
        self.port = port
        self.redirect_uri = f"http://127.0.0.1:{port}/callback"
        self.state = ""
        self.result: asyncio.Future[AuthorizationCodeResult] = (
            asyncio.get_running_loop().create_future()
        )
        self.app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
        self.app.get("/callback")(self.callback)

    async def callback(self, request: Request) -> PlainTextResponse:
        values = request.query_params
        if self.result.done() or not self.state or values.get("state") != self.state:
            return PlainTextResponse("This login request is no longer valid.", status_code=400)
        if values.get("error"):
            self.result.set_exception(RuntimeError("Sign-in was declined."))
            return PlainTextResponse(
                "Sign-in was declined. Return to the terminal.", status_code=400
            )
        if not values.get("code"):
            return PlainTextResponse("The authorization code is missing.", status_code=400)
        self.result.set_result(
            AuthorizationCodeResult(
                code=values["code"], state=values["state"], iss=values.get("iss")
            )
        )
        return PlainTextResponse(
            "Sign-in received. Return to the terminal to continue.",
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )

    async def redirect(self, url: str) -> None:
        values = parse_qs(urlsplit(url).query)
        self.state = values["state"][0]
        print("브라우저에서 Knoria 계정으로 로그인해 주세요.", flush=True)
        if not await asyncio.to_thread(webbrowser.open, url):
            raise RuntimeError("A browser could not be opened. Run this example on your desktop.")

    async def receive(self) -> AuthorizationCodeResult:
        async with asyncio.timeout(300):
            return await self.result

    @asynccontextmanager
    async def listening(self) -> AsyncIterator[None]:
        server = uvicorn.Server(
            uvicorn.Config(
                self.app,
                host="127.0.0.1",
                port=self.port,
                access_log=False,
                log_level="error",
                lifespan="off",
            )
        )
        task = asyncio.create_task(server.serve())
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("The local login callback could not start.")
                    await asyncio.sleep(0.05)
            yield
        finally:
            server.should_exit = True
            try:
                async with asyncio.timeout(5):
                    await task
            except TimeoutError:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            if not self.result.done():
                self.result.cancel()


def provider(
    url: str, client_id: str, issuer: str, scope: str, login: BrowserLogin
) -> OAuthClientProvider:
    metadata = OAuthClientMetadata(
        redirect_uris=[AnyUrl(login.redirect_uri)],
        token_endpoint_auth_method="none",
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        scope=scope,
        client_name="Command-line MCP client",
    )
    client = (
        OAuthClientInformationFull(**metadata.model_dump(), client_id=client_id, issuer=issuer)
        if client_id
        else None
    )
    return OAuthClientProvider(
        server_url=url,
        client_metadata=metadata,
        storage=SessionTokens(client),
        redirect_handler=login.redirect,
        callback_handler=login.receive,
    )


async def connect(args: argparse.Namespace) -> None:
    login = BrowserLogin(args.port)
    auth = provider(args.url, args.client_id, args.issuer, args.scope, login)
    async with (
        login.listening(),
        httpx2.AsyncClient(auth=auth, timeout=30, follow_redirects=False) as http,
        streamable_http_client(args.url, http_client=http) as (read, write),
        ClientSession(read, write) as client,
    ):
        initialized = await client.initialize()
        tools = await client.list_tools()
        if args.copy_quick_config:
            token = await auth.context.storage.get_tokens()
            if token is None:
                raise RuntimeError("Sign-in did not provide an MCP access token.")
            copy_private_config(quick_config(args.url, token))
            print("인증된 Quick JSON을 클립보드에 복사했습니다.", flush=True)
            print("Quick의 Remote → Paste JSON → Apply에서 붙여넣고 Test connection을 누르세요.")
            print("액세스 토큰이 만료되면 이 명령을 다시 실행해 JSON을 갱신하세요.")
            return
        print(f"{initialized.server_info.name}: {len(tools.tools)} tools")
        if args.question:
            result = await client.call_tool(
                "ask", {"project_id": args.project, "question": args.question}
            )
        else:
            result = await client.call_tool("list_projects", {})
        print(result.model_dump_json(indent=2, by_alias=True))
        # Ask once. Read the durable ID instead of submitting the question again.
        answer = result.structured_content or {}
        if args.question and not result.is_error and answer.get("status") == "running":
            print(
                "get_question arguments: "
                + json.dumps(
                    {"project_id": args.project, "question_id": answer["question_id"]},
                    ensure_ascii=False,
                )
            )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Connect an MCP client to Knoria with browser login"
    )
    parser.add_argument("--url", default=os.environ.get("KNORIA_MCP_URL", ""))
    parser.add_argument("--client-id", default=os.environ.get("KNORIA_MCP_CLIENT_ID", ""))
    parser.add_argument("--issuer", default=os.environ.get("KNORIA_MCP_ISSUER", ""))
    parser.add_argument("--scope", default=os.environ.get("KNORIA_MCP_SCOPE", "mcp:access"))
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--project")
    parser.add_argument("--question")
    parser.add_argument(
        "--copy-quick-config",
        action="store_true",
        help="Sign in, verify MCP access, and copy an authenticated Quick JSON to the clipboard",
    )
    args = parser.parse_args()
    if not args.url:
        parser.error("Set --url to the remote MCP endpoint.")
    if urlsplit(args.url).scheme != "https" or (
        args.issuer and urlsplit(args.issuer).scheme != "https"
    ):
        parser.error("The remote MCP endpoint and issuer must use HTTPS.")
    if args.question and not args.project:
        parser.error("--question requires --project.")
    if args.copy_quick_config and args.question:
        parser.error("--copy-quick-config cannot be combined with --question.")
    if not 1024 <= args.port <= 65535:
        parser.error("--port must be between 1024 and 65535.")
    args.scope = args.scope or "mcp:access"
    asyncio.run(connect(args))


if __name__ == "__main__":
    main()
