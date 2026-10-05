"""The live corpus is found from any worktree (through the git common dir), and missing
it fails a local run with its path, skipped in CI only by the reason CI_SKIPS names."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from live_corpus import LOCAL_ONLY, RELATIVE, live_corpus, require_live


def _git(cwd: Path, *args: str) -> None:
    # Not the repository a commit hook runs this in (GIT_DIR, GIT_INDEX_FILE).
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env=env)


def test_a_worktree_finds_the_main_checkout_s_corpus(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q")
    _git(
        main,
        "-c",
        "user.email=t@t",
        "-c",
        "user.name=t",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "x",
    )
    corpus = main / RELATIVE
    corpus.parent.mkdir(parents=True)
    corpus.write_text("{}", encoding="utf-8")
    _git(main, "worktree", "add", "-q", str(tmp_path / "other"))
    assert live_corpus(tmp_path / "other") == corpus
    assert live_corpus(main) == corpus


def test_missing_it_fails_a_local_run_with_its_path_and_skips_in_ci(tmp_path, monkeypatch):
    absent = tmp_path / RELATIVE
    monkeypatch.delenv("CI", raising=False)
    with pytest.raises(pytest.fail.Exception, match=str(absent)):
        require_live(absent)
    monkeypatch.setenv("CI", "true")
    with pytest.raises(pytest.skip.Exception, match=LOCAL_ONLY):
        require_live(absent)
