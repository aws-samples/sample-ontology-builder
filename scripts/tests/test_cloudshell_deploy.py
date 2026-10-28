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
import sys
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
    """main.ts's stacks; the edge stack's id is install-names.ts' (unsuffixed here)."""
    main = (ROOT / "packages/infra/main.ts").read_text()
    stacks = set(re.findall(r"new \w+Stack\(app, '(Knoria-[A-Za-z]+)'", main))
    assert "new EdgeStack(app, names.edgeStack," in main
    names = (ROOT / "packages/infra/stacks/install-names.ts").read_text()
    [edge] = re.findall(r"edgeStack: '(Knoria-[A-Za-z]+)'", names)
    return stacks | {edge}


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
    # The edge stack by the name step 0 found for the region.
    assert 'delete_stack "$EDGE_STACK" "$EDGE_REGION"' in destroy
    assert deleted | {"Knoria-Edge"} == stacks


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


# --------------------------------------------------------------------------
# One install per region: what the account holds once is named after the region
# (packages/infra/stacks/install-names.ts), and destroy deletes only its region's
# --------------------------------------------------------------------------

FAKE_AWS = Path(__file__).with_name("fake_aws.py")
BUILD_DESTROY = ROOT / "scripts/cloudshell/build-destroy.sh"


def test_the_scripts_name_the_install_as_install_names_ts_does():
    names = (ROOT / "packages/infra/stacks/install-names.ts").read_text()
    assert "edgeStack: 'Knoria-Edge', workerRole: 'text2sql-api-role'" in names
    assert "edgeStack: `Knoria-Edge-${region}`" in names
    assert "workerRole: `text2sql-api-role-${region}`" in names
    region_sh = REGION_SH.read_text()
    assert 'EDGE_STACK="Knoria-Edge-$REGION" WORKER_ROLE="text2sql-api-role-$REGION"' in region_sh
    assert "LEGACY_EDGE_STACK=Knoria-Edge\nLEGACY_WORKER_ROLE=text2sql-api-role\n" in region_sh
    build = (ROOT / "scripts/cloudshell/build-deploy.sh").read_text()
    assert (
        'EDGE_STACK="Knoria-Edge-$AWS_REGION" WORKER_ROLE="text2sql-api-role-$AWS_REGION"' in build
    )
    assert 'if [[ "${KNORIA_REGIONAL_NAMES:-}" == 1 ]]; then' in build
    destroy = BUILD_DESTROY.read_text()
    assert 'REGIONAL_EDGE_STACK="Knoria-Edge-$REGION"' in destroy
    assert 'REGIONAL_WORKER_ROLE="text2sql-api-role-$REGION"' in destroy
    main = (ROOT / "packages/infra/main.ts").read_text()
    assert "installNames(region, flag('KNORIA_REGIONAL_NAMES'))" in main
    deploy = (ROOT / "deploy.sh").read_text()
    assert '[[ -n "$REGIONAL_NAMES" ]] && set_value KNORIA_REGIONAL_NAMES 1' in deploy


def test_every_codebuild_role_may_manage_the_regions_worker_role():
    documented = json.loads((IAM / "codebuild-policy.json").read_text())["Statement"]
    [roles] = [s for s in documented if s["Sid"] == "KnoriaAndBootstrapRoles"]
    for name in ("text2sql-api-role", "text2sql-api-role-ap-northeast-2"):
        assert any(fnmatch.fnmatchcase(f"arn:aws:iam::1:role/{name}", r) for r in roles["Resource"])


def _edge(serves: str | None) -> dict[str, Any]:
    """An edge stack's template: CDK's export writer names the app's region."""
    if serves is None:
        return {"Resources": {"WebAcl": {"Type": "AWS::WAFv2::WebACL"}}}
    writer = {
        "Type": "Custom::CrossRegionExportWriter",
        "Properties": {"WriterProps": {"region": serves}},
    }
    return {"Resources": {"WebAcl": {"Type": "AWS::WAFv2::WebACL"}, "Writer": writer}}


def _fake_aws(tmp_path: Path, state: dict[str, Any]) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True)
    shim = bin_dir / "aws"
    shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_AWS}" "$@"\n')
    shim.chmod(0o755)
    (tmp_path / "state.json").write_text(json.dumps(state))
    (tmp_path / "calls.log").write_text("")
    return {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "FAKE_AWS_STATE": str(tmp_path / "state.json"),
        "FAKE_AWS_LOG": str(tmp_path / "calls.log"),
    }


def _names(tmp_path: Path, region: str, state: dict[str, Any]) -> subprocess.CompletedProcess[str]:
    env = _fake_aws(tmp_path, state)
    script = (
        f'set -e; source "{REGION_SH}"; REGION={region}; install_names; '
        'echo "$EDGE_STACK|$WORKER_ROLE|$REGIONAL_NAMES"'
    )
    return subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True, env=env, check=False
    )


def test_a_new_install_is_named_after_its_region_and_an_older_one_keeps_its_names(
    tmp_path: Path,
):
    prod = {"stacks": {"ap-northeast-2/Knoria-App": {}, "us-east-1/Knoria-Edge": {}}}
    # A region with no Knoria, even beside an unsuffixed install elsewhere: named after it.
    assert _names(tmp_path / "a", "eu-west-1", prod).stdout.strip() == (
        "Knoria-Edge-eu-west-1|text2sql-api-role-eu-west-1|1"
    )
    # The install deployed before region names (the laptop path's): its names are kept.
    assert _names(tmp_path / "b", "ap-northeast-2", prod).stdout.strip() == (
        "Knoria-Edge|text2sql-api-role|"
    )
    regional = {"stacks": {"us-east-1/Knoria-App": {}, "us-east-1/Knoria-Edge-us-east-1": {}}}
    assert _names(tmp_path / "c", "us-east-1", regional).stdout.strip() == (
        "Knoria-Edge-us-east-1|text2sql-api-role-us-east-1|1"
    )
    # A read that fails is not taken for "no install": the names would change under it.
    unreadable = {**prod, "unreadable": ["ap-northeast-2/Knoria-App"]}
    failed = _names(tmp_path / "d", "ap-northeast-2", unreadable)
    assert failed.returncode != 0 and "could not read stack Knoria-App" in failed.stderr


def _destroy(tmp_path: Path, region: str, state: dict[str, Any]) -> tuple[list[str], str]:
    env = _fake_aws(tmp_path, state)
    done = subprocess.run(
        ["bash", str(BUILD_DESTROY)],
        capture_output=True,
        text=True,
        env={
            **env,
            "AWS_REGION": region,
            "KNORIA_KEEP_DATA": "1",
            "CODEBUILD_BUILD_ID": "knoria-codebuild-destroy:1",
        },
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return (tmp_path / "calls.log").read_text().splitlines(), done.stdout


REGIONS = ["ap-northeast-2", "eu-west-1", "us-east-1"]
LEGACY_EDGE_LOG = "/aws/lambda/Knoria-Edge-CustomCrossRegionExportWr-AAAA"
REGIONAL_EDGE_LOG = "/aws/lambda/Knoria-Edge-eu-west-1-CustomCrossRegionExpo-BBBB"


def _account(*, legacy_tag: str | None) -> dict[str, Any]:
    """An unsuffixed install in ap-northeast-2 and region-named ones in eu-west-1 and us-east-1."""
    legacy_tags = {"knoria:created-by": legacy_tag} if legacy_tag else {}
    return {
        "regions": REGIONS,
        "stacks": {
            "ap-northeast-2/Knoria-App": {},
            "us-east-1/Knoria-Edge": {"template": _edge("ap-northeast-2")},
            "eu-west-1/Knoria-App": {},
            "us-east-1/Knoria-Edge-eu-west-1": {"template": _edge("eu-west-1")},
            "us-east-1/Knoria-App": {},
            "us-east-1/Knoria-Edge-us-east-1": {"template": _edge(None)},
        },
        "roles": {
            "text2sql-api-role": {"tags": legacy_tags},
            "text2sql-api-role-eu-west-1": {"tags": {"knoria:created-by": "cloudshell-deploy"}},
            "text2sql-api-role-us-east-1": {"tags": {"knoria:created-by": "cloudshell-deploy"}},
        },
        "log_groups": {
            "us-east-1": [
                LEGACY_EDGE_LOG,
                REGIONAL_EDGE_LOG,
                "/aws/lambda/Knoria-App-ApiFunction-CCCC",
            ],
            "eu-west-1": ["/aws/lambda/Knoria-App-ApiFunction-DDDD"],
            "ap-northeast-2": ["/aws/lambda/Knoria-App-ApiFunction-EEEE"],
        },
    }


def test_destroy_deletes_the_regions_edge_stack_and_role_and_nothing_of_another_install(
    tmp_path: Path,
):
    calls, _ = _destroy(tmp_path, "eu-west-1", _account(legacy_tag="cloudshell-deploy"))
    assert calls == [
        "cloudformation delete-stack Knoria-App eu-west-1",
        "cloudformation delete-stack Knoria-Edge-eu-west-1 us-east-1",
        "logs delete-log-group /aws/lambda/Knoria-App-ApiFunction-DDDD eu-west-1",
        f"logs delete-log-group {REGIONAL_EDGE_LOG} us-east-1",
        "iam delete-role text2sql-api-role-eu-west-1 global",
    ]


def test_destroy_in_us_east_1_leaves_the_other_installs_edge_stacks_and_logs(tmp_path: Path):
    calls, _ = _destroy(tmp_path, "us-east-1", _account(legacy_tag=None))
    assert calls == [
        "cloudformation delete-stack Knoria-App us-east-1",
        "cloudformation delete-stack Knoria-Edge-us-east-1 us-east-1",
        "logs delete-log-group /aws/lambda/Knoria-App-ApiFunction-CCCC us-east-1",
        "iam delete-role text2sql-api-role-us-east-1 global",
    ]


def test_destroy_of_the_unsuffixed_install_takes_its_edge_and_its_role_only_when_unshared(
    tmp_path: Path,
):
    calls, _ = _destroy(tmp_path / "a", "ap-northeast-2", _account(legacy_tag="cloudshell-deploy"))
    assert calls == [
        "cloudformation delete-stack Knoria-App ap-northeast-2",
        "cloudformation delete-stack Knoria-Edge us-east-1",
        "logs delete-log-group /aws/lambda/Knoria-App-ApiFunction-EEEE ap-northeast-2",
        f"logs delete-log-group {LEGACY_EDGE_LOG} us-east-1",
        "iam delete-role text2sql-api-role global",
    ]
    # The laptop path's role (no tag) is never deleted: customer roles trust it.
    calls, out = _destroy(tmp_path / "b", "ap-northeast-2", _account(legacy_tag=None))
    assert "iam delete-role text2sql-api-role global" not in calls
    assert "not created by deploy.sh" in out


def test_destroy_where_no_install_is_leaves_the_unsuffixed_ones_names(tmp_path: Path):
    state = _account(legacy_tag="cloudshell-deploy")
    calls, out = _destroy(tmp_path, "us-west-2", state)
    assert calls == []
    assert "Knoria-Edge (us-east-1) serves ap-northeast-2: kept" in out
    assert "kept: the Knoria-App in ap-northeast-2 uses it" in out
