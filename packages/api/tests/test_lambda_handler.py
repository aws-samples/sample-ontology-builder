import json

import pytest


@pytest.fixture
def handler(monkeypatch):
    monkeypatch.setenv("KNORIA_AUTH_MODE", "dev")
    monkeypatch.delenv("KNORIA_TABLE_NAME", raising=False)
    from knoria_api.settings import get_settings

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
