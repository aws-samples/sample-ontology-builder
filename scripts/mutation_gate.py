"""The plan compiler's mutation gate (COMPILER-DESIGN.md §5.2 item 5).

mutmut changes the plan compiler's code (packages/core/src/knoria_core/query/plan) one
mutation at a time and runs the plan's tests that reach the changed function
([tool.mutmut] in packages/core/pyproject.toml). A mutant no test fails survived: the
tests do not say what that code is for. The score is the share of mutants killed, of
all but those skipped; below the threshold the gate fails. A mutant no test reaches
counts as survived. A change that cannot alter any answer (an equivalent mutant) is not
made: `do_not_mutate_patterns` in [tool.mutmut], or `# pragma: no mutate` where it is,
each with why.

A full run is long (3 h 26 min on 12 cores, 14,167 mutants): the nightly's, not every
commit's. mutmut keeps what it ran in packages/core/mutants/ and on a plan change runs
again only the mutants of the functions that changed (minutes, where that cache is kept).

    uv run python scripts/mutation_gate.py            (the whole plan compiler)
    uv run python scripts/mutation_gate.py --report   (the last run's results only)
    uv run python scripts/mutation_gate.py 'knoria_core.query.plan.cost*'
"""

import argparse
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

CORE = Path(__file__).resolve().parents[1] / "packages" / "core"
THRESHOLD = 90.0
# `    knoria_core.query.plan.cost.x_estimate__mutmut_3: survived`
# (a function of the package's __init__ has no module between)
_RESULT = re.compile(r"\s*(knoria_core\.query\.plan\.(?:([a-z_]+)\.)?x\S*): (\w[\w ]*)$")
# A mutant that hangs or crashes the tests is found as surely as one they fail.
_KILLED = {"killed", "caught by type check", "timeout", "segfault"}
_NOT_COUNTED = {"skipped", "not checked", "check was interrupted by user"}


def _mutmut(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "mutmut", *args], cwd=CORE, text=True, capture_output=True
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("names", nargs="*", help="mutant name globs (default: every one)")
    parser.add_argument("--threshold", type=float, default=THRESHOLD)
    parser.add_argument("--report", action="store_true", help="read the last run, run none")
    args = parser.parse_args()
    if not args.report:
        ran = subprocess.run([sys.executable, "-m", "mutmut", "run", *args.names], cwd=CORE)
        if ran.returncode not in (0, 1):
            print(f"mutation: mutmut run failed ({ran.returncode})")
            return 2
    listed = _mutmut("results", "--all", "true")
    by_module, survivors = tally(listed.stdout.splitlines())
    if not by_module:
        print("mutation: no results; run the gate without --report first")
        return 2
    total: Counter[str] = Counter()
    print(f"{'module':<12} {'killed':>7} {'lived':>7} {'score':>7}")
    for module in sorted(by_module):
        counts = by_module[module]
        total.update(counts)
        print(f"{module:<12} {_killed(counts):>7} {_lived(counts):>7} {score(counts):>6.1f}%")
    overall = score(total)
    print(f"{'all':<12} {_killed(total):>7} {_lived(total):>7} {overall:>6.1f}%")
    kept = CORE / "mutants" / "survivors.txt"
    kept.write_text("\n".join(sorted(survivors)) + "\n")
    print(f"mutation: {len(survivors)} survivors listed in {kept.relative_to(CORE.parents[1])}")
    print("mutation: `uv run mutmut show <name>` (in packages/core) shows one")
    if overall < args.threshold:
        print(f"mutation: {overall:.1f}% is below the gate's {args.threshold:.0f}%")
        return 1
    print(f"mutation: {overall:.1f}% holds the gate's {args.threshold:.0f}%")
    return 0


def tally(lines: list[str]) -> tuple[dict[str, Counter[str]], list[str]]:
    """`mutmut results --all true` as each module's count of each status, and the
    mutants that lived (`name: status`)."""
    by_module: dict[str, Counter[str]] = defaultdict(Counter)
    survivors: list[str] = []
    for line in lines:
        found = _RESULT.match(line)
        if not found:
            continue
        name, module, status = found.groups()
        by_module[module or "__init__"][status] += 1
        if status not in _KILLED | _NOT_COUNTED:
            survivors.append(f"{name}: {status}")
    return by_module, survivors


def _killed(counts: Counter[str]) -> int:
    return sum(n for status, n in counts.items() if status in _KILLED)


def _lived(counts: Counter[str]) -> int:
    return sum(n for status, n in counts.items() if status not in _KILLED | _NOT_COUNTED)


def score(counts: Counter[str]) -> float:
    counted = _killed(counts) + _lived(counts)
    return 100.0 * _killed(counts) / counted if counted else 100.0


if __name__ == "__main__":
    sys.exit(main())
