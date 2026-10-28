"""The CloudShell deploy (deploy.sh, destroy.sh, preflight.sh and their CodeBuild templates)
agrees with what it deploys: one CodeBuild policy in three places, every stack main.ts
makes torn down, the models the app calls checked, the caller's checked actions in the
policy written for the caller, and the default settings named as the infra reads them.
Read as files only; nothing here reaches AWS."""

import fnmatch
import json
import os
import re
import subprocess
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


# --------------------------------------------------------------------------
# The app's region: chosen, never fixed (scripts/cloudshell/region.sh)
# --------------------------------------------------------------------------

REGION_SH = ROOT / "scripts/cloudshell/region.sh"
SCRIPTS = (
    "deploy.sh",
    "destroy.sh",
    "preflight.sh",
    "scripts/cloudshell/region.sh",
    "scripts/cloudshell/build-deploy.sh",
    "scripts/cloudshell/build-destroy.sh",
    "deploy-codebuild.yml",
    "destroy-codebuild.yml",
)
_REGION_NAME = re.compile(r"\b[a-z]{2}(?:-[a-z]+)+-\d\b")
# us-east-1 where it is inherent, nowhere else: the CloudFront web ACL (Knoria-Edge), ECR
# Public's login, and S3's refusal of a us-east-1 LocationConstraint.
_INHERENT_US_EAST_1 = (
    re.compile(r"^EDGE_REGION=us-east-1$"),
    re.compile(r"aws ecr-public get-login-password --region us-east-1 \|"),
    re.compile(r'if \[\[ "\$REGION" == us-east-1 \]\]; then'),
)


def _code_lines(name: str) -> list[str]:
    """The script's lines without comments, help text or the region menu's list."""
    text = (ROOT / name).read_text()
    text = re.sub(r"\nKNORIA_REGIONS=\(.*?\n\)", "\n", text, flags=re.S)
    text = re.sub(r"cat <<EOF\n.*?\nEOF", "", text, flags=re.S)
    lines = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#") or line.startswith("echo ") or line.startswith("read "):
            continue
        lines.append(line)
    return lines


def test_no_script_fixes_a_region_but_where_us_east_1_is_inherent():
    for name in SCRIPTS:
        for line in _code_lines(name):
            for region in _REGION_NAME.findall(line):
                assert region == "us-east-1", (name, line)
                assert any(p.search(line) for p in _INHERENT_US_EAST_1), (name, line)


def test_each_entry_point_resolves_the_region_before_it_uses_one():
    for name in ("deploy.sh", "destroy.sh", "preflight.sh"):
        text = (ROOT / name).read_text()
        assert 'source "$SCRIPT_DIR/scripts/cloudshell/region.sh"' in text, name
        assert 'REGION_FLAG="${2:?}"' in text, name
        before = text[: text.index('resolve_region "$REGION_FLAG"')]
        # destroy.sh looks for Knoria per listed region ($r) first, to preselect one.
        assert not re.search(r"\$\{?REGION\b(?!_)", before), name


def _resolve(*args: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    script = (
        f'source "{REGION_SH}"; resolve_region "$@"; '
        'echo "$REGION|$REGION_FROM|$AWS_REGION|$AWS_DEFAULT_REGION"'
    )
    return subprocess.run(
        ["bash", "-c", script, "resolve", *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env={"PATH": os.environ["PATH"], **env},
        check=False,
    )


def test_without_a_terminal_the_flag_then_aws_region_then_aws_default_region_decide():
    both = {"AWS_REGION": "eu-west-1", "AWS_DEFAULT_REGION": "us-west-2"}
    assert _resolve("ap-northeast-1", env=both).stdout.strip() == (
        "ap-northeast-1|--region|ap-northeast-1|ap-northeast-1"
    )
    assert _resolve("", env=both).stdout.strip().startswith("eu-west-1|")
    assert _resolve("", env={"AWS_DEFAULT_REGION": "us-west-2"}).stdout.strip() == (
        "us-west-2|this shell's AWS_REGION|us-west-2|us-west-2"
    )
    none = _resolve("", env={})
    assert none.returncode == 1 and "give --region" in none.stderr
    bad = _resolve("seoul", env={})
    assert bad.returncode == 1 and "not a region name" in bad.stderr


def _menu(answers: str, default: str, *found: str, session: str = "") -> str:
    script = (
        f'source "{REGION_SH}"; SESSION_REGION="{session}"; '
        'choose_region "$@" >/dev/null 2>&1; echo "$REGION"'
    )
    done = subprocess.run(
        ["bash", "-c", script, "menu", default, *found],
        input=answers,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def test_the_menu_takes_enter_a_number_or_a_name_and_asks_again_otherwise():
    assert _menu("\n", "ap-northeast-2") == "ap-northeast-2"
    assert _menu("3\n", "ap-northeast-2") == _region_list()[2]
    assert _menu("me-central-1\n", "") == "me-central-1"
    assert _menu("\n99\nnope\n2\n", "") == _region_list()[1]


def _default(*found: str, session: str) -> str:
    script = f'source "{REGION_SH}"; SESSION_REGION="{session}"; region_default "$@"'
    done = subprocess.run(
        ["bash", "-c", script, "default", *found], capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def test_the_preselected_region_is_where_knoria_is_else_this_shells():
    assert _default(session="eu-central-1") == "eu-central-1"
    assert _default(session="") == ""
    assert _default("us-west-2", session="eu-central-1") == "us-west-2"
    assert _default("ap-northeast-1", "us-west-2", session="us-west-2") == "us-west-2"


def _region_list() -> list[str]:
    match = re.search(r"\nKNORIA_REGIONS=\(([^)]*)\)", REGION_SH.read_text())
    assert match
    return match.group(1).split()


def test_the_menu_offers_at_least_the_regions_knoria_is_known_to_deploy_to():
    regions = _region_list()
    assert regions[0] == "ap-northeast-2"
    assert {"ap-northeast-2", "us-east-1", "us-west-2", "ap-northeast-1", "eu-central-1"} <= set(
        regions
    )
    assert len(regions) == len(set(regions))


def test_preflight_checks_the_services_region_sh_names_and_neptunes_engine():
    preflight = (ROOT / "preflight.sh").read_text()
    assert '"${KNORIA_REGION_SERVICES[@]}"' in preflight
    assert "/aws/service/global-infrastructure/regions/$REGION/services" in preflight
    services = re.search(r"\nKNORIA_REGION_SERVICES=\(([^)]*)\)", REGION_SH.read_text())
    assert services
    named = set(services.group(1).split())
    for needed in (
        "bedrock-agentcore",
        "s3vectors",
        "neptune",
        "bedrock-runtime",
        "athena",
        "glue",
    ):
        assert needed in named, needed
    graph = (ROOT / "packages/infra/stacks/graph-stack.ts").read_text()
    assert re.search(r"engineVersion: '[0-9.]+'", graph)  # what preflight reads


def test_the_app_region_reaches_cdk_from_the_build_and_main_ts_fixes_only_the_edge():
    build = (ROOT / "scripts/cloudshell/build-deploy.sh").read_text()
    assert 'CDK_DEFAULT_REGION="$AWS_REGION"' in build
    main = (ROOT / "packages/infra/main.ts").read_text()
    assert "const region = process.env.CDK_DEFAULT_REGION;" in main
    assert set(_REGION_NAME.findall(main)) == {"us-east-1"}  # Knoria-Edge's env


def test_the_deploy_guide_lists_the_menus_regions():
    guide = (ROOT / "docs/DEPLOY-CLOUDSHELL.md").read_text()
    listed = guide[guide.index("### 리전 고르기") :]
    listed = listed[: listed.index("\n## ")]
    assert _REGION_NAME.findall(listed.split("(2026-10-28에 읽음):")[1].split("preflight")[0]) == (
        _region_list()
    )
