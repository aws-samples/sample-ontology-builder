"""scripts/deploy_env_check.py: a deploy with no AWS profile is refused before AWS is asked,
so a machine without ~/.config/knoria/aws.env cannot deploy as whatever credentials it has."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
try:
    import deploy_env_check
finally:
    sys.path.pop(0)


def test_with_no_profile_the_deploy_is_refused_before_aws_is_asked(monkeypatch, capsys):
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.setattr(deploy_env_check, "_worker_env", lambda: 1 / 0)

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
