import hashlib
import json

import pytest


@pytest.fixture
def handler(monkeypatch):
    monkeypatch.setenv("KNORIA_AUTH_MODE", "dev")
    monkeypatch.delenv("KNORIA_TABLE_NAME", raising=False)
    monkeypatch.setenv("KNORIA_ORIGIN_CHECK", "off")  # the check has tests of its own
    from application.settings import get_settings

    get_settings.cache_clear()
    from knoria_api import lambda_handler

    yield lambda_handler.handler
    get_settings.cache_clear()


def http_api_event(method: str, path: str) -> dict:
    return {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "rawQueryString": "",
        "headers": {"host": "example.com"},
        "requestContext": {
            "http": {"method": method, "path": path, "protocol": "HTTP/1.1", "sourceIp": "1.1.1.1"},
            "stage": "$default",
        },
        "isBase64Encoded": False,
    }


def test_api_prefix_from_cloudfront_is_stripped(handler):
    response = handler(http_api_event("GET", "/api/health"), None)

    assert response["statusCode"] == 200
    assert json.loads(response["body"]) == {"status": "ok"}


SECRET = "s" * 48


@pytest.fixture
def checked(monkeypatch):
    def made(check="enforce", secret=SECRET):
        monkeypatch.setenv("KNORIA_ORIGIN_CHECK", check)
        monkeypatch.setenv(
            "KNORIA_ORIGIN_DIGEST", hashlib.sha256(secret.encode()).hexdigest() if secret else ""
        )
        from application.settings import get_settings

        get_settings.cache_clear()
        from knoria_api import lambda_handler

        return lambda_handler.handler

    return made


def with_origin(event: dict, value: str) -> dict:
    return event | {"headers": event["headers"] | {"x-knoria-origin": value}}


@pytest.mark.parametrize("sent", [None, "wrong", SECRET[:-1]])
def test_a_request_that_did_not_come_through_cloudfront_is_refused_before_the_app(
    handler, checked, sent
):
    event = http_api_event("GET", "/api/health")
    response = checked()(event if sent is None else with_origin(event, sent), None)

    assert response["statusCode"] == 403


def test_a_request_through_cloudfront_reaches_the_app_without_the_secret(
    handler, checked, monkeypatch
):
    from knoria_api import lambda_handler

    seen = {}
    monkeypatch.setattr(lambda_handler, "_app", lambda event, context: seen.update(event) or {})
    checked()(with_origin(http_api_event("GET", "/api/health"), SECRET), None)

    assert seen["headers"] == {"host": "example.com"}  # the secret goes no further


def test_with_no_secret_every_request_is_refused_not_let_through(handler, checked):
    event = with_origin(http_api_event("GET", "/api/health"), "")
    assert checked(secret="")(event, None)["statusCode"] == 403


def test_while_reported_a_request_without_it_is_logged_and_answered(handler, checked, caplog):
    import logging

    caplog.set_level(logging.WARNING, logger="knoria_api.lambda_handler")
    response = checked(check="report")(http_api_event("GET", "/api/health"), None)

    assert response["statusCode"] == 200
    assert "origin.unverified" in caplog.text
