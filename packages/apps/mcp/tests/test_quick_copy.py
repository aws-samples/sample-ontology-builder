import json
from types import SimpleNamespace

import pytest
from mcp.shared.auth import OAuthToken

from knoria_mcp import connect


def test_quick_export_contains_only_access_token_and_never_prints_credentials(monkeypatch, capsys):
    token = OAuthToken(
        access_token="test-access-token",
        refresh_token="test-refresh-token",
        token_type="Bearer",
        expires_in=300,
    )
    text = connect.quick_config("https://knoria.example/api/mcp", token)
    calls = []
    monkeypatch.setattr(connect.shutil, "which", lambda command: command)
    monkeypatch.setattr(
        connect.subprocess,
        "run",
        lambda command, **kwargs: calls.append((command, kwargs)) or SimpleNamespace(returncode=0),
    )
    connect.copy_private_config(text)
    copied = json.loads(calls[0][1]["input"])
    assert copied["mcpServers"]["Knoria"]["headers"] == {
        "Authorization": "Bearer test-access-token",
    }
    assert "test-refresh-token" not in text
    assert calls[0][1]["capture_output"] is True
    assert capsys.readouterr().out == ""


def test_clipboard_failure_does_not_echo_its_private_input(monkeypatch):
    monkeypatch.setattr(connect.shutil, "which", lambda command: command)
    monkeypatch.setattr(
        connect.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=1)
    )
    with pytest.raises(RuntimeError, match="clipboard could not be updated"):
        connect.copy_private_config("test-private-input")


def test_export_rejects_non_bearer_token():
    with pytest.raises(ValueError):
        connect.quick_config(
            "https://knoria.example/api/mcp",
            SimpleNamespace(access_token="test-token", token_type="Other"),
        )
