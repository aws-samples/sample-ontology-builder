"""scripts/deployed_commit.py: the release running is the one its deploy stamped, and the
deployed-app tag is trusted only when it says the same; deploy-app moves the tag only
after its deploy succeeded."""

import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import deployed_commit  # noqa: E402
from deployed_commit import Unknown, verified  # noqa: E402

LIVE = "a" * 40
OTHER = "b" * 40


def test_the_stamped_commit_is_the_one_deployed_when_the_tag_agrees():
    assert verified({"KNORIA_COMMIT": LIVE}, LIVE) == LIVE


@pytest.mark.parametrize("tagged", [OTHER, ""])
def test_a_tag_that_disagrees_with_the_function_fails_loudly(tagged):
    with pytest.raises(Unknown, match="the deployed API function runs aaaaaaaaaaaa"):
        verified({"KNORIA_COMMIT": LIVE}, tagged)


def test_an_unstamped_function_is_taken_only_as_the_operator_names_it(capsys):
    with pytest.raises(Unknown, match="--running"):
        verified({}, LIVE)
    assert verified({}, LIVE, named=OTHER) == OTHER
    assert "operator's word" in capsys.readouterr().out


def test_a_named_release_other_than_the_stamped_one_is_refused():
    with pytest.raises(Unknown, match="named bbbbbbbbbbbb"):
        verified({"KNORIA_COMMIT": LIVE}, LIVE, named=OTHER)


def _deploy_app() -> list[str]:
    return tomllib.loads((ROOT / "mise.toml").read_text())["tasks"]["deploy-app"]["run"]


def test_deploy_app_stamps_the_commit_and_moves_the_tag_after_its_deploy():
    steps = _deploy_app()
    [deploy] = [i for i, s in enumerate(steps) if "cdk deploy Knoria-App" in s]
    assert 'KNORIA_COMMIT="$(git rev-parse HEAD)"' in steps[deploy]
    assert steps[deploy + 1 :] == ["git tag -f deployed-app HEAD"]


@pytest.mark.skipif(shutil.which("mise") is None, reason="mise runs the tasks")
def test_a_failed_step_runs_no_step_after_it(tmp_path):
    # What deploy-app relies on for "a failed deploy does not move the tag".
    (tmp_path / "mise.toml").write_text('[tasks.t]\nrun = ["exit 3", "touch moved"]\n')
    env = os.environ | {"MISE_TRUSTED_CONFIG_PATHS": str(tmp_path / "mise.toml")}
    ran = subprocess.run(["mise", "run", "t"], cwd=tmp_path, env=env, capture_output=True)
    assert ran.returncode != 0
    assert not (tmp_path / "moved").exists()


def test_the_tag_read_is_empty_without_one(tmp_path):
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    assert deployed_commit.tag_commit(tmp_path) == ""


def test_deploy_app_refuses_a_tree_other_than_its_commit_before_cdk_runs(tmp_path):
    steps = _deploy_app()
    [clean] = [i for i, s in enumerate(steps) if "git status --porcelain" in s]
    [deploy] = [i for i, s in enumerate(steps) if "cdk deploy Knoria-App" in s]
    assert clean < deploy

    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / ".gitignore").write_text(".model-smoke-ok\n")
    (tmp_path / "packages").mkdir()
    (tmp_path / "packages" / "app.py").write_text("x = 1\n")
    git("add", ".")
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "release")

    def run(step):
        return subprocess.run(["sh", "-c", step], cwd=tmp_path, capture_output=True, text=True)

    assert run(steps[clean]).returncode == 0
    (tmp_path / "packages" / "app.py").write_text("x = 2\n")
    (tmp_path / "packages" / "new.py").write_text("")
    refused = run(steps[clean])
    assert refused.returncode != 0
    assert "packages/app.py" in refused.stdout and "packages/new.py" in refused.stdout


def _release_fake(path: Path, body: str) -> None:
    # The running interpreter: a CI image may have Python only through mise, not on PATH.
    path.write_text(f"#!{sys.executable}\n" + body)
    path.chmod(0o755)


@pytest.mark.skipif(shutil.which("mise") is None, reason="mise executes the release task steps")
@pytest.mark.parametrize("failure", ["approval", "admission", "cdk", ""])
def test_first_activation_is_after_approval_before_cdk_and_survives_deploy_failure(
    tmp_path, failure
):
    scripts = tmp_path / "bin"
    scripts.mkdir()
    (tmp_path / "packages/infra").mkdir(parents=True)
    events = tmp_path / "events"
    marker = tmp_path / "activation"
    stamp = tmp_path / "deployed"
    shared = (
        "import os,sys\n"
        "from pathlib import Path\n"
        "def event(value):\n"
        "    with open(os.environ['TEST_RELEASE_EVENTS'],'a') as file: file.write(value+'\\n')\n"
    )
    _release_fake(
        scripts / "uv",
        shared
        + "args=sys.argv[1:]\n"
        + "if args==['run','python','scripts/deploy_approval.py']:\n"
        + "    event('approval')\n"
        + "    if os.environ['TEST_RELEASE_FAILURE']=='approval': sys.exit(2)\n"
        + "    print('broadening')\n"
        + "elif args==['run','python','scripts/membership_release.py','--before-deploy']:\n"
        + "    event('admission')\n"
        + "    if os.environ['TEST_RELEASE_FAILURE']=='admission': sys.exit(3)\n"
        + "    Path(os.environ['TEST_RELEASE_ACTIVATION']).touch()\n"
        + "elif args==['run','python','scripts/knoria_ops.py','prompts-push']:\n"
        + "    event('prompts')\n"
        + "    print('b'*64)\n"
        + "else: sys.exit(90)\n",
    )
    _release_fake(
        scripts / "git",
        shared
        + "args=sys.argv[1:]\n"
        + "if args==['rev-parse','HEAD']: print('a'*40)\n"
        + "elif args==['tag','-f','deployed-app','HEAD']:\n"
        + "    event('deployed-app')\n"
        + "    Path(os.environ['TEST_RELEASE_STAMP']).touch()\n"
        + "else: sys.exit(91)\n",
    )
    _release_fake(
        scripts / "pnpm",
        shared
        + "assert sys.argv[1:5]==['exec','cdk','deploy','Knoria-App']\n"
        + "assert Path(os.environ['TEST_RELEASE_ACTIVATION']).exists()\n"
        + "assert os.environ['KNORIA_COMMIT']=='a'*40\n"
        # The functions are pinned to the prompt set stored just before (core/prompts).
        + "assert os.environ['KNORIA_PROMPT_SET']=='b'*64\n"
        + "event('cdk')\n"
        + "if os.environ['TEST_RELEASE_FAILURE']=='cdk': sys.exit(4)\n",
    )
    env = os.environ | {
        "PATH": str(scripts) + os.pathsep + os.environ["PATH"],
        "TEST_RELEASE_EVENTS": str(events),
        "TEST_RELEASE_ACTIVATION": str(marker),
        "TEST_RELEASE_STAMP": str(stamp),
        "TEST_RELEASE_FAILURE": failure,
        "KNORIA_MEMBERSHIP_WRITES": "1",
        "KNORIA_SPEC_ENGINE": "llm_membership",
    }
    steps = _deploy_app()
    [index] = [i for i, step in enumerate(steps) if "cdk deploy Knoria-App" in step]
    config = tmp_path / "mise.toml"
    # mise puts the tools it manages (uv, pnpm) ahead of PATH, as on the CI image;
    # the fakes come first through the task config itself.
    config.write_text(
        "[env]\n_.path = " + json.dumps([str(scripts)]) + "\n"
        "[tasks.release-check]\nrun = " + json.dumps(steps[index:]) + "\n"
    )
    env["MISE_TRUSTED_CONFIG_PATHS"] = str(config)
    result = subprocess.run(
        ["mise", "run", "release-check"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    expected = ["approval"]
    if failure != "approval":
        expected.append("admission")
    if failure not in ("approval", "admission"):
        expected += ["prompts", "cdk"]
    if not failure:
        expected.append("deployed-app")
    assert events.exists(), result.stderr
    assert events.read_text().splitlines() == expected, result.stderr
    assert (result.returncode == 0) is (failure == "")
    assert marker.exists() is (failure not in ("approval", "admission"))
    assert stamp.exists() is (failure == "")


@pytest.mark.parametrize("writes", ["0", "1"])
def test_direct_infra_deploy_uses_the_off_only_gate_before_cdk(tmp_path, writes):
    scripts = tmp_path / "bin"
    scripts.mkdir()
    events = tmp_path / "events"
    _release_fake(
        scripts / "uv",
        "import os,sys\n"
        "assert sys.argv[1:]==['run','python',"
        "'../../scripts/membership_release.py','--all-stacks']\n"
        "with open(os.environ['TEST_RELEASE_EVENTS'],'a') as file: file.write('admission\\n')\n"
        "sys.exit(0 if os.environ['KNORIA_MEMBERSHIP_WRITES']=='0' else 2)\n",
    )
    _release_fake(
        scripts / "cdk",
        "import os,sys\n"
        "assert sys.argv[1:3]==['deploy','--all']\n"
        "with open(os.environ['TEST_RELEASE_EVENTS'],'a') as file: file.write('cdk\\n')\n",
    )
    scripts_config = json.loads((ROOT / "packages/infra/package.json").read_text())["scripts"]
    env = os.environ | {
        "PATH": str(scripts) + os.pathsep + os.environ["PATH"],
        "KNORIA_MEMBERSHIP_WRITES": writes,
        "KNORIA_SPEC_ENGINE": "llm",
        "TEST_RELEASE_EVENTS": str(events),
    }
    result = subprocess.run(
        ["sh", "-e", "-c", scripts_config["deploy"]],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert events.read_text().splitlines() == (
        ["admission", "cdk"] if writes == "0" else ["admission"]
    )
    assert (result.returncode == 0) is (writes == "0")
    assert "membership_release" not in scripts_config["synth"]
    assert "membership_release" not in scripts_config["diff"]
    assert tomllib.loads((ROOT / "mise.toml").read_text())["tasks"]["deploy"]["run"][0] == (
        "pnpm --filter @knoria/infra run deploy"
    )
