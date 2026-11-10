"""Writer activation reads deployed capabilities, never relying on local flags."""

import sys
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
import membership_release as release


@pytest.fixture
def deployment(monkeypatch):
    functions = {
        name: {
            "State": "Active",
            "LastUpdateStatus": "Successful",
            "Environment": {
                "Variables": {
                    release.VERSION_KEY: "1",
                    "KNORIA_COMMIT": "reader-release",
                    release.WRITE_KEY: "0",
                }
            },
        }
        for name in (*release.FUNCTIONS, "McpFunction")
    }
    runtimes = {
        name: {
            "status": "READY",
            "environmentVariables": {
                release.VERSION_KEY: "1",
                "KNORIA_COMMIT": "reader-release",
                release.WRITE_KEY: "0",
            },
        }
        for name in release.RUNTIMES
    }
    endpoints = {
        name: {"status": "READY", "liveVersion": "7", "targetVersion": "7"}
        for name in release.RUNTIMES
    }
    resources = [
        {
            "ResourceType": "AWS::Lambda::Function",
            "LogicalResourceId": name + "0000",
            "PhysicalResourceId": name,
        }
        for name in functions
    ] + [
        {
            "ResourceType": "AWS::BedrockAgentCore::Runtime",
            "LogicalResourceId": name + "0000",
            "PhysicalResourceId": "arn:runtime/" + name,
        }
        for name in runtimes
    ]
    requested_versions = []

    def get_runtime(*, agentRuntimeId, agentRuntimeVersion):
        requested_versions.append((agentRuntimeId, agentRuntimeVersion))
        return runtimes[agentRuntimeId]

    clients = {
        "lambda": SimpleNamespace(
            get_function_configuration=lambda *, FunctionName: functions[FunctionName]
        ),
        "bedrock-agentcore-control": SimpleNamespace(
            get_agent_runtime=get_runtime,
            get_agent_runtime_endpoint=lambda *, agentRuntimeId, endpointName: endpoints[
                agentRuntimeId
            ],
        ),
    }
    monkeypatch.setattr(release, "tag_commit", lambda _: "reader-release")
    monkeypatch.setattr(release, "activated", lambda *_: False)
    monkeypatch.setattr(release, "membership_reader", lambda *_, **__: True)
    monkeypatch.setattr(release, "_resources", lambda: resources)
    monkeypatch.setattr(release.boto3, "client", lambda service: clients[service])
    return SimpleNamespace(
        api={
            "KNORIA_COMMIT": "reader-release",
            release.VERSION_KEY: "1",
            release.WRITE_KEY: "0",
        },
        functions=functions,
        runtimes=runtimes,
        endpoints=endpoints,
        resources=resources,
        versions=requested_versions,
    )


def test_every_deployed_reader_and_live_endpoint_version_is_checked(deployment):
    assert release.problems(deployment.api) == []
    assert sorted(deployment.versions) == sorted((name, "7") for name in release.RUNTIMES)


@pytest.mark.parametrize("name", [*release.FUNCTIONS, "McpFunction"])
def test_any_old_lambda_reader_blocks_writer_activation(deployment, name):
    deployment.functions[name]["Environment"]["Variables"].pop(release.VERSION_KEY)
    assert release.problems(deployment.api) == [
        f"membership: {name} is not a ready v1 reader at deployed-app"
    ]


@pytest.mark.parametrize("name", release.RUNTIMES)
def test_any_old_agentcore_reader_blocks_writer_activation(deployment, name):
    deployment.runtimes[name]["environmentVariables"].pop(release.VERSION_KEY)
    assert release.problems(deployment.api) == [
        f"membership: {name} is not a ready v1 reader at deployed-app"
    ]


@pytest.mark.parametrize("name", release.RUNTIMES)
def test_endpoint_moving_to_another_version_blocks_activation(deployment, name):
    deployment.endpoints[name]["targetVersion"] = "8"
    assert release.problems(deployment.api) == [
        f"membership: {name} reader endpoint is not settled"
    ]
    assert (name, "7") not in deployment.versions


def test_reader_versions_must_belong_to_one_rollback_release(deployment):
    deployment.functions["AnalysisWorker"]["Environment"]["Variables"]["KNORIA_COMMIT"] = "older"
    assert "AnalysisWorker" in release.problems(deployment.api)[0]


def test_a_nonready_reader_does_not_pass_on_metadata_alone(deployment):
    deployment.functions["ApiFunction"]["LastUpdateStatus"] = "InProgress"
    assert "ApiFunction" in release.problems(deployment.api)[0]


def test_rollback_release_must_explicitly_read_membership(deployment, monkeypatch):
    monkeypatch.setattr(release, "membership_reader", lambda *_, **kw: not kw.get("ref"))
    assert "rollback release" in release.problems(deployment.api)[0]


def test_tag_disagreement_cannot_select_another_rollback_floor(deployment):
    assert "identify the running" in release.problems({"KNORIA_COMMIT": "other"})[0]


def test_absent_or_ambiguous_required_resource_blocks_without_exposing_aws_details(deployment):
    deployment.resources.append(deepcopy(deployment.resources[0]))
    assert release.problems(deployment.api) == [
        "membership: cannot verify every live reader; writer activation is blocked"
    ]


def test_remote_mcp_is_optional_only_when_its_resource_does_not_exist(deployment):
    deployment.resources[:] = [
        row for row in deployment.resources if row["PhysicalResourceId"] != "McpFunction"
    ]
    assert release.problems(deployment.api) == []


def test_aws_failure_is_closed_and_does_not_print_private_error_details(deployment, monkeypatch):
    def failed():
        raise RuntimeError("private endpoint")

    monkeypatch.setattr(release, "_resources", failed)
    found = release.problems(deployment.api)
    assert len(found) == 1 and "blocked" in found[0]
    assert "private" not in found[0]


def test_reader_only_deploy_before_first_activation_can_still_use_an_old_reader(
    deployment, monkeypatch
):
    monkeypatch.setattr(release, "membership_reader", lambda *_: False)
    monkeypatch.setattr(
        release, "_resources", lambda: pytest.fail("no activation readiness scan for writes=0")
    )
    assert release.problems(deployment.api, write_enabled=False) == []


def test_after_activation_writes_off_keeps_the_reader_requirement(deployment, monkeypatch):
    monkeypatch.setattr(release, "activated", lambda *_: True)
    monkeypatch.setattr(release, "membership_reader", lambda *_: False)
    assert release.problems(deployment.api, write_enabled=False) == [
        "membership: activated storage requires a v1-compatible candidate"
    ]
    monkeypatch.setattr(release, "membership_reader", lambda *_: True)
    monkeypatch.setattr(
        release, "tag_commit", lambda *_: pytest.fail("reader compatibility is not ancestry")
    )
    assert release.problems(deployment.api, write_enabled=False) == []


@pytest.mark.parametrize("kind", ["function", "runtime"])
def test_first_activation_requires_deployed_writers_to_still_be_off(deployment, kind):
    if kind == "function":
        deployment.functions["AnalysisWorker"]["Environment"]["Variables"][release.WRITE_KEY] = "1"
    else:
        deployment.runtimes["Answerer"]["environmentVariables"][release.WRITE_KEY] = "1"
    assert release.problems(deployment.api)


def test_later_writer_deploy_accepts_the_existing_activation_history(deployment, monkeypatch):
    monkeypatch.setattr(release, "activated", lambda *_: True)
    deployment.api[release.WRITE_KEY] = "1"
    for config in deployment.functions.values():
        config["Environment"]["Variables"][release.WRITE_KEY] = "1"
    for config in deployment.runtimes.values():
        config["environmentVariables"][release.WRITE_KEY] = "1"
    assert release.problems(deployment.api) == []


@pytest.mark.parametrize("value", [None, True, 1, "yes", "true", " 1 "])
def test_invalid_live_write_flags_never_mean_off(deployment, value):
    deployment.functions["AnalysisWorker"]["Environment"]["Variables"][release.WRITE_KEY] = value
    assert release.problems(deployment.api)


def test_unknown_activation_history_blocks_before_aws_readiness_checks(deployment, monkeypatch):
    def unknown(*_):
        raise release.Unknown("membership: history unavailable")

    monkeypatch.setattr(release, "activated", unknown)
    monkeypatch.setattr(release, "_resources", lambda: pytest.fail("history must be established"))
    assert release.problems(deployment.api, write_enabled=False) == [
        "membership: history unavailable"
    ]


@pytest.fixture
def command(monkeypatch):
    import deployed_commit

    events = []
    monkeypatch.delenv("KNORIA_SPEC_ENGINE", raising=False)
    monkeypatch.setenv(release.WRITE_KEY, "0")
    monkeypatch.setattr(deployed_commit, "deployed_env", lambda: {"raw": "deployed environment"})

    def checked(api, *, write_enabled):
        assert api == {"raw": "deployed environment"}
        events.append(("checked", write_enabled))
        return []

    monkeypatch.setattr(release, "problems", checked)
    monkeypatch.setattr(release, "mark", lambda: events.append(("marked", True)))
    monkeypatch.setattr(release, "read", lambda: "")
    monkeypatch.setattr(release, "membership_reader", lambda *_: True)

    def invoke(*args):
        monkeypatch.setattr(sys, "argv", ["membership_release.py", *args])
        return release.main()

    return SimpleNamespace(events=events, invoke=invoke)


def test_read_only_preflight_never_marks_even_when_the_requested_writer_is_enabled(
    command, monkeypatch
):
    monkeypatch.setenv(release.WRITE_KEY, "1")
    assert command.invoke() == 0
    assert command.events == [("checked", True)]


def test_last_writer_deploy_step_marks_only_after_all_readiness_checks(command, monkeypatch):
    monkeypatch.setenv(release.WRITE_KEY, "1")
    assert command.invoke("--before-deploy") == 0
    assert command.events == [("checked", True), ("marked", True)]


def test_last_reader_only_step_never_marks(command):
    assert command.invoke("--before-deploy") == 0
    assert command.events == [("checked", False)]


def test_failed_readiness_cannot_establish_an_activation_floor(command, monkeypatch):
    monkeypatch.setenv(release.WRITE_KEY, "1")
    monkeypatch.setattr(release, "problems", lambda *_, **__: ["not ready"])
    assert command.invoke("--before-deploy") == 1
    assert command.events == []


def test_unconfirmed_mark_refuses_the_final_writer_deploy_step(command, monkeypatch):
    monkeypatch.setenv(release.WRITE_KEY, "1")

    def failed():
        raise release.Unknown("membership: remote marker not confirmed")

    monkeypatch.setattr(release, "mark", failed)
    assert command.invoke("--before-deploy") == 1
    assert command.events == [("checked", True)]


def test_all_stack_bootstrap_is_off_only_and_does_not_need_a_deployed_api(command, monkeypatch):
    import deployed_commit

    monkeypatch.setattr(
        deployed_commit, "deployed_env", lambda: pytest.fail("bootstrap has no API yet")
    )
    assert command.invoke("--all-stacks") == 0
    assert command.events == []
    monkeypatch.setenv(release.WRITE_KEY, "1")
    assert command.invoke("--all-stacks") == 1
    assert command.events == []


def test_all_stack_update_cannot_erase_a_reader_after_activation(command, monkeypatch):
    monkeypatch.setattr(release, "read", lambda: "first-writer-release")
    monkeypatch.setattr(release, "membership_reader", lambda *_: False)
    assert command.invoke("--all-stacks") == 1
    assert command.events == []
    monkeypatch.setattr(release, "membership_reader", lambda *_: True)
    assert command.invoke("--all-stacks") == 0
    assert command.events == []


@pytest.mark.parametrize("mode", ["--before-deploy", "--all-stacks"])
@pytest.mark.parametrize("value", ["true", "yes", "on", " 1 "])
def test_nonprotocol_local_flag_never_reaches_admission_or_mark(command, monkeypatch, mode, value):
    monkeypatch.setenv(release.WRITE_KEY, value)
    assert command.invoke(mode) == 1
    assert command.events == []
