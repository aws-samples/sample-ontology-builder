"""scripts/deploy_env_check.py: a deploy with no AWS profile is refused before AWS is asked,
so a machine without ~/.config/knoria/aws.env cannot deploy as whatever credentials it has."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    import deploy_env_check
    import membership_release
finally:
    sys.path.pop(0)


@pytest.fixture(autouse=True)
def api_with_uploads_off(monkeypatch):
    """The API deployed with the file upload flag off, and local.env leaving it off."""
    monkeypatch.delenv("KNORIA_FILE_UPLOADS", raising=False)
    monkeypatch.delenv("KNORIA_SOURCE_CONTEXT", raising=False)
    monkeypatch.delenv("KNORIA_REALTIME", raising=False)
    monkeypatch.delenv("KNORIA_ONTOP", raising=False)
    monkeypatch.delenv("KNORIA_ONTOP_PROJECT", raising=False)
    monkeypatch.delenv("KNORIA_SPEC_ENGINE", raising=False)
    monkeypatch.delenv("KNORIA_MEMBERSHIP_WRITES", raising=False)
    monkeypatch.setattr(membership_release, "problems", lambda *_, **__: [])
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
    """Phase 1 is gone: the deploy that drops KNORIA_PLAN_SHADOW and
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
    """The first deploy is made with it off (docs/engineering/sources-and-documents.md): an API
    without the key is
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
    """The first app deploy after the data stream is made with it off
    (docs/engineering/realtime.md): an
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


@pytest.mark.parametrize("allowed", [False, True])
def test_ontop_protocol_is_required_before_new_app_even_with_env_override(
    monkeypatch, capsys, allowed
):
    _operator(monkeypatch, {})
    monkeypatch.setenv("KNORIA_ONTOP", "1")
    if allowed:
        monkeypatch.setenv("KNORIA_ALLOW_ENV_CHANGE", "1")
    monkeypatch.setattr(
        deploy_env_check, "_worker_env", lambda: {"KNORIA_ONTOP_FUNCTION_NAME": "translator"}
    )
    seen = []
    monkeypatch.setattr(deploy_env_check, "_ontop_ready", lambda name: seen.append(name) or False)
    assert deploy_env_check.main() == 1
    assert seen == ["translator"]
    assert "deploy Knoria-Ontop before" in capsys.readouterr().out
    monkeypatch.setattr(deploy_env_check, "_ontop_ready", lambda _: True)
    assert deploy_env_check.main() == 0


def test_first_ontop_activation_can_use_the_translator_from_its_deployed_stack(monkeypatch):
    _operator(monkeypatch, {})
    monkeypatch.setenv("KNORIA_ONTOP_PROJECT", "enabled")
    monkeypatch.setenv("KNORIA_ALLOW_ENV_CHANGE", "1")
    seen = []
    monkeypatch.setattr(deploy_env_check, "_ontop_ready", lambda name: seen.append(name) or True)
    assert deploy_env_check.main() == 0
    assert seen == [""]


def test_membership_writer_waits_for_all_readers_and_rollback_target(monkeypatch, capsys):
    _operator(monkeypatch, {})
    monkeypatch.setenv("KNORIA_SPEC_ENGINE", "llm_membership")
    monkeypatch.setenv("KNORIA_MEMBERSHIP_WRITES", "1")
    monkeypatch.setenv("KNORIA_ALLOW_ENV_CHANGE", "1")
    monkeypatch.setattr(
        membership_release, "problems", lambda *_, **__: ["membership reader missing"]
    )
    assert deploy_env_check.main() == 1
    assert "membership reader missing" in capsys.readouterr().out
    monkeypatch.setattr(membership_release, "problems", lambda *_, **__: [])
    assert deploy_env_check.main() == 0


def test_default_writer_checks_history_without_requesting_activation(monkeypatch):
    _operator(monkeypatch, {})
    seen = []
    monkeypatch.setattr(
        membership_release,
        "problems",
        lambda _, *, write_enabled: seen.append(write_enabled) or [],
    )
    assert deploy_env_check.main() == 0
    assert seen == [False]


def test_write_activation_is_checked_even_when_the_model_writer_is_still_llm(monkeypatch):
    _operator(monkeypatch, {})
    monkeypatch.setenv("KNORIA_MEMBERSHIP_WRITES", "1")
    seen = []
    monkeypatch.setattr(
        membership_release,
        "problems",
        lambda _, *, write_enabled: seen.append(write_enabled) or [],
    )
    assert deploy_env_check.main() == 0
    assert seen == [True]


@pytest.mark.parametrize("value", ["true", "yes", "on", " 1 "])
def test_bad_write_flags_cannot_use_the_environment_override(monkeypatch, value):
    _operator(monkeypatch, {})
    monkeypatch.setenv("KNORIA_MEMBERSHIP_WRITES", value)
    monkeypatch.setenv("KNORIA_ALLOW_ENV_CHANGE", "1")
    monkeypatch.setattr(
        membership_release,
        "problems",
        lambda *_, **__: pytest.fail("a malformed switch is not a reader request"),
    )
    assert deploy_env_check.main() == 1


@pytest.mark.parametrize(
    ("version", "state", "updated", "ready"),
    [
        ("1", "Active", "Successful", True),
        (None, "Active", "Successful", False),
        ("2", "Active", "Successful", False),
        (1, "Active", "Successful", False),
        ("1", "Pending", "Successful", False),
        ("1", "Active", "InProgress", False),
    ],
)
def test_ontop_protocol_needs_exact_deployed_capability(
    monkeypatch, version, state, updated, ready
):
    called = []

    def config(*, FunctionName):
        called.append(FunctionName)
        return {
            "State": state,
            "LastUpdateStatus": updated,
            "Environment": {"Variables": {"KNORIA_ONTOP_PROTOCOL": version}},
        }

    monkeypatch.setattr(
        deploy_env_check.boto3,
        "client",
        lambda _: SimpleNamespace(get_function_configuration=config),
    )
    assert deploy_env_check._ontop_protocol("registered-translator") is ready
    assert called == ["registered-translator"]


def test_ontop_configuration_read_failure_stays_closed(monkeypatch, capsys):
    def failed(_):
        raise RuntimeError("private AWS endpoint")

    monkeypatch.setattr(deploy_env_check.boto3, "client", failed)
    assert deploy_env_check._ontop_protocol("registered-translator") is False
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("wired", ["", "stack-translator"])
@pytest.mark.parametrize("status", ["CREATE_COMPLETE", "UPDATE_COMPLETE"])
def test_ontop_stack_reader_first_preparation_supports_new_and_existing_wiring(
    monkeypatch, wired, status
):
    cloudformation = SimpleNamespace(
        describe_stacks=lambda **_: {"Stacks": [{"StackStatus": status}]},
        get_paginator=lambda _: SimpleNamespace(
            paginate=lambda **_: [
                {"StackResourceSummaries": []},
                {
                    "StackResourceSummaries": [
                        {
                            "ResourceType": "AWS::Lambda::Function",
                            "LogicalResourceId": "TranslatorA1",
                            "PhysicalResourceId": "stack-translator",
                        }
                    ]
                },
            ]
        ),
    )
    monkeypatch.setattr(deploy_env_check.boto3, "client", lambda _: cloudformation)
    checked = []
    monkeypatch.setattr(
        deploy_env_check, "_ontop_protocol", lambda name: checked.append(name) or True
    )
    assert deploy_env_check._ontop_ready(wired)
    assert checked == ["stack-translator"]
    assert not deploy_env_check._ontop_ready("another-function")


@pytest.mark.parametrize(
    "status",
    ["CREATE_IN_PROGRESS", "UPDATE_IN_PROGRESS", "UPDATE_ROLLBACK_COMPLETE", "DELETE_COMPLETE"],
)
def test_updated_translator_cannot_pass_while_router_stack_is_not_ready(monkeypatch, status):
    cloudformation = SimpleNamespace(
        describe_stacks=lambda **_: {"Stacks": [{"StackStatus": status}]},
        get_paginator=lambda _: pytest.fail("unsettled stack is rejected first"),
    )
    monkeypatch.setattr(deploy_env_check.boto3, "client", lambda _: cloudformation)
    monkeypatch.setattr(
        deploy_env_check, "_ontop_protocol", lambda _: pytest.fail("Lambda alone is insufficient")
    )
    assert not deploy_env_check._ontop_ready("translator")
