"""The plan compiler is typed strictly (mypy --strict, pyproject [tool.mypy]), and the
invariants that are types are refused by the type checker too, not only at runtime: each
line of typecheck/refused_plans.py marked `# refused: <code>` is an error of that code,
and no other line is."""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[3]
REFUSED = Path(__file__).parent / "typecheck" / "refused_plans.py"


def _mypy(*args: str) -> list[str]:
    # In a process of its own. Run in the suite's process (mypy.api.run), mypy's build stayed
    # in memory once it returned: test-core-b's process held about 695 MB more from this
    # test to its end, near half of its 1.4 GB peak (2026-12-11), and on CI's small runner
    # the job stalled for minutes past half its tests and often died there with no test
    # failed. Plain text whatever the shell forces (FORCE_COLOR): the lines are read below.
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "--config-file",
            str(ROOT / "pyproject.toml"),
            "--no-color-output",
            *args,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert not done.stderr, done.stderr
    return done.stdout.splitlines()


def test_the_plan_compiler_type_checks_strictly():
    said = _mypy()
    assert said[-1].startswith("Success"), "\n".join(said)


def test_the_type_checker_refuses_every_plan_the_node_types_forbid():
    marked = {
        (i, m[1])
        for i, line in enumerate(REFUSED.read_text(encoding="utf-8").splitlines(), start=1)
        if (m := re.search(r"# refused: ([\w-]+)", line))
    }
    found = {
        (int(m[1]), m[2])
        for line in _mypy(str(REFUSED))
        if (m := re.search(r"refused_plans\.py:(\d+): error: .*\[([\w-]+)\]$", line))
    }
    assert len(marked) == 11 and found == marked
