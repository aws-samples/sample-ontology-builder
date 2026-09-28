"""Every test of the suite runs with no GIT_* variable. A commit hook runs tests with the
repository's GIT_DIR and GIT_INDEX_FILE set (a worktree's: its config is the shared
repository's), and a test's git in a temporary directory would act on that repository:
one such `git init` marked it bare (2026-09-28)."""

import os

import pytest


@pytest.fixture(autouse=True)
def _no_git_environment(monkeypatch):
    for name in list(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)
