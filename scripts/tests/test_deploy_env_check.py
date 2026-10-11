"""scripts/deploy_env_check.py: a deploy with no AWS profile is refused before AWS is asked,
so a machine without ~/.config/knoria/aws.env cannot deploy as whatever credentials it has."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    import deploy_env_check
finally:
    sys.path.pop(0)


@pytest.fixture(autouse=True)
def api_with_uploads_off(monkeypatch):
    """The API deployed with the file upload flag off, and local.env leaving it off."""
    monkeypatch.delenv("KNORIA_FILE_UPLOADS", raising=False)
    monkeypatch.delenv("KNORIA_SOURCE_CONTEXT", raising=False)
    monkeypatch.delenv("KNORIA_REALTIME", raising=False)
    monkeypatch.setattr(deploy_env_check, "_api_env", lambda: {"KNORIA_FILE_UPLOADS": "0"})


def test_with_no_profile_the_deploy_is_refused_before_aws_is_asked(monkeypatch, capsys):
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.setattr(deploy_env_check, "_worker_env", lambda: 1 / 0)
    monkeypatch.setattr(deploy_env_check, "_api_env", lambda: 1 / 0)

    assert deploy_env_check.main() == 1
    assert "AWS_PROFILE" in capsys.readouterr().out


def test_a_deploy_that_would_turn_split_questions_off_is_refused(monkeypatch, capsys):
    monkeypatch.setenv("AWS_PROFILE", "operator")
    for name in ("KNORIA_SPLIT_QUESTIONS", "KNORIA_TRUSTED_ROLES", "KNORIA_ALLOW_ENV_CHANGE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(deploy_env_check, "_worker_env", lambda: {"KNORIA_SPLIT_QUESTIONS": "1"})

    assert deploy_env_check.main() == 1
    assert "split questions are on" in capsys.readouterr().out
    monkeypatch.setenv("KNORIA_SPLIT_QUESTIONS", "1")
    assert deploy_env_check.main() == 0


def test_the_plan_switch_deployed_before_is_dropped_without_a_word(monkeypatch, capsys):
    """Phase 1 is gone (5b, 2026-10-07): the deploy that drops KNORIA_PLAN_SHADOW and
    KNORIA_PLAN_SHAPES from the worker goes; the check says nothing of them."""
    monkeypatch.setenv("AWS_PROFILE", "operator")
    for name in ("KNORIA_SPLIT_QUESTIONS", "KNORIA_TRUSTED_ROLES", "KNORIA_ALLOW_ENV_CHANGE"):
        monkeypatch.delenv(name, raising=False)
    deployed = {"KNORIA_PLAN_SHADOW": "1", "KNORIA_PLAN_SHAPES": "all"}
    monkeypatch.setattr(deploy_env_check, "_worker_env", lambda: deployed)

    assert deploy_env_check.main() == 0
    assert "PLAN" not in capsys.readouterr().out


def test_a_deploy_that_would_turn_stopping_questions_off_is_refused(monkeypatch, capsys):
    monkeypatch.setenv("AWS_PROFILE", "operator")
    for name in ("KNORIA_STOP_QUESTIONS", "KNORIA_TRUSTED_ROLES", "KNORIA_ALLOW_ENV_CHANGE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(deploy_env_check, "_worker_env", lambda: {"KNORIA_STOP_QUESTIONS": "1"})

    assert deploy_env_check.main() == 1
    assert "stopping questions is on" in capsys.readouterr().out
    monkeypatch.setenv("KNORIA_STOP_QUESTIONS", "1")
    assert deploy_env_check.main() == 0


def _operator(monkeypatch, api):
    monkeypatch.setenv("AWS_PROFILE", "operator")
    for name in ("KNORIA_TRUSTED_ROLES", "KNORIA_ALLOW_ENV_CHANGE", "KNORIA_SPLIT_QUESTIONS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(deploy_env_check, "_worker_env", lambda: {})
    monkeypatch.setattr(deploy_env_check, "_api_env", lambda: api)


@pytest.mark.parametrize("local", [None, "0"])
def test_a_deploy_that_would_turn_file_uploads_off_is_refused(monkeypatch, capsys, local):
    _operator(monkeypatch, {"KNORIA_FILE_UPLOADS": "1"})
    if local is not None:
        monkeypatch.setenv("KNORIA_FILE_UPLOADS", local)

    assert deploy_env_check.main() == 1
    assert "file uploads are on" in capsys.readouterr().out
    monkeypatch.setenv("KNORIA_FILE_UPLOADS", "1")
    assert deploy_env_check.main() == 0


def test_file_uploads_are_not_turned_on_before_their_readers_are_deployed(monkeypatch, capsys):
    """An API without the key at all is a release before file sources: none of it reads
    them yet. With the key (off), the readers are there, and the flag may go on."""
    _operator(monkeypatch, {})
    monkeypatch.setenv("KNORIA_FILE_UPLOADS", "1")

    assert deploy_env_check.main() == 1
    assert "cannot read file sources yet" in capsys.readouterr().out
    monkeypatch.setenv("KNORIA_FILE_UPLOADS", "0")
    assert deploy_env_check.main() == 0
    monkeypatch.setattr(deploy_env_check, "_api_env", lambda: {"KNORIA_FILE_UPLOADS": "0"})
    monkeypatch.setenv("KNORIA_FILE_UPLOADS", "1")
    assert deploy_env_check.main() == 0


@pytest.mark.parametrize("local", [None, "0"])
def test_a_deploy_that_would_turn_source_context_off_is_refused(monkeypatch, capsys, local):
    _operator(monkeypatch, {"KNORIA_SOURCE_CONTEXT": "1"})
    if local is not None:
        monkeypatch.setenv("KNORIA_SOURCE_CONTEXT", local)

    assert deploy_env_check.main() == 1
    assert "source context is on" in capsys.readouterr().out
    monkeypatch.setenv("KNORIA_SOURCE_CONTEXT", "1")
    assert deploy_env_check.main() == 0


def test_source_context_is_not_turned_on_before_its_readers_are_deployed(monkeypatch, capsys):
    """The first deploy is made with it off (SOURCE-CONTEXT.md): an API without the key is
    a release whose readers do not know knowledge schema 2."""
    _operator(monkeypatch, {"KNORIA_FILE_UPLOADS": "0"})
    monkeypatch.setenv("KNORIA_SOURCE_CONTEXT", "1")

    assert deploy_env_check.main() == 1
    assert "cannot read its knowledge yet" in capsys.readouterr().out
    monkeypatch.setenv("KNORIA_SOURCE_CONTEXT", "0")
    assert deploy_env_check.main() == 0
    monkeypatch.setattr(deploy_env_check, "_api_env", lambda: {"KNORIA_SOURCE_CONTEXT": "0"})
    monkeypatch.setenv("KNORIA_SOURCE_CONTEXT", "1")
    assert deploy_env_check.main() == 0


@pytest.mark.parametrize("local", [None, "0"])
def test_a_deploy_that_would_turn_realtime_off_is_refused(monkeypatch, capsys, local):
    _operator(monkeypatch, {"KNORIA_REALTIME": "1"})
    if local is not None:
        monkeypatch.setenv("KNORIA_REALTIME", local)

    assert deploy_env_check.main() == 1
    assert "realtime notifications are on" in capsys.readouterr().out
    monkeypatch.setenv("KNORIA_REALTIME", "1")
    assert deploy_env_check.main() == 0


def test_realtime_is_not_turned_on_before_its_endpoint_is_deployed(monkeypatch, capsys):
    """The first app deploy after the data stream is made with it off (REALTIME.md): an
    API without the key is a release with no WebSocket API, fanout or ticket route."""
    _operator(monkeypatch, {"KNORIA_FILE_UPLOADS": "0"})
    monkeypatch.setenv("KNORIA_REALTIME", "1")

    assert deploy_env_check.main() == 1
    assert "no realtime endpoint yet" in capsys.readouterr().out
    monkeypatch.setenv("KNORIA_REALTIME", "0")
    assert deploy_env_check.main() == 0
    monkeypatch.setattr(deploy_env_check, "_api_env", lambda: {"KNORIA_REALTIME": "0"})
    monkeypatch.setenv("KNORIA_REALTIME", "1")
    assert deploy_env_check.main() == 0
