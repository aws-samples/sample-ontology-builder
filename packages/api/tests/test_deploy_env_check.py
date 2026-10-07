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


def test_a_deploy_that_would_turn_stopping_questions_off_is_refused(monkeypatch, capsys):
    monkeypatch.setenv("AWS_PROFILE", "operator")
    for name in ("KNORIA_STOP_QUESTIONS", "KNORIA_TRUSTED_ROLES", "KNORIA_ALLOW_ENV_CHANGE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(deploy_env_check, "_worker_env", lambda: {"KNORIA_STOP_QUESTIONS": "1"})

    assert deploy_env_check.main() == 1
    assert "stopping questions is on" in capsys.readouterr().out
    monkeypatch.setenv("KNORIA_STOP_QUESTIONS", "1")
    assert deploy_env_check.main() == 0


def _plan_env(monkeypatch, deployed, **local):
    monkeypatch.setenv("AWS_PROFILE", "operator")
    for name in (
        "KNORIA_SPLIT_QUESTIONS",
        "KNORIA_TRUSTED_ROLES",
        "KNORIA_ALLOW_ENV_CHANGE",
        "KNORIA_PLAN_SHADOW",
        "KNORIA_PLAN_SHAPES",
    ):
        monkeypatch.delenv(name, raising=False)
    for name, value in local.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(deploy_env_check, "_worker_env", lambda: deployed)


def test_a_plan_shape_the_tree_does_not_name_is_refused_whatever_is_allowed(monkeypatch, capsys):
    # The worker's settings would refuse it before every question.
    _plan_env(
        monkeypatch,
        {"KNORIA_PLAN_SHADOW": "1"},
        KNORIA_PLAN_SHADOW="1",
        KNORIA_PLAN_SHAPES="single,everything",
        KNORIA_ALLOW_ENV_CHANGE="1",
    )
    assert deploy_env_check.main() == 1
    assert "everything" in capsys.readouterr().out


def test_the_plan_turned_off_altogether_is_refused_a_shape_taken_out_is_said(monkeypatch, capsys):
    deployed = {"KNORIA_PLAN_SHADOW": "1", "KNORIA_PLAN_SHAPES": "single"}
    _plan_env(monkeypatch, deployed)
    assert deploy_env_check.main() == 1
    assert "plan compiler is on in the deployed app" in capsys.readouterr().out
    # Reverting a switch keeps the shadow: allowed, and said by name.
    _plan_env(monkeypatch, deployed, KNORIA_PLAN_SHADOW="1")
    assert deploy_env_check.main() == 0
    assert "switches off single" in capsys.readouterr().out
    _plan_env(monkeypatch, deployed, KNORIA_PLAN_SHADOW="1", KNORIA_PLAN_SHAPES="single,derived")
    assert deploy_env_check.main() == 0
    assert "switches on derived" in capsys.readouterr().out


def test_a_plan_only_key_in_the_shapes_is_refused_as_no_switch(monkeypatch, capsys):
    # The plan answers a plan-only construct always (query/plan_only.py): not switched.
    _plan_env(
        monkeypatch,
        {"KNORIA_PLAN_SHADOW": "1"},
        KNORIA_PLAN_SHADOW="1",
        KNORIA_PLAN_SHAPES="single,over.inner_calendar",
        KNORIA_ALLOW_ENV_CHANGE="1",
    )
    assert deploy_env_check.main() == 1
    assert "plan-only" in capsys.readouterr().out
