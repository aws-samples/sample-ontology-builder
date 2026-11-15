import pytest

from knoria_mcp.auth import AuthConfig


def test_remote_auth_configuration_requires_knoria_keys_and_scope(monkeypatch):
    monkeypatch.setenv("KNORIA_MCP_ISSUER", "https://knoria.example")
    monkeypatch.setenv("KNORIA_MCP_RESOURCE_URL", "https://knoria.example/api/mcp")
    monkeypatch.setenv("KNORIA_MCP_SIGNING_KIDS", "current,previous")
    monkeypatch.setenv("KNORIA_MCP_SCOPE", "mcp:access")
    config = AuthConfig.from_env()
    assert config.allowed_key_ids == ("current", "previous")
    assert config.path == "/api/mcp"
    assert config.hosts == ["knoria.example"]


@pytest.mark.parametrize(
    "changes",
    [
        {"issuer": "http://untrusted.example"},
        {"issuer": "https://knoria.example/"},
        {"issuer": "https://issuer.example/user-pool"},
        {"resource_url": "https://knoria.example"},
        {"resource_url": "https://knoria.example/api/mcp/"},
        {"resource_url": "https://knoria.example/api/mcp?project=one"},
        {"allowed_key_ids": ()},
        {"scope": "legacy/access"},
        {"allowed_hosts": ("*",)},
        {"allowed_origins": ("https://browser.example/path",)},
    ],
)
def test_unsafe_or_legacy_auth_configuration_is_rejected(changes):
    values = dict(
        issuer="https://knoria.example",
        resource_url="https://knoria.example/api/mcp",
        allowed_key_ids=("current",),
    )
    with pytest.raises(ValueError):
        AuthConfig(**(values | changes))
