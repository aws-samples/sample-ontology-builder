"""scripts/deployed_commit.py: the release running is the one its deploy stamped, and the
deployed-app tag is trusted only when it says the same; deploy-app moves the tag only
after its deploy succeeded."""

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
