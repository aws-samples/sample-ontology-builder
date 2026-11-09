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
                "Variables": {release.VERSION_KEY: "1", "KNORIA_COMMIT": "reader-release"}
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
    monkeypatch.setattr(release, "membership_reader", lambda *_, **__: True)
    monkeypatch.setattr(release, "_resources", lambda: resources)
    monkeypatch.setattr(release.boto3, "client", lambda service: clients[service])
    return SimpleNamespace(
        api={"KNORIA_COMMIT": "reader-release"},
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
