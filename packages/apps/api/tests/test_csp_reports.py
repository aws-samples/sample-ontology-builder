import json
import logging

import pytest

from adapters.execution.logs import JsonLines
from knoria_api.csp_reports import MAX_BODY_BYTES, TokenBucket, blocked_origin

LEGACY = {
    "csp-report": {
        "document-uri": "https://app.example/projects/p1?open=documents&token=secret",
        "referrer": "https://someone.example/their/page?q=private",
        "blocked-uri": "https://evil.example:8443/steal/path?user=alice@example.com",
        "violated-directive": "connect-src 'self' https://cognito-idp.example",
        "effective-directive": "connect-src",
        "original-policy": "default-src 'self'; report-uri /api/csp-report",
        "source-file": "https://app.example/assets/index.js",
        "line-number": 12,
        "status-code": 200,
    }
}
REPORTING_API = [
    {
        "type": "csp-violation",
        "age": 3,
        "url": "https://app.example/projects/p2?secret=1",
        "user_agent": "Mozilla/5.0 (a fingerprint)",
        "body": {
            "documentURL": "https://app.example/projects/p2?secret=1",
            "blockedURL": "https://cdn.example/font.woff2?session=abc",
            "effectiveDirective": "font-src",
            "originalPolicy": "default-src 'self'",
            "sample": "private sample",
            "disposition": "enforce",
        },
    },
    {"type": "deprecation", "body": {"id": "x", "message": "not a CSP report"}},
]


@pytest.fixture
def reports(caplog):
    caplog.set_level(logging.INFO, logger="knoria_api.csp_reports")

    def kept():
        return [
            json.loads(JsonLines().format(r))
            for r in caplog.records
            if r.name == "knoria_api.csp_reports"
        ]

    return kept


def post(client, body, kind, **headers):
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    return client.post("/csp-report", content=data, headers={"content-type": kind, **headers})


def test_a_report_uri_violation_is_kept_as_origin_directive_and_path_only(client, reports):
    response = post(client, LEGACY, "application/csp-report")

    assert response.status_code == 204
    [line] = reports()
    assert line == {
        "level": "INFO",
        "logger": "knoria_api.csp_reports",
        "message": "csp-violation",
        "blocked_origin": "https://evil.example:8443",
        "directive": "connect-src",
        "document_path": "/projects/p1",
    }
    said = json.dumps(line)
    for dropped in ("secret", "alice", "steal", "someone", "index.js", "original", "open="):
        assert dropped not in said


def test_a_reporting_api_violation_is_kept_the_same_way_and_other_reports_dropped(client, reports):
    response = post(client, REPORTING_API, "application/reports+json")

    assert response.status_code == 204
    assert [(r["blocked_origin"], r["directive"], r["document_path"]) for r in reports()] == [
        ("https://cdn.example", "font-src", "/projects/p2")
    ]
    said = json.dumps(reports())
    for dropped in ("session", "secret", "fingerprint", "private sample", "deprecation"):
        assert dropped not in said


def test_no_sign_in_is_needed(client):
    # No authorization header: browsers send reports without one.
    assert post(client, LEGACY, "application/csp-report; charset=utf-8").status_code == 204


def test_what_was_blocked_is_said_by_origin_keyword_or_scheme_alone():
    assert blocked_origin("inline") == "inline"
    assert blocked_origin("eval") == "eval"
    assert blocked_origin("data:image/png;base64,AAAA") == "data:"
    assert blocked_origin("blob:https://app.example/uuid") == "blob:"
    assert blocked_origin("chrome-extension://abcdefghijklmnop/inject.js") == "chrome-extension:"
    assert blocked_origin("https://user:pass@Host.Example/x?y") == "https://host.example"
    assert blocked_origin("https://host.example:99999/") == "other"
    assert blocked_origin("<script>alert(1)</script>") == "other"
    assert blocked_origin(None) == "other"


def test_a_body_over_8_kb_is_refused_and_nothing_is_logged(client, reports):
    padded = dict(LEGACY)
    padded["pad"] = "x" * MAX_BODY_BYTES
    assert post(client, padded, "application/csp-report").status_code == 413
    # The limit holds on what arrives, not only on what the header claims.
    body = json.dumps(padded).encode()
    response = client.post(
        "/csp-report",
        content=iter([body[:4000], body[4000:]]),
        headers={"content-type": "application/csp-report"},
    )
    assert response.status_code == 413
    assert reports() == []
    just_under = json.dumps(LEGACY).encode()
    assert len(just_under) < MAX_BODY_BYTES
    assert post(client, just_under, "application/csp-report").status_code == 204


def test_other_content_types_and_broken_bodies_are_refused(client, reports):
    assert post(client, LEGACY, "application/json").status_code == 415
    assert post(client, LEGACY, "text/plain").status_code == 415
    assert post(client, b"{not json", "application/csp-report").status_code == 400
    assert post(client, {"csp-report": "a string"}, "application/csp-report").status_code == 204
    assert (
        post(client, [1, "x", {"type": "csp-violation"}], "application/reports+json").status_code
        == 204
    )
    assert reports() == []


def test_one_address_is_rate_limited_and_others_are_not(app, client):
    now = [0.0]
    app.state.csp_reports = TokenBucket(burst=3, every_s=10, clock=lambda: now[0])
    first = {"x-forwarded-for": "198.51.100.7"}
    assert [
        post(client, LEGACY, "application/csp-report", **first).status_code for _ in range(4)
    ] == [
        204,
        204,
        204,
        429,
    ]
    # Another viewer, even one claiming the first address before CloudFront's entry.
    other = {"x-forwarded-for": "198.51.100.7, 203.0.113.9"}
    assert post(client, LEGACY, "application/csp-report", **other).status_code == 204
    now[0] = 10.0
    assert post(client, LEGACY, "application/csp-report", **first).status_code == 204
    assert post(client, LEGACY, "application/csp-report", **first).status_code == 429


def test_the_bucket_forgets_the_least_recent_addresses():
    bucket = TokenBucket(burst=1, every_s=100, max_addresses=2, clock=lambda: 0.0)
    assert bucket.admit("a") and bucket.admit("b") and not bucket.admit("a")
    assert bucket.admit("c")  # "b" is forgotten, the least recently seen
    assert bucket.admit("b")
