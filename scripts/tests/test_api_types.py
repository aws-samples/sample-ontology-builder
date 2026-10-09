"""The web app's API types made from the API's schema (scripts/api_types.py)."""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    import api_types
finally:
    sys.path.pop(0)


def test_types_not_made_say_how_to_install_the_web_app_s_dependencies(monkeypatch, capsys):
    """A worktree with no node_modules: pnpm exits 254, and the check says what to do
    instead of a traceback (b6, 2026-10-03)."""

    def failed(command, **kwargs):
        return subprocess.CompletedProcess(command, 254, "", "ERR_PNPM_RECURSIVE_EXEC_FIRST_FAIL")

    monkeypatch.setattr(api_types.subprocess, "run", failed)
    assert api_types.main(["--check"]) == 1
    said = capsys.readouterr().out
    assert "pnpm install --frozen-lockfile" in said and "ERR_PNPM" in said
