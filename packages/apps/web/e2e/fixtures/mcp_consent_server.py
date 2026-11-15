"""Real HTTPS consent endpoints with in-memory state and a fake upstream identity."""

import importlib
import json
import socket
import sys
import tempfile
import threading
import types
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, RedirectResponse
from starlette.routing import Route

root = Path(__file__).resolve().parents[5]
package = types.ModuleType("consent_fixtures")
package.__path__ = [str(root / "packages/apps/mcp/tests")]
sys.modules[package.__name__] = package
fixture = importlib.import_module("consent_fixtures.test_oauth_http")
listener = socket.socket()
listener.bind(("127.0.0.1", 0))
fixture.ORIGIN = f"https://localhost:{listener.getsockname()[1]}"
fixture.RESOURCE = f"{fixture.ORIGIN}/api/mcp"
generator = fixture.setup.__wrapped__()
client, _, identity = next(generator)
authorize = identity.authorize_url
trace = []


async def trace_request(request, call_next):
    registration = None
    if request.url.path.endswith("/register") and request.method == "POST":
        body = await request.json()
        registration = {
            key: body[key]
            for key in (
                "client_name",
                "application_type",
                "redirect_uris",
                "token_endpoint_auth_method",
                "grant_types",
                "response_types",
                "scope",
            )
            if key in body
        }
    response = await call_next(request)
    trace.append(
        {
            "path": request.url.path,
            "method": request.method,
            "status": response.status_code,
            **({"registration": registration} if registration else {}),
        }
    )
    return response


async def read_trace(request):
    return JSONResponse(trace)


client.app.router.routes.append(Route("/__test/trace", read_trace))


def identity_url(state, nonce, challenge, language="en"):
    upstream = authorize(state, nonce, challenge, language=language)
    return f"{fixture.ORIGIN}/__test/identity?{urlsplit(upstream).query}"


async def signed_in(request):
    query = urlencode({"code": "upstream-code", "state": request.query_params["state"]})
    return RedirectResponse(f"{fixture.ORIGIN}/oauth/mcp/callback?{query}", status_code=303)


identity.authorize_url = identity_url
client.app.router.routes.append(Route("/__test/identity", signed_in))


async def protected_metadata(request):
    return JSONResponse(
        {
            "resource": fixture.RESOURCE,
            "authorization_servers": [fixture.ORIGIN],
            "scopes_supported": ["mcp:access"],
        }
    )


async def protected_resource(request):
    return JSONResponse(
        {"error": "unauthorized"},
        status_code=401,
        headers={
            "WWW-Authenticate": (
                f'Bearer resource_metadata="{fixture.ORIGIN}'
                '/.well-known/oauth-protected-resource/api/mcp"'
            )
        },
    )


client.app.router.routes.extend(
    [
        Route("/.well-known/oauth-protected-resource/api/mcp", protected_metadata),
        Route("/.well-known/oauth-protected-resource", protected_metadata),
        Route("/api/mcp", protected_resource, methods=["GET", "POST"]),
    ]
)


class Callback(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"External app callback")

    def log_message(self, *_):
        pass


callback = ThreadingHTTPServer(("127.0.0.1", 0), Callback)
threading.Thread(target=callback.serve_forever, daemon=True).start()

key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
cert = (
    x509.CertificateBuilder()
    .subject_name(name)
    .issuer_name(name)
    .public_key(key.public_key())
    .serial_number(x509.random_serial_number())
    .not_valid_before(datetime.now(UTC) - timedelta(minutes=1))
    .not_valid_after(datetime.now(UTC) + timedelta(hours=1))
    .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
    .sign(key, hashes.SHA256())
)
with tempfile.TemporaryDirectory(prefix="knoria-consent-browser-") as folder:
    cert_path, key_path = Path(folder) / "cert.pem", Path(folder) / "key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    print(
        json.dumps(
            {
                "origin": fixture.ORIGIN,
                "certificate": str(cert_path),
                "callback": f"http://127.0.0.1:{callback.server_port}/callback",
            }
        ),
        flush=True,
    )
    try:
        uvicorn.run(
            BaseHTTPMiddleware(client.app, dispatch=trace_request),
            fd=listener.fileno(),
            ssl_certfile=str(cert_path),
            ssl_keyfile=str(key_path),
            access_log=False,
            timeout_graceful_shutdown=1,
            log_level="error",
        )
    finally:
        generator.close()
        callback.shutdown()
        callback.server_close()
