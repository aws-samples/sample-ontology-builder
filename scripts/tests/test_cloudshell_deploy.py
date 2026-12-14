"""The CloudShell deploy (deploy.sh, destroy.sh, preflight.sh and their CodeBuild templates)
agrees with what it deploys: one CodeBuild policy in three places, every stack main.ts
makes torn down, the models the app calls checked, the caller's checked actions in the
policy written for the caller, and the default settings named as the infra reads them.
Read as files only; nothing here reaches AWS."""

import fnmatch
import json
import os
import pty
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest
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


def _stack_parts() -> set[str]:
    """main.ts's stacks, by the install name each takes (names.appStack -> APP)."""
    main = (ROOT / "packages/infra/main.ts").read_text()
    return {p.upper() for p in re.findall(r"new \w+Stack\(app, names\.([a-z]+)Stack,", main)}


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
    parts = _stack_parts()
    assert parts == {"EDGE", "DATA", "GRAPH", "ONTOP", "APP"}
    deploy = (ROOT / "scripts/cloudshell/build-deploy.sh").read_text()
    assert "deploy --all" in deploy  # every stack the app makes, in dependency order
    destroy = (ROOT / "scripts/cloudshell/build-destroy.sh").read_text()
    deleted = set(re.findall(r'delete_(?:owned_)?stack "\$([A-Z]+)_STACK"', destroy))
    assert deleted == parts


def test_destroy_names_only_the_installs_resources():
    destroy = (ROOT / "scripts/cloudshell/build-destroy.sh").read_text()
    # Every prefix it lists by is one of the install's (install.sh install_names).
    for prefix in re.findall(r"starts_with\(\w+, '([^']+)'\)", destroy):
        assert prefix in ("$CSV_DATABASE_PREFIX", "$COPY_DATABASE_PREFIX", "$vector_prefix"), prefix
    for value in re.findall(r"Key=aws:cloudformation:stack-name,Values=(\S+)\"", destroy):
        assert value == "$1"  # a stack name of the install's, given by the caller
    tagged = set(re.findall(r'tagged_with_stack "\$([A-Z]+)_STACK"', destroy))
    assert tagged <= _stack_parts()
    assert "Knoria-App" not in _code_text(destroy) and "text2sql" not in _code_text(destroy)


def _code_text(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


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


CLOUDSHELL_FILES = (
    "deploy.sh",
    "destroy.sh",
    "preflight.sh",
    "deploy-codebuild.yml",
    "destroy-codebuild.yml",
    *(f"scripts/cloudshell/{p.name}" for p in sorted((ROOT / "scripts/cloudshell").glob("*.sh"))),
)


def test_the_default_settings_are_names_the_infra_reads():
    deploy = (ROOT / "deploy.sh").read_text()
    defaults = deploy[deploy.index("default_settings() {") :]
    defaults = defaults[: defaults.index("\nEOF")]
    names = re.findall(r"^(KNORIA_[A-Z_]+)=", defaults, re.M)
    assert names
    infra = "\n".join(
        p.read_text()
        for p in (
            ROOT / "packages/infra/main.ts",
            *sorted((ROOT / "packages/infra/stacks").glob("*.ts")),
        )
    )
    for name in names:
        assert f"process.env.{name}" in infra, name


def _search_choice(*args: str, types: str = "") -> subprocess.CompletedProcess[str]:
    """deploy.sh's choose_search alone, with no terminal and the Data stack's resource
    types given (empty: no install yet)."""
    deploy = (ROOT / "deploy.sh").read_text()
    functions = "\n".join(
        deploy[
            deploy.index(f"\n{name}() {{") : deploy.index("\n}\n", deploy.index(f"\n{name}() {{"))
            + 3
        ]
        for name in ("installed_search", "choose_search")
    )
    script = (
        'set -euo pipefail; die() { echo "$*"; exit 1; }; INSTALL_ID=apne2 DATA_STACK=x REGION=r\n'
        f"aws() {{ echo '{types}'; }}\n{functions}\n"
        'choose_search "${1:-}"; echo "chose $SEARCH_BACKEND"\n'
    )
    return subprocess.run(
        ["bash", "-c", script, "choose", *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
    )


def test_the_search_index_is_asked_s3vectors_first_and_an_install_keeps_its_own():
    assert "chose s3vectors" in _search_choice().stdout
    kept = _search_choice(types="AWS::OpenSearchServerless::Collection AWS::S3::Bucket")
    assert "chose opensearch" in kept.stdout
    lance = _search_choice(types="AWS::S3Express::DirectoryBucket AWS::DynamoDB::GlobalTable")
    assert "chose lancedb" in lance.stdout
    vectors = _search_choice(types="AWS::S3Vectors::VectorBucket AWS::S3::Bucket")
    assert "chose s3vectors" in vectors.stdout
    assert "chose opensearch" in _search_choice("opensearch").stdout
    assert "chose lancedb" in _search_choice("lancedb").stdout
    refused = _search_choice("vectors")
    assert refused.returncode != 0
    assert "s3vectors, lancedb or opensearch" in refused.stdout
    deploy = (ROOT / "deploy.sh").read_text()
    assert deploy.index('choose_search "$SEARCH_BACKEND_FLAG"') < deploy.index(
        "start_new_build() {"
    )


def _admin_email(state: str, typed: bytes | None = None) -> tuple[int, str]:
    """deploy.sh's ask_admin_email alone for an install in this state (new, here): with no
    terminal, or at one where `typed` is entered."""
    deploy = (ROOT / "deploy.sh").read_text()
    start = deploy.index("\nask_admin_email() {")
    function = deploy[start : deploy.index("\n}\n", start) + 3]
    script = (
        'set -euo pipefail; die() { echo "$*"; exit 1; }; ADMIN_EMAIL="" TEMP_PASSWORD=x '
        f'state={state}\n{function}\nask_admin_email; echo "email=$ADMIN_EMAIL"\n'
    )
    if typed is None:
        done = subprocess.run(
            ["bash", "-c", script], stdin=subprocess.DEVNULL, capture_output=True, text=True
        )
        return done.returncode, done.stdout
    leader, follower = pty.openpty()
    proc = subprocess.Popen(
        ["bash", "-c", script], stdin=follower, stdout=follower, stderr=follower
    )
    os.close(follower)
    os.write(leader, typed)
    out = b""
    while True:
        try:
            chunk = os.read(leader, 4096)
        except OSError:
            break
        if not chunk:
            break
        out += chunk
    os.close(leader)
    return proc.wait(timeout=10), out.decode()


def test_the_first_sign_in_is_asked_and_a_new_install_needs_one():
    code, out = _admin_email("new")
    assert code != 0
    assert "give --admin-email" in out
    assert _admin_email("here") == (0, "email=\n")
    code, out = _admin_email("new", b"\nnope\nops@example.com\n")
    assert code == 0
    assert out.count("Not an email address.") == 2
    assert "email=ops@example.com" in out
    code, out = _admin_email("here", b"\n")
    assert code == 0
    assert "email=\r" in out or out.rstrip().endswith("email=")
    deploy = (ROOT / "deploy.sh").read_text()
    assert 'TEMP_PASSWORD="TempPass123!"' in (ROOT / "scripts/cloudshell/install.sh").read_text()
    assert deploy.index("|| ask_admin_email\n") < deploy.index("start_new_build() {")


def test_the_build_creates_the_first_sign_in_and_cognito_mails_it():
    """A CloudShell session that ends mid-build still gets its sign-in (2026-11-21): the
    email rides in the settings, the build creates the user without suppressing the mail,
    and the pool's invitation names the app."""
    deploy = (ROOT / "deploy.sh").read_text()
    assert 'set_value KNORIA_ADMIN_EMAIL "$ADMIN_EMAIL"' in deploy
    assert "admin-create-user" not in deploy
    build = (ROOT / "scripts/cloudshell/build-deploy.sh").read_text()
    create = build[build.index("admin-create-user") :]
    create = create[: create.index(">/dev/null")]
    assert '--temporary-password "$TEMP_PASSWORD"' in create
    assert "--desired-delivery-mediums EMAIL" in create
    assert "--message-action" not in create
    assert build.index('say "first sign-in"') > build.index('say "cdk deploy --all"')
    app = (ROOT / "packages/infra/stacks/app-stack.ts").read_text()
    template = app[app.index("AdminCreateUserConfig.InviteMessageTemplate") :][:1200]
    for placeholder in ("{username}", "{####}", "${appUrl}"):
        assert placeholder in template


def test_an_installs_search_bucket_carries_its_account_and_a_deployed_one_keeps_its_name():
    """A directory bucket's name is unique in its zone across every account: two accounts
    with the default install ID (apne2) must not both want knoria-apne2-search--...--x-s3
    (2026-11-20, a new account's Data stack failed on it)."""
    main = (ROOT / "packages/infra/main.ts").read_text()
    assert "names.id ? `${names.searchCollection}-${account}` : names.searchCollection" in main
    assert "process.env.KNORIA_SEARCH_BUCKET_NAME ||" in main
    deploy = (ROOT / "deploy.sh").read_text()
    assert 'set_value KNORIA_SEARCH_BUCKET_NAME "$bucket"' in deploy
    assert "bucket=$(deployed_search_bucket)" in deploy
    # Only a bucket the stack made: a failed create names none to keep.
    query = deploy[deploy.index("deployed_search_bucket() {") :]
    assert "CREATE_FAILED" not in query[: query.index("\n}\n")]


def test_an_install_names_no_development_host_and_no_git_host_of_ours():
    """A CloudShell install fetches nothing from our GitLab (its sources: a zip, S3, a public
    Git URL), and registers no localhost callback."""
    for name in (*CLOUDSHELL_FILES, "docs/DEPLOY-CLOUDSHELL.md"):
        assert "gitlab" not in (ROOT / name).read_text().lower(), name
    assert "localhost" not in "\n".join(_code_lines("deploy.sh"))


# --------------------------------------------------------------------------
# The app's region: chosen, never fixed (scripts/cloudshell/region.sh)
# --------------------------------------------------------------------------

REGION_SH = ROOT / "scripts/cloudshell/region.sh"
SCRIPTS = (
    "deploy.sh",
    "destroy.sh",
    "preflight.sh",
    "scripts/cloudshell/region.sh",
    "scripts/cloudshell/install.sh",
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
        "opensearchserverless",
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
    assert set(_REGION_NAME.findall(main)) == {"us-east-1"}  # the edge stack's env


def test_the_deploy_guide_lists_the_menus_regions():
    guide = (ROOT / "docs/DEPLOY-CLOUDSHELL.md").read_text()
    listed = guide[guide.index("### 리전 고르기") :]
    listed = listed[: listed.index("\n## ")]
    assert _REGION_NAME.findall(listed.split("(2026-10-28에 읽음):")[1].split("preflight")[0]) == (
        _region_list()
    )


# --------------------------------------------------------------------------
# Install IDs: several installs in one account, even one region; each name carries its ID
# (scripts/cloudshell/install.sh, packages/infra/stacks/install-names.ts)
# --------------------------------------------------------------------------

FAKE_AWS = Path(__file__).with_name("fake_aws.py")
INSTALL_SH = ROOT / "scripts/cloudshell/install.sh"
BUILD_DESTROY = ROOT / "scripts/cloudshell/build-destroy.sh"
INSTALL_NAMES_TS = ROOT / "packages/infra/stacks/install-names.ts"


def _bash(script: str, *args: str, env: dict[str, str] | None = None, stdin: str | None = None):
    return subprocess.run(
        ["bash", "-c", script, "test", *args],
        input=stdin,
        stdin=None if stdin is not None else subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env=env or {"PATH": os.environ["PATH"]},
        check=False,
    )


def _shell_names(install_id: str) -> dict[str, str]:
    names = ["EDGE", "DATA", "GRAPH", "ONTOP", "APP"]
    variables = [f"{n}_STACK" for n in names] + [
        "WORKER_ROLE",
        "CSV_WORKGROUP",
        "COPY_WORKGROUP",
        "COGNITO_DOMAIN_PREFIX",
        "CSV_DATABASE_PREFIX",
        "COPY_DATABASE_PREFIX",
        "RUNTIME_PREFIX",
        "DEPLOY_PROJECT",
        "DESTROY_PROJECT",
    ]
    script = f'source "{INSTALL_SH}"; install_names "$1"; ' + "; ".join(
        f'echo "{v}=${v}"' for v in variables
    )
    done = _bash(script, install_id)
    assert done.returncode == 0, done.stderr
    return dict(line.split("=", 1) for line in done.stdout.splitlines())


def test_the_scripts_name_an_install_as_install_names_ts_does():
    ts = INSTALL_NAMES_TS.read_text()
    branch = ts[ts.index("checkInstallId(id);") :]

    def ts_name(key: str) -> str:
        found = re.search(rf"\b{key}(?::| =) `([^`]*)`", branch)
        assert found, key
        return found.group(1).replace("${id}", "acme2")

    shell = _shell_names("acme2")
    pairs = {
        "EDGE_STACK": "edgeStack",
        "DATA_STACK": "dataStack",
        "GRAPH_STACK": "graphStack",
        "ONTOP_STACK": "ontopStack",
        "APP_STACK": "appStack",
        "WORKER_ROLE": "workerRole",
        "CSV_WORKGROUP": "csvWorkgroup",
        "COPY_WORKGROUP": "copyWorkgroup",
        "COGNITO_DOMAIN_PREFIX": "cognitoDomainPrefix",
        "CSV_DATABASE_PREFIX": "csvDatabasePrefix",
        "COPY_DATABASE_PREFIX": "copyDatabasePrefix",
    }
    for variable, key in pairs.items():
        assert shell[variable] == ts_name(key), variable
    assert ts_name("steward").startswith(shell["RUNTIME_PREFIX"])
    assert shell["DEPLOY_PROJECT"] == "knoria-acme2-codebuild-deploy"
    assert shell["DESTROY_PROJECT"] == "knoria-acme2-codebuild-destroy"
    # The same ID rule and reserved words in both.
    [ts_reserved] = re.findall(r"RESERVED_INSTALL_IDS = \[([^\]]*)\]", ts)
    sh = INSTALL_SH.read_text()
    [sh_reserved] = re.findall(r"\nRESERVED_INSTALL_IDS=\(([^)]*)\)", sh)
    assert re.findall(r"'([a-z]+)'", ts_reserved) == sh_reserved.split()
    assert "/^[a-z][a-z0-9]{1,11}$/" in ts
    assert "INSTALL_ID_RE='^[a-z][a-z0-9]{1,11}$'" in sh


def test_the_app_is_told_its_install_id_and_nothing_names_the_legacy_install():
    main = (ROOT / "packages/infra/main.ts").read_text()
    assert "installNames(process.env.KNORIA_INSTALL_ID || undefined, region)" in main
    deploy = (ROOT / "deploy.sh").read_text()
    assert 'set_value KNORIA_INSTALL_ID "$INSTALL_ID"' in deploy
    build = (ROOT / "scripts/cloudshell/build-deploy.sh").read_text()
    assert ': "${KNORIA_INSTALL_ID:?' in build
    for name in SCRIPTS:
        text = _code_text((ROOT / name).read_text())
        assert "KNORIA_REGIONAL_NAMES" not in text, name
        assert "text2sql-api-role" not in text, name


@pytest.mark.parametrize(
    ("install_id", "why"),
    [
        ("a", "2 to 12"),
        ("1abc", "a letter first"),
        ("Acme", "lowercase"),
        ("ac-me", "lowercase"),
        ("ac_me", "lowercase"),
        ("abcdefghijklm", "2 to 12"),
        ("copy", "reserved"),
        ("edge", "reserved"),
        ("myaws", "Cognito"),
        ("amazon1", "Cognito"),
    ],
)
def test_an_install_id_is_refused_with_its_reason(install_id: str, why: str):
    done = _bash(f'source "{INSTALL_SH}"; install_id_problem "$1"', install_id)
    assert why in done.stdout


def test_a_well_formed_install_id_passes():
    for install_id in ("apne2", "acme", "ab", "abcdefghijkl", "team7"):
        done = _bash(f'source "{INSTALL_SH}"; install_id_problem "$1"', install_id)
        assert done.stdout == "", install_id


def test_the_default_install_id_is_the_regions_short_code():
    codes = {
        "ap-northeast-2": "apne2",
        "ap-southeast-1": "apse1",
        "us-west-2": "usw2",
        "us-east-1": "use1",
        "eu-central-1": "euc1",
        "eu-north-1": "eun1",
        "sa-east-1": "sae1",
    }
    for region in _region_list():
        done = _bash(f'source "{INSTALL_SH}"; short_region "$1"', region)
        code = done.stdout.strip()
        assert code == codes.get(region, code)
        assert _bash(f'source "{INSTALL_SH}"; install_id_problem "$1"', code).stdout == ""


def test_without_a_terminal_the_install_id_is_the_flag_or_else_the_default():
    script = f'source "{REGION_SH}"; REGION=eu-west-1; resolve_install_id "$1"; echo "=$APP_STACK"'
    assert _bash(script, "").stdout.strip().endswith("=Knoria-euw1-App")
    assert _bash(script, "acme").stdout.strip().endswith("=Knoria-acme-App")
    refused = _bash(script, "Bad-Id")
    assert refused.returncode == 1 and "--install-id Bad-Id" in refused.stderr


def _on_terminal(script: str, answers: str, *args: str) -> subprocess.CompletedProcess[str]:
    """`script` run with a terminal for its input, the answers typed ahead."""
    parent, child = pty.openpty()
    try:
        os.write(parent, answers.encode())
        return subprocess.run(
            ["bash", "-c", script, "test", *args],
            stdin=child,
            capture_output=True,
            text=True,
            env={"PATH": os.environ["PATH"]},
            timeout=30,
            check=False,
        )
    finally:
        os.close(parent)
        os.close(child)


def test_on_a_terminal_the_install_id_is_asked_until_one_passes():
    script = (
        f'source "{REGION_SH}"; REGION=ap-northeast-2; resolve_install_id ""; echo "=$INSTALL_ID"'
    )
    assert _on_terminal(script, "\n").stdout.strip().endswith("=apne2")
    asked = _on_terminal(script, "Bad\napp\nacme\n")
    assert asked.stdout.strip().endswith("=acme")
    assert "reserved" in asked.stdout and "lowercase letters" in asked.stdout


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


@pytest.fixture
def source_checkout(tmp_path: Path):
    repo = tmp_path / "Knoria checkout"
    for name in CLOUDSHELL_FILES:
        dest = repo / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, dest)
    env = {
        **_fake_aws(tmp_path, {"deploy_artifacts": str(tmp_path)}),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"),
        "GIT_ALLOW_PROTOCOL": "file",
        "GIT_AUTHOR_NAME": "fixture",
        "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
        "GIT_COMMITTER_NAME": "fixture",
        "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
        "AWS_REGION": REGION,
    }

    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=repo, env=env, text=True).strip()

    git("init", "-q", "-b", "main")
    git("add", ".")
    git("commit", "-qm", "first release")

    def deploy(*args: str, script: Path = repo / "deploy.sh"):
        return subprocess.run(
            ["bash", str(script), "--admin-email", "admin@example.invalid", "--yes", *args],
            cwd=tmp_path,
            env=env,
            stdin=subprocess.DEVNULL,
            text=True,
            capture_output=True,
            timeout=20,
        )

    return repo, git, deploy


def test_deploy_archives_the_checked_out_commit_and_uses_its_template(tmp_path, source_checkout):
    repo, git, deploy = source_checkout
    release = git("rev-parse", "HEAD")
    template = repo / "deploy-codebuild.yml"
    committed = template.read_bytes()
    (repo / "main-only.txt").write_text("newer main")
    git("add", "main-only.txt")
    git("commit", "-qm", "next release")
    git("checkout", "--detach", "-q", release)
    template.write_text("uncommitted template")
    git("add", "deploy-codebuild.yml")
    (repo / "local-notes.txt").write_text("untracked")

    done = deploy()
    assert done.returncode == 42, done.stdout + done.stderr
    assert release in done.stdout
    with zipfile.ZipFile(tmp_path / "source.zip") as archive:
        assert archive.comment.decode() == release
        assert archive.read("deploy-codebuild.yml") == committed
        assert "main-only.txt" not in archive.namelist()
        assert "local-notes.txt" not in archive.namelist()
    assert (tmp_path / "submitted.yml").read_bytes() == committed


@pytest.mark.parametrize("source", ["alternate.zip", "s3://test-bucket/alternate.zip"])
def test_explicit_source_takes_precedence_over_the_checkout(tmp_path, source_checkout, source):
    _, _, deploy = source_checkout
    supplied = tmp_path / "alternate.zip"
    with zipfile.ZipFile(supplied, "w") as archive:
        archive.writestr("alternate.txt", "operator's source")
    done = deploy("--source", source)
    assert done.returncode == 42, done.stdout + done.stderr
    assert (tmp_path / "source.zip").read_bytes() == supplied.read_bytes()


def test_explicit_git_source_still_selects_its_requested_ref(tmp_path, source_checkout):
    repo, git, deploy = source_checkout
    original = git("rev-parse", "HEAD")
    revision = "https://example.invalid/docs.git"
    git("tag", "v1")
    git("commit", "--allow-empty", "-qm", "new head")
    # Git's test transport is file-only. Resolve this HTTPS clone to the local fixture.
    git("config", "--file", str(tmp_path / "gitconfig"), f"url.{repo.as_uri()}.insteadOf", revision)
    done = deploy("--source", f"{revision}#v1")
    assert done.returncode == 42, done.stdout + done.stderr
    with zipfile.ZipFile(tmp_path / "source.zip") as archive:
        assert archive.comment.decode() == original


def test_extracted_script_does_not_deploy_the_enclosing_repository(tmp_path, source_checkout):
    repo, _, deploy = source_checkout
    extracted = repo / "extracted"
    shutil.copytree(repo, extracted, ignore=shutil.ignore_patterns(".git", "extracted"))
    done = deploy(script=extracted / "deploy.sh")
    assert done.returncode != 0
    assert "--source" in done.stderr
    assert not (tmp_path / "source.zip").exists()


REGION = "ap-northeast-2"
RUNTIME_LOGS = "/aws/bedrock-agentcore/runtimes"


def _install(install_id: str, region: str = REGION) -> dict[str, Any]:
    """An install's stacks (tagged as install-names.ts tags them) and worker role."""
    tags = {"knoria:install": install_id, "knoria:region": region}
    stacks = {
        f"{region}/Knoria-{install_id}-{part}": {"tags": tags} for part in ("App", "Data", "Graph")
    }
    stacks[f"us-east-1/Knoria-{install_id}-Edge"] = {"tags": tags}
    role = {"tags": {**tags, "knoria:created-by": "cloudshell-deploy"}}
    return {"stacks": stacks, "roles": {f"Knoria-{install_id}-Worker": role}}


def _account() -> dict[str, Any]:
    """Installs ab and abc (one ID begins the other) and the legacy install, all in one
    region, and an install eu in another region."""
    state: dict[str, Any] = {"stacks": {}, "roles": {}}
    for part in (_install("ab"), _install("abc"), _install("eu", "eu-west-1")):
        state["stacks"].update(part["stacks"])
        state["roles"].update(part["roles"])
    # The legacy install: no ID, no tags; nothing here may touch it.
    for name in ("Knoria-App", "Knoria-Data", "Knoria-Graph"):
        state["stacks"][f"{REGION}/{name}"] = {}
    state["stacks"]["us-east-1/Knoria-Edge"] = {}
    state["roles"]["text2sql-api-role"] = {"tags": {}}
    state["log_groups"] = {
        REGION: [
            "/aws/lambda/Knoria-ab-App-ApiFunction-AAAA",
            "/aws/lambda/Knoria-abc-App-ApiFunction-BBBB",
            "/aws/lambda/Knoria-App-ApiFunction-CCCC",
            "/aws/bedrock-agentcore/runtimes/knoria_ab_answerer-x1-DEFAULT",
            "/aws/bedrock-agentcore/runtimes/knoria_abc_answerer-x2-DEFAULT",
            "/aws/bedrock-agentcore/runtimes/knoria_answerer-x3-DEFAULT",
            "/aws/codebuild/knoria-ab-codebuild-deploy",
            "/aws/codebuild/knoria-abc-codebuild-deploy",
            "/aws/codebuild/knoria-codebuild-deploy",
            "Knoria-ab-App-ApiLogs-DDDD",
            "Knoria-App-ApiLogs-EEEE",
        ],
        "us-east-1": [
            "/aws/lambda/Knoria-ab-Edge-CustomCrossRegionExportWr-FFFF",
            "/aws/lambda/Knoria-abc-Edge-CustomCrossRegionExportWr-GGGG",
            "/aws/lambda/Knoria-Edge-CustomCrossRegionExportWr-HHHH",
        ],
    }
    state["glue"] = {
        REGION: [
            "knoriaab_source_1",
            "kcopyab_imp1",
            "knoriaabc_source_2",
            "kcopyabc_imp2",
            "knoria_source_3",
            "kcopy_imp3",
        ]
    }
    return state


def test_the_installs_in_a_region_are_found_by_their_stacks_and_edge_tags(tmp_path: Path):
    env = _fake_aws(tmp_path, _account())
    found = _bash(f'source "{INSTALL_SH}"; installs_in "$1"', REGION, env=env)
    assert found.stdout.split() == ["ab", "abc"]  # the legacy install has no ID
    elsewhere = _bash(f'source "{INSTALL_SH}"; installs_in "$1"', "eu-west-1", env=env)
    assert elsewhere.stdout.split() == ["eu"]
    edge_only = _bash(f'source "{INSTALL_SH}"; installs_in "$1"', "us-east-1", env=env)
    assert edge_only.stdout.split() == []  # their edge stacks serve other regions


def test_empty_install_inventory_succeeds_with_the_deployers_pipefail(tmp_path: Path):
    env = _fake_aws(tmp_path, {"stacks": {}, "roles": {}})
    result = _bash(
        'set -euo pipefail; source "$1"; installs_in "$2"',
        str(INSTALL_SH),
        REGION,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


@pytest.mark.parametrize("failed_region", [REGION, "us-east-1"])
def test_install_inventory_preserves_lookup_failures(failed_region):
    result = _bash(
        'set -euo pipefail; source "$1"; broken_region="$3"; '
        'knoria_stacks() { if [[ "$1" == "$broken_region" ]]; then return 7; fi; }; '
        'installs_in "$2"',
        str(INSTALL_SH),
        REGION,
        failed_region,
    )
    assert result.returncode == 1


def test_install_inventory_does_not_hide_a_sort_failure():
    result = _bash(
        'set -euo pipefail; source "$1"; '
        'knoria_stacks() { return 0; }; sort() { return 19; }; installs_in "$2"',
        str(INSTALL_SH),
        REGION,
    )
    assert result.returncode == 19


def test_codebuild_app_finds_tsx_without_a_package_manager_parent(tmp_path: Path):
    root = tmp_path / "source with spaces"
    binaries = root / "packages/infra/node_modules/.bin"
    binaries.mkdir(parents=True)
    cdk = binaries / "cdk"
    cdk.write_text('#!/bin/sh\nexec /bin/sh -c "$CDK_TEST_APP"\n')
    tsx = binaries / "tsx"
    tsx.write_text('#!/bin/sh\nprintf "tsx-ready:%s\\n" "$*"\n')
    cdk.chmod(0o755)
    tsx.chmod(0o755)
    build = (ROOT / "scripts/cloudshell/build-deploy.sh").read_text()
    setup = "CDK=" + build.split("CDK=", 1)[1].split("# The public base images", 1)[0]
    app = json.loads((ROOT / "packages/infra/cdk.json").read_text())["app"]
    result = _bash(
        'set -euo pipefail; ROOT="$1"; ACCOUNT_ID=000000000000; AWS_REGION="$2";\n'
        + setup
        + '\ncd "$ROOT/packages/infra"; "$CDK"',
        str(root),
        REGION,
        env={"PATH": os.defpath, "CDK_TEST_APP": app},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "tsx-ready:main.ts"


def test_deploy_explains_bash_requirement_before_using_external_tools(tmp_path: Path):
    deploy = ROOT / "deploy.sh"
    assert "Requires Bash 4+" in deploy.read_text()
    # Reproduce on the reported platform when its legacy shell is present.
    legacy = Path("/bin/bash")
    if not legacy.exists():
        return
    major = subprocess.check_output(
        [str(legacy), "-c", 'printf "%s" "${BASH_VERSINFO[0]}"'], text=True
    )
    if int(major) >= 4:
        return
    result = subprocess.run(
        [str(legacy), str(deploy), "--help"],
        env={"PATH": str(tmp_path)},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2
    assert "requires Bash 4+" in result.stderr
    assert "command not found" not in result.stderr


def _state_of(tmp_path: Path, install_id: str, region: str) -> str:
    env = _fake_aws(tmp_path, _account())
    script = f'source "{REGION_SH}"; REGION="$2"; install_names "$1"; install_state'
    return _bash(script, install_id, region, env=env).stdout.strip()


def test_an_id_is_new_an_update_or_another_regions(tmp_path: Path):
    assert _state_of(tmp_path / "a", "ab", REGION) == "here"
    assert _state_of(tmp_path / "b", "zz", REGION) == "new"
    # eu's worker role and edge stack are the account's once: not to be taken in Seoul.
    assert _state_of(tmp_path / "c", "eu", REGION) == "elsewhere:eu-west-1"


def _destroy(tmp_path: Path, install_id: str, state: dict[str, Any], keep_data: str = ""):
    env = _fake_aws(tmp_path, state)
    done = subprocess.run(
        ["bash", str(BUILD_DESTROY)],
        capture_output=True,
        text=True,
        env={
            **env,
            "AWS_REGION": REGION,
            "KNORIA_INSTALL_ID": install_id,
            "KNORIA_KEEP_DATA": keep_data,
            "CODEBUILD_BUILD_ID": f"knoria-{install_id}-codebuild-destroy:1",
        },
        check=False,
    )
    return (tmp_path / "calls.log").read_text().splitlines(), done


def test_destroy_deletes_one_install_and_nothing_of_another_or_the_legacy_one(tmp_path: Path):
    calls, done = _destroy(tmp_path, "ab", _account())
    assert done.returncode == 0, done.stdout + done.stderr
    assert calls == [
        f"cloudformation delete-stack Knoria-ab-App {REGION}",
        "cloudformation delete-stack Knoria-ab-Edge us-east-1",
        f"cloudformation delete-stack Knoria-ab-Graph {REGION}",
        f"cloudformation delete-stack Knoria-ab-Data {REGION}",
        f"glue delete-database knoriaab_source_1 {REGION}",
        f"glue delete-database kcopyab_imp1 {REGION}",
        f"logs delete-log-group Knoria-ab-App-ApiLogs-DDDD {REGION}",
        f"logs delete-log-group /aws/lambda/Knoria-ab-App-ApiFunction-AAAA {REGION}",
        f"logs delete-log-group {RUNTIME_LOGS}/knoria_ab_answerer-x1-DEFAULT {REGION}",
        f"logs delete-log-group /aws/codebuild/knoria-ab-codebuild-deploy {REGION}",
        "logs delete-log-group /aws/lambda/Knoria-ab-Edge-CustomCrossRegionExportWr-FFFF us-east-1",
        "iam delete-role Knoria-ab-Worker global",
    ]


def test_destroy_with_keep_data_leaves_the_installs_data_and_its_worker_role(tmp_path: Path):
    calls, done = _destroy(tmp_path, "abc", _account(), keep_data="1")
    assert done.returncode == 0, done.stdout + done.stderr
    deleted = [c for c in calls if "delete-stack" in c]
    assert deleted == [
        f"cloudformation delete-stack Knoria-abc-App {REGION}",
        "cloudformation delete-stack Knoria-abc-Edge us-east-1",
    ]
    assert not any("glue" in c for c in calls)
    assert "iam delete-role Knoria-abc-Worker global" not in calls  # customer roles trust it
    assert all("abc" in c for c in calls)


def test_destroy_refuses_a_stack_not_tagged_as_the_installs(tmp_path: Path):
    state = _account()
    state["stacks"][f"{REGION}/Knoria-ab-App"]["tags"] = {"knoria:install": "other"}
    calls, done = _destroy(tmp_path, "ab", state)
    assert done.returncode == 1
    assert f"cloudformation delete-stack Knoria-ab-App {REGION}" not in calls
    assert "kept: tagged knoria:install=other" in done.stderr
    # The rest of it waits for the app: no edge, data or role of it goes either.
    assert not any("delete-stack" in c or "delete-role" in c for c in calls)


def test_destroy_keeps_a_worker_role_deploy_did_not_make_for_this_install(tmp_path: Path):
    state = _account()
    state["roles"]["Knoria-ab-Worker"]["tags"]["knoria:install"] = "abc"
    calls, done = _destroy(tmp_path, "ab", state)
    assert "iam delete-role Knoria-ab-Worker global" not in calls
    assert "kept: not created by deploy.sh for ab" in done.stdout


def test_destroy_takes_only_an_install_id():
    for install_id in ("", "Knoria", "app"):
        done = subprocess.run(
            ["bash", str(BUILD_DESTROY)],
            capture_output=True,
            text=True,
            env={
                "PATH": os.environ["PATH"],
                "AWS_REGION": REGION,
                "KNORIA_INSTALL_ID": install_id,
            },
            check=False,
        )
        assert done.returncode != 0, install_id


def test_every_codebuild_role_may_manage_an_installs_worker_role_and_nothing_legacy():
    documented = json.loads((IAM / "codebuild-policy.json").read_text())["Statement"]
    [roles] = [s for s in documented if s["Sid"] == "KnoriaAndBootstrapRoles"]
    arn = "arn:aws:iam::1:role/Knoria-acme-Worker"
    assert any(fnmatch.fnmatchcase(arn, r) for r in roles["Resource"])
    assert not any(
        fnmatch.fnmatchcase("arn:aws:iam::1:role/text2sql-api-role", r) for r in roles["Resource"]
    )


def test_the_caller_may_run_an_installs_codebuild_stacks():
    policy = json.loads((IAM / "deploy-user-policy.json").read_text())["Statement"]
    by_sid = {s["Sid"]: s["Resource"] for s in policy}
    assert fnmatch.fnmatchcase(
        "arn:aws:cloudformation:eu-west-1:<ACCOUNT_ID>:stack/knoria-acme-codebuild-deploy/x",
        by_sid["CodeBuildStacks"],
    )
    assert fnmatch.fnmatchcase(
        "arn:aws:codebuild:eu-west-1:<ACCOUNT_ID>:project/knoria-acme-codebuild-destroy",
        by_sid["CodeBuildProjects"],
    )


def test_destroy_uploads_install_sh_beside_the_teardown_and_passes_the_id():
    destroy = (ROOT / "destroy.sh").read_text()
    assert '"s3://$DEPLOY_BUCKET/$SCRIPT_PREFIX/install.sh"' in destroy
    assert '"InstallId=$INSTALL_ID"' in destroy
    template = _template("destroy-codebuild.yml")
    spec = template["Resources"]["CodeBuildProject"]["Properties"]["Source"]["BuildSpec"]
    assert "$SCRIPT_PREFIX/install.sh" in spec
    assert template["Parameters"]["InstallId"]["AllowedPattern"] == "^[a-z][a-z0-9]{1,11}$"
