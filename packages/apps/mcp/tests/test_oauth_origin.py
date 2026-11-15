import hashlib
from types import SimpleNamespace

import pytest

from knoria_mcp import oauth_lambda

SECRET = "s" * 48
DIGEST = hashlib.sha256(SECRET.encode()).hexdigest()


@pytest.mark.parametrize("sent", ["", "wrong", DIGEST])
def test_authority_origin_is_checked_before_runtime_initialization(monkeypatch, sent):
    monkeypatch.setattr(
        oauth_lambda,
        "get_settings",
        lambda: SimpleNamespace(origin_digest=DIGEST, origin_check="enforce"),
    )
    monkeypatch.setattr(oauth_lambda, "create_app", lambda: pytest.fail("No origin verification"))
    result = oauth_lambda.handler({"headers": {"x-knoria-origin": sent}}, None)
    assert result["statusCode"] == 403


@pytest.mark.parametrize(("mode", "sent"), [("enforce", SECRET), ("report", "wrong")])
def test_authority_report_mode_and_valid_digest_strip_origin_header(
    monkeypatch, caplog, mode, sent
):
    monkeypatch.setattr(
        oauth_lambda,
        "get_settings",
        lambda: SimpleNamespace(origin_digest=DIGEST, origin_check=mode),
    )
    seen = []
    monkeypatch.setattr(oauth_lambda, "create_app", lambda: object())
    monkeypatch.setattr(
        oauth_lambda,
        "Mangum",
        lambda app, **_: lambda event, context: seen.append(event) or {"statusCode": 200},
    )
    result = oauth_lambda.handler({"headers": {"X-Knoria-Origin": sent, "host": "example"}}, None)
    expected = {"host": "example"}
    if mode == "report":
        expected["cloudfront-viewer-address"] = "0.0.0.0:0"
    assert result["statusCode"] == 200 and seen[0]["headers"] == expected
    if mode == "report":
        assert "oauth.origin_unverified" in caplog.text
    assert SECRET not in caplog.text and DIGEST not in caplog.text


@pytest.mark.parametrize("mode", ["report", "off"])
def test_unverified_origin_cannot_rotate_forged_viewer_addresses_to_reset_rate_limits(
    monkeypatch, mode
):
    from starlette.requests import Request

    from application.mcp_oauth.rate_limits import RateLimited, RateLimits, ingress_limits
    from application.mcp_oauth.state import MemoryStateStore
    from knoria_mcp.oauth_http import fingerprint

    monkeypatch.setattr(
        oauth_lambda,
        "get_settings",
        lambda: SimpleNamespace(origin_digest=DIGEST, origin_check=mode),
    )
    monkeypatch.setattr(oauth_lambda, "create_app", lambda: object())
    fingerprints = []
    limits = RateLimits(MemoryStateStore(), lambda: 1000)

    def handle(event, _context):
        request = Request(
            {
                "type": "http",
                "headers": [
                    (key.lower().encode(), value.encode())
                    for key, value in event["headers"].items()
                ],
            }
        )
        identifier = fingerprint(request, "test-key", False)
        fingerprints.append(identifier)
        try:
            limits.charge(ingress_limits("/oauth/mcp/register", identifier))
        except RateLimited:
            return {"statusCode": 429}
        return {"statusCode": 200}

    monkeypatch.setattr(oauth_lambda, "Mangum", lambda app, **_: handle)
    statuses = [
        oauth_lambda.handler(
            {
                "headers": {
                    "x-knoria-origin": "wrong",
                    "CloudFront-Viewer-Address": f"198.51.100.{index}:443",
                    "cloudfront-viewer-address": f"[2001:db8:{index}::1]:443",
                }
            },
            None,
        )["statusCode"]
        for index in range(1, 6)
    ]
    assert statuses == [200, 200, 200, 429, 429]
    assert len(set(fingerprints)) == 1


def test_verified_origin_preserves_the_actual_viewer_budget(monkeypatch):
    monkeypatch.setattr(
        oauth_lambda,
        "get_settings",
        lambda: SimpleNamespace(origin_digest=DIGEST, origin_check="report"),
    )
    seen = []
    monkeypatch.setattr(oauth_lambda, "create_app", lambda: object())
    monkeypatch.setattr(
        oauth_lambda,
        "Mangum",
        lambda app, **_: lambda event, context: seen.append(event) or {"statusCode": 200},
    )
    for address in ["198.51.100.1:443", "[2001:db8::1]:443"]:
        oauth_lambda.handler(
            {
                "headers": {
                    "x-knoria-origin": SECRET,
                    "cloudfront-viewer-address": address,
                }
            },
            None,
        )
    assert [event["headers"]["cloudfront-viewer-address"] for event in seen] == [
        "198.51.100.1:443",
        "[2001:db8::1]:443",
    ]
