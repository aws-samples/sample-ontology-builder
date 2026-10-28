"""The CloudShell deploy (deploy.sh, destroy.sh, preflight.sh and their CodeBuild templates)
agrees with what it deploys: one CodeBuild policy in three places, every stack main.ts
makes torn down, the models the app calls checked, the caller's checked actions in the
policy written for the caller, and the default settings named as the infra reads them.
Read as files only; nothing here reaches AWS."""

import fnmatch
import json
import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).parents[2]
IAM = ROOT / "docs/deployment/iam"


class _CloudFormationLoader(yaml.SafeLoader):
    """Reads !Ref, !Sub, !GetAtt and the other short forms as their plain values."""


def _tag(loader: yaml.SafeLoader, _suffix: str, node: yaml.Node) -> Any:
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    return loader.construct_mapping(node)  # type: ignore[arg-type]


_CloudFormationLoader.add_multi_constructor("!", _tag)


def _template(name: str) -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.load((ROOT / name).read_text(), _CloudFormationLoader)
    return loaded


def _codebuild_policy(template: dict[str, Any]) -> list[dict[str, Any]]:
    role = template["Resources"]["CodeBuildServiceRole"]["Properties"]
    [policy] = role["Policies"]
    statements: list[dict[str, Any]] = policy["PolicyDocument"]["Statement"]
    return statements


def _stack_ids() -> set[str]:
    main = (ROOT / "packages/infra/main.ts").read_text()
    return set(re.findall(r"new \w+Stack\(app, '(Knoria-[A-Za-z]+)'", main))


def test_both_codebuild_roles_hold_the_documented_policy_and_nothing_else():
    documented = json.loads((IAM / "codebuild-policy.json").read_text())["Statement"]
    for name in ("deploy-codebuild.yml", "destroy-codebuild.yml"):
        assert _codebuild_policy(_template(name)) == documented, name


def test_the_deploy_build_runs_on_large_arm_with_docker_for_three_hours():
    project = _template("deploy-codebuild.yml")["Resources"]["CodeBuildProject"]["Properties"]
    environment = project["Environment"]
    assert environment["Type"] == "ARM_CONTAINER"
    assert environment["ComputeType"] == "BUILD_GENERAL1_LARGE"
    assert environment["PrivilegedMode"] is True
    assert project["TimeoutInMinutes"] == 180
    assert "scripts/cloudshell/build-deploy.sh" in project["Source"]["BuildSpec"]


def test_every_stack_main_ts_makes_is_deployed_and_torn_down():
    stacks = _stack_ids()
    assert {"Knoria-App", "Knoria-Data", "Knoria-Edge", "Knoria-Graph", "Knoria-Ontop"} <= stacks
    deploy = (ROOT / "scripts/cloudshell/build-deploy.sh").read_text()
    assert "deploy --all" in deploy  # every stack the app makes, in dependency order
    destroy = (ROOT / "scripts/cloudshell/build-destroy.sh").read_text()
    deleted = set(re.findall(r"delete_stack (Knoria-[A-Za-z]+) ", destroy))
    assert deleted == stacks


def test_destroy_names_only_knoria_resources():
    destroy = (ROOT / "scripts/cloudshell/build-destroy.sh").read_text()
    for prefix in re.findall(r"starts_with\(\w+, '([^']+)'\)", destroy):
        assert prefix.lower().startswith(("knoria", "kcopy_")), prefix
    for value in re.findall(r"Key=aws:cloudformation:stack-name,Values=(\S+)\"", destroy):
        assert value == "$1"  # a Knoria stack name, given by the caller
    assert set(re.findall(r"tagged_with_stack (\S+) ", destroy)) <= _stack_ids()


def test_preflight_asks_the_models_the_app_is_deployed_with():
    main = (ROOT / "packages/infra/main.ts").read_text()
    deployed = set(re.findall(r"'(global\.anthropic\.claude-[a-z0-9.-]+)'", main))
    preflight = (ROOT / "preflight.sh").read_text()
    profiles = re.search(r"CLAUDE_PROFILES=\(([^)]*)\)", preflight)
    assert profiles and set(profiles.group(1).split()) == deployed
    app = (ROOT / "packages/infra/stacks/app-stack.ts").read_text()
    [embeddings] = set(re.findall(r"(amazon\.nova-[a-z0-9.:-]+)", app))
    assert f"EMBEDDINGS_MODEL={embeddings}" in preflight


def test_every_action_preflight_simulates_for_the_caller_is_in_the_caller_policy():
    policy = json.loads((IAM / "deploy-user-policy.json").read_text())["Statement"]
    granted = [
        a for s in policy for a in ([s["Action"]] if isinstance(s["Action"], str) else s["Action"])
    ]
    preflight = (ROOT / "preflight.sh").read_text()
    section = preflight[preflight.index('simulate_on "arn') : preflight.index('echo "2. ')]
    simulated = set(re.findall(r"\b([a-z0-9-]+:[A-Z][A-Za-z]+)\b", section))
    assert simulated
    for action in simulated:
        assert any(fnmatch.fnmatchcase(action, g) for g in granted), action


def test_the_default_settings_are_names_the_infra_reads():
    deploy = (ROOT / "deploy.sh").read_text()
    defaults = deploy[deploy.index("default_settings() {") :]
    defaults = defaults[: defaults.index("\nEOF")]
    names = re.findall(r"^(KNORIA_[A-Z_]+)=", defaults, re.M)
    assert names
    infra = (ROOT / "packages/infra/main.ts").read_text()
    for name in names:
        assert f"process.env.{name}" in infra, name
