"""The plan compiler's mutation gate, a ratchet (COMPILER-DESIGN.md §5.2 item 5).

mutmut changes the plan compiler's code (packages/core/query/plan) one
mutation at a time and runs the plan's tests that reach the changed function
([mutmut] in packages/setup.cfg; mutmut runs from packages/, so a mutant is named by the
module the tests import: core.query.plan.lower). A mutant no test fails survived: the
tests do not say what that code is for.

A module's score is its mutants killed (a hang or a crash of the tests too) of those
counted: a mutant no test reaches counts as lived, a skipped one not at all, and an
equivalent one (a change that cannot alter any answer) not at all. Equivalent mutants
are files, not judgement: a node invariant's refusal text is not mutated
(`do_not_mutate_patterns`), and each other kind is a line of mutation_equivalents.tsv,
matched by its module, function, line and mutation. An entry no surviving mutant
matches any more (the line changed, or its mutant is now killed) is stale, and fails the
gate until it is removed.

    mise run mutation                  the plan modules changed from main (git), each at
                                       or above its baseline (mutation_baseline.json)
    mise run mutation --full           every module (3 h 26 min on 12 cores in 2026-09; 14.5k
                                       mutants and about 8 h in 2026-10): at a release of
                                       the plan, and after a module is split or renamed
    ... --modules lower,resolve        these modules, changed or not (tests added for them)
    ... --raise-baseline               the modules run written as the new baseline, where
                                       they rose (a reviewed change of the JSON)
    ... --report                       the last run's results, nothing run

The tests a mutant runs are every core test module that imports the plan (core.
query.plan or a module of it, as precommit.tests_for reads imports), but those NOT_RUN
names: test_plan_types, which runs mypy (minutes a mutant, and it judges types, not
answers); the oracle package, whose surveys run only with KNORIA_ORACLE=1; and the two
sweeps over the compiler's answers, trino_conformance and figures_metamorphic (13-16 s a
run, which each of the thousands of mutants reaching the compilers would run again; the
normal suite and the oracle hold them), and the golden corpus, the plan's since
2026-10-07 (310 cases, 2.5 min a run). The list is derived, written to
[mutmut] (`--write-selection`), and lint and the commit hook fail when it is not the
derived one (`--check-selection`): a test of the plan left out would kill nothing, silently
(alike_tables, code_values and row_identity were, each found late). Any change to the list
makes mutmut run every mutant again.

    ... --write-selection              the derived list written to packages/setup.cfg
    ... --check-selection              exit 1 when the written list is not the derived one

A unit that changes a file under plan/ hands off with `--modules` of the plan modules it
changed at or above their baselines, beside its oracle (d5, 2026-10-05: step 4/5 changed
single and __init__ unmutated, and the flip found them under their baselines). A test
module that drives the plan is in the selection ([mutmut]), or its kills are not
counted.

A module with no baseline (a new one) holds the target, 90%. mutmut keeps what it ran in
packages/mutants/ and runs again only the mutants of the functions that changed: a
run stopped and started again goes on where it stopped. It keeps a verdict whatever its
tests became, so a full run also judges again each function whose tests changed since
(mutants/gate-test-digests.json: each function's digest of the tests mutmut's stats say
reach it): a weakened or deleted test no longer leaves its mutants killed. A module
named, or changed, is run again whole by mutmut itself.

Before a shape is switched (d5, 2026-10-03): every module on the switched path, run on
the commit that switches it (an earlier --full, then the incremental run on that commit);
the rest of the full run follows and a failure there is a finding, not a block. The
switched path is wider than what this gate mutates: [mutmut] only_mutate is the plan
package, so the query modules the plan's answers go through (answer routing, render and
notes, the shared helpers it imports) are not mutated. A known gap, to be closed by
widening only_mutate with a baseline of its own.
"""

import argparse
import ast
import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
# Where mutmut runs: its configuration (setup.cfg) and its results (mutants/).
MUTMUT = ROOT / "packages"
PLAN = "packages/core/query/plan"
BASELINE = ROOT / "scripts" / "mutation_baseline.json"
EQUIVALENTS = ROOT / "scripts" / "mutation_equivalents.tsv"
TARGET = 90.0
# A mutant that hangs or crashes the tests is found as surely as one they fail.
KILLED = frozenset({"killed", "caught by type check", "timeout", "segfault"})
NOT_COUNTED = frozenset({"skipped", "not checked", "check was interrupted by user"})
_PACKAGE = "core.query.plan."


@dataclass(frozen=True)
class Mutant:
    name: str
    status: str
    # The diff of its function: ("-" | "+" | " ", line), the lines as written.
    diff: tuple[tuple[str, str], ...] = ()

    @property
    def module(self) -> str:
        return module_of(self.name)

    @property
    def function(self) -> str:
        return function_of(self.name)

    @property
    def before(self) -> list[str]:
        return [line.strip() for mark, line in self.diff if mark == "-"]

    @property
    def after(self) -> list[str]:
        return [line.strip() for mark, line in self.diff if mark == "+"]

    @property
    def lived(self) -> bool:
        return self.status not in KILLED | NOT_COUNTED


def module_of(name: str) -> str:
    """core.query.plan.lower.x_lower__mutmut_3 -> lower (the package's own
    functions: __init__)."""
    rest = name.removeprefix(_PACKAGE)
    head, dot, _ = rest.partition(".")
    return head if dot else "__init__"


def function_of(name: str) -> str:
    """The function a mutant changes: `_estimate`, or `Class.method`."""
    mangled = name.partition("__mutmut_")[0].rpartition(".")[2]
    if "ǁ" in mangled:
        _, cls, method = mangled.split("ǁ")
        return f"{cls}.{method}"
    return mangled.removeprefix("x_")


def module_glob(module: str) -> str:
    return f"{_PACKAGE}x_*" if module == "__init__" else f"{_PACKAGE}{module}.*"


# ======================================================================================
# What changed
# ======================================================================================


def changed_modules(paths: Iterable[str]) -> set[str]:
    """The plan modules among the paths changed."""
    found = set()
    for path in paths:
        rest = path.removeprefix(f"{PLAN}/")
        if rest != path and rest.endswith(".py") and "/" not in rest:
            found.add(rest.removesuffix(".py"))
    return found


def git_changed(root: Path = ROOT, base: str = "main") -> list[str]:
    """The paths of the plan compiler this branch changed from `base`, committed or
    not, new files too."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

    def git(*args: str) -> list[str]:
        out = subprocess.run(
            ["git", *args], cwd=root, env=env, text=True, capture_output=True, check=True
        )
        return [line for line in out.stdout.splitlines() if line]

    # From where this branch left `base`: what `base` took since is not this change.
    [fork] = git("merge-base", base, "HEAD")
    return [
        *git("diff", "--name-only", fork, "--", PLAN),
        *git("ls-files", "--others", "--exclude-standard", "--", PLAN),
    ]


# ======================================================================================
# Equivalent mutants
# ======================================================================================


@dataclass(frozen=True)
class Equivalent:
    kind: str
    module: str
    function: str
    line: str
    mutation: str
    reason: str

    def matches(self, m: Mutant) -> bool:
        return (
            (m.module, m.function) == (self.module, self.function)
            and m.before == [self.line]
            and m.after == [self.mutation]
        )


def read_equivalents(text: str) -> list[Equivalent]:
    """kind, module, function, line, mutation, reason: tab-separated, one a line; `#`
    starts a comment."""
    found = []
    for n, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.startswith("#"):
            continue
        cells = raw.split("\t")
        if len(cells) != 6:
            raise ValueError(f"mutation_equivalents.tsv:{n}: 6 cells, not {len(cells)}")
        found.append(Equivalent(*cells))
    return found


def equivalents_of(
    mutants: Sequence[Mutant], entries: Sequence[Equivalent], modules: set[str]
) -> tuple[set[str], list[str]]:
    """The surviving mutants an entry names, and the entries (of the modules run) that
    name none: stale, each with why."""
    named: set[str] = set()
    stale = []
    for e in entries:
        if e.module not in modules:
            continue
        lived = [m.name for m in mutants if m.lived and e.matches(m)]
        if lived:
            named.update(lived)
            continue
        killed = any(e.matches(m) for m in mutants if not m.lived)
        why = "its mutant is killed now" if killed else "no mutant of that line and mutation"
        stale.append(f"{e.module} {e.function}: {e.line} -> {e.mutation} ({why})")
    return named, stale


# ======================================================================================
# Groups, in the order they are to be killed: correctness before text
# ======================================================================================

_CARDINALITY = re.compile(r'"(N:1|1:1|1:N|N:N)"')
_REFUSAL = re.compile(r"\b(ResolveError|Unsupported)\(")
_NOTE = re.compile(r"\bnote\(")
_EXPLAIN = frozenset({"describe", "explain_text", "_agg", "_predicate", "_days", "_point_text"})
GROUPS = ("joins", "refusals", "notes", "explain")


def _within(m: Mutant, call: re.Pattern[str]) -> bool:
    """The changed line is the call's, or an argument line of it (the call opened on a
    line just before, not closed since)."""
    marks = list(m.diff)
    first = next((i for i, (mark, _) in enumerate(marks) if mark == "-"), None)
    if first is None:
        return False
    if call.search(marks[first][1]):
        return True
    for mark, line in reversed(marks[max(0, first - 3) : first]):
        if mark != " " or line.strip().startswith(")"):
            return False
        if call.search(line):
            return not line.rstrip().endswith(")")
    return False


def group_of(m: Mutant) -> str | None:
    """1 a join's cardinality; 2 a refusal's code and values (they are the fallthrough
    counts); 3 a note's values; 4 the plan as the web draws it."""
    if any(_CARDINALITY.search(line) for line in m.before):
        return "joins"
    if _within(m, _REFUSAL):
        return "refusals"
    if _within(m, _NOTE):
        return "notes"
    if m.module == "render" and m.function in _EXPLAIN:
        return "explain"
    return None


# ======================================================================================
# Scores
# ======================================================================================


@dataclass
class Counts:
    killed: int = 0
    lived: int = 0
    equivalent: int = 0
    survivors: list[str] = field(default_factory=list)

    @property
    def score(self) -> float:
        counted = self.killed + self.lived
        return 100.0 * self.killed / counted if counted else 100.0

    def row(self) -> dict[str, float | int]:
        return {
            "killed": self.killed,
            "lived": self.lived,
            "equivalent": self.equivalent,
            "score": round(self.score, 2),
        }


def tally(
    mutants: Iterable[Mutant], equivalent: set[str], key: str = "module"
) -> dict[str, Counts]:
    counts: dict[str, Counts] = {}
    for m in mutants:
        name = m.module if key == "module" else group_of(m)
        if name is None or m.status in NOT_COUNTED:
            continue
        c = counts.setdefault(name, Counts())
        if m.name in equivalent:
            c.equivalent += 1
        elif m.lived:
            c.lived += 1
            c.survivors.append(f"{m.name}: {m.status}")
        else:
            c.killed += 1
    return counts


def verdict(scores: dict[str, Counts], baseline: dict[str, dict[str, float]]) -> list[str]:
    """The modules run whose score fell below their baseline (a new one: the target)."""
    failed = []
    for module, c in sorted(scores.items()):
        floor = baseline.get(module, {}).get("score", TARGET)
        if round(c.score, 2) < floor:
            failed.append(f"{module}: {c.score:.2f}% is below its baseline {floor:.2f}%")
    return failed


def raised(
    baseline: dict[str, dict[str, float]], scores: dict[str, Counts]
) -> tuple[dict[str, dict[str, float]], list[str]]:
    """The baseline with each module run that rose written anew; one that fell is not."""
    new = {k: dict(v) for k, v in baseline.items()}
    said = []
    for module, c in sorted(scores.items()):
        old = baseline.get(module, {}).get("score")
        if old is not None and round(c.score, 2) < old:
            said.append(f"{module}: {c.score:.2f}% is below {old:.2f}%, not lowered")
            continue
        new[module] = c.row()
        said.append(f"{module}: {old if old is not None else '-'} -> {c.score:.2f}%")
    return new, said


# ======================================================================================
# The tests a mutant runs
# ======================================================================================

CONFIG = MUTMUT / "setup.cfg"
# Of the tests importing the plan, those a mutant does not run, and why (the docstring).
NOT_RUN = (
    "core/tests/test_plan_types.py",
    "core/tests/oracle/",
    "core/tests/test_trino_conformance.py",
    "core/tests/test_figures_metamorphic.py",
    "core/tests/test_golden.py",
)
# The list, one indented line a test module (setup.cfg's form of a list).
_SELECTION = re.compile(r"^(pytest_add_cli_args_test_selection =\n)((?:[ \t]+\S[^\n]*\n)*)", re.M)


def selection(root: Path = ROOT) -> list[str]:
    """Every core test module importing the plan, as mutmut names it from packages/."""
    from precommit import tests_for

    plan = f"{PLAN}/__init__.py"
    where = root / "packages"
    return sorted(
        found
        for test in tests_for([plan], root, transitive=False)
        if test.startswith("packages/core/tests/")
        and not (found := str((root / test).relative_to(where))).startswith(NOT_RUN)
    )


def written_selection(text: str) -> list[str]:
    found = _SELECTION.search(text)
    assert found, "no pytest_add_cli_args_test_selection in [mutmut]"
    return [line.strip() for line in found.group(2).splitlines()]


def with_selection(text: str, tests: Sequence[str]) -> str:
    listed = "".join(f"    {t}\n" for t in tests)
    return _SELECTION.sub(lambda m: m.group(1) + listed, text, count=1)


# ======================================================================================
# mutmut
# ======================================================================================


def _run(modules: Sequence[str] | None) -> int:
    if modules is not None:
        # Named modules are rerun, but mutmut's incremental statistics can retain the
        # old call graph after a helper is extracted: only newly added tests reach
        # the helper in that cache. Rebuild reachability from the full test selection;
        # retain the mutants and their verdict files, which mutmut reruns by module.
        (MUTMUT / "mutants" / "mutmut-stats.json").unlink(missing_ok=True)
    names = [] if modules is None else [module_glob(m) for m in sorted(modules)]
    return subprocess.run([sys.executable, "-m", "mutmut", "run", *names], cwd=MUTMUT).returncode


def _mutants(modules: set[str] | None) -> list[Mutant]:
    """Every mutant mutmut made of the modules (None: all), with its status and diff."""
    os.chdir(MUTMUT)  # mutmut reads its config and its results from here
    from mutmut.mutation.data import SourceFileMutationData
    from mutmut.mutation.diff_apply import get_diff_for_mutant
    from mutmut.stats import status_by_exit_code
    from mutmut.utils.file_utils import walk_mutatable_files

    found = []
    for path in walk_mutatable_files():
        data = SourceFileMutationData(path=path)
        data.load()
        for name, code in data.exit_code_by_key.items():
            if modules is not None and module_of(name) not in modules:
                continue
            status = status_by_exit_code[code]
            diff = get_diff_for_mutant(name, path=data.path) if status not in NOT_COUNTED else ""
            lines = tuple(
                (line[0], line[1:])
                for line in diff.splitlines()
                if line[:1] in ("-", "+", " ") and not line.startswith(("---", "+++"))
            )
            found.append(Mutant(name, status, lines))
    return found


# ======================================================================================
# What a verdict was judged by
# ======================================================================================

# mutmut keeps a mutant's verdict while its function's code is unchanged, whatever its
# tests became: a test weakened or deleted leaves a killed mutant killed (the gate reads
# high), a test added kills no survivor kept (2026-10-06: nodes' own_time_key). Each
# function's verdicts are kept here with a digest of the test files that reach it, and
# judged again when they change.
DIGESTS = "gate-test-digests.json"  # in MUTMUT/mutants/, beside mutmut's own
# How a digest is made: digests made otherwise are none to compare (the next run records
# them), never a reason to judge every function again.
DIGEST_FORM = 3
_IMPORTED = re.compile(r"^\s*(?:from|import)\s+([A-Za-z_][\w.]*)", re.M)


def function_of_key(key: str) -> str:
    """core.query.plan.nodes.x_f__mutmut_3 -> core.query.plan.nodes.x_f, as
    mutmut's stats name it."""
    return key.partition("__mutmut_")[0].replace("__init__.", "")


def tests_of(stats: dict[str, Any]) -> dict[str, set[str]]:
    """Each function's tests (mutmut's stats), as node ids (tests/x.py::test_y[case])."""
    return {
        function: set(tests)
        for function, tests in stats.get("tests_by_mangled_function_name", {}).items()
    }


@dataclass(frozen=True)
class TestFile:
    """A test file as its tests are judged: each test's own source, and what they share
    (the file's other code, every conftest.py pytest loads for it up to the repository's
    root, the test package's modules it imports: tests/x.py, tests/x/y.py). Its path is
    mutmut's, from where mutmut runs (core/tests/x.py)."""

    shared: str
    own: dict[str, str]

    @classmethod
    def read(cls, core: Path, path: str, seen: frozenset[str] = frozenset()) -> TestFile:
        """`seen`: the test modules on the way here (an import cycle reads each once)."""
        tests = core / path[: path.index("tests/") + len("tests")]
        found = core / path
        if not found.exists():
            return cls(shared="<gone>", own={})
        text = found.read_text(encoding="utf-8")
        own: dict[str, str] = {}
        lines = text.splitlines(keepends=True)
        taken: set[int] = set()
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith(
                "test"
            ):
                first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
                span = range(first - 1, node.end_lineno or node.lineno)
                own[node.name] = "".join(lines[i] for i in span)
                taken.update(span)
        rest = "".join(line for i, line in enumerate(lines) if i not in taken)
        h = hashlib.sha256(rest.encode())
        # Every conftest.py pytest loads for this file: each folder from its own up to the
        # repository's root (the root's conftest.py is the whole suite's). A core outside
        # the repository (a test's own layout) is its own top.
        root, here = ROOT.resolve(), found.resolve().parent
        top = root if core.resolve().is_relative_to(root) else core.resolve()
        for parent in [here, *here.parents]:
            conftest = parent / "conftest.py"
            if conftest.exists():
                h.update(conftest.read_bytes())
            if parent == top:
                break
        # A test module imported is read as its tests share it: its tests are its own.
        for name in sorted(set(_IMPORTED.findall(text))):
            parts = name.split(".")
            for candidate in (
                tests.joinpath(*parts).with_suffix(".py"),
                tests.joinpath(*parts, "__init__.py"),
            ):
                imported = str(candidate.relative_to(core))
                if candidate.exists() and candidate != found and imported not in seen:
                    h.update(cls.read(core, imported, seen | {path}).shared.encode())
        return cls(shared=h.hexdigest(), own=own)

    def digest(self, test: str) -> str:
        """A test's digest: its own source and what it shares; a test no longer there is
        gone (a case of a parametrized test is its function's)."""
        name = test.partition("[")[0].rpartition("::")[2]
        own = self.own.get(name, "<gone>")
        return hashlib.sha256(f"{self.shared}\0{own}".encode()).hexdigest()


def digests(core: Path, stats: dict[str, Any]) -> dict[str, str]:
    """Each function's digest of the tests that reach it, as they are now."""
    files: dict[str, TestFile] = {}
    out = {}
    for function, tests in tests_of(stats).items():
        parts = []
        for test in sorted(tests):
            path = test.partition("::")[0]
            if path not in files:
                files[path] = TestFile.read(core, path)
            parts.append(files[path].digest(test))
        out[function] = hashlib.sha256("\n".join(parts).encode()).hexdigest()
    return out


def tests_changed(stored: dict[str, str], now: dict[str, str]) -> set[str]:
    """The functions whose tests changed since their verdicts. One with no digest kept
    (new, or kept before this) is as mutmut keeps it."""
    return {f for f, digest in now.items() if f in stored and stored[f] != digest}


def reset(core: Path, functions: set[str]) -> int:
    """Each of those functions' mutants without a verdict, so mutmut tests it again; how
    many."""
    count = 0
    for meta in sorted((core / "mutants").rglob("*.py.meta")):
        data = json.loads(meta.read_text())
        codes = data["exit_code_by_key"]
        again = [
            k for k, code in codes.items() if code is not None and function_of_key(k) in functions
        ]
        for key in again:
            codes[key] = None
        if again:
            meta.write_text(json.dumps(data, indent=4))
            count += len(again)
    return count


def _stats(core: Path) -> dict[str, Any]:
    found = core / "mutants" / "mutmut-stats.json"
    return json.loads(found.read_text()) if found.exists() else {}


def _kept_digests() -> dict[str, str]:
    found = MUTMUT / "mutants" / DIGESTS
    kept = json.loads(found.read_text()) if found.exists() else {}
    functions: dict[str, str] = kept.get("functions", {})
    return functions if kept.get("form") == DIGEST_FORM else {}


def _keep_digests(modules: set[str] | None) -> None:
    """The digests of the functions just judged (a run of `modules`, None: all), the
    others' kept as they were: a function not run is not judged by its tests now."""
    now = digests(MUTMUT, _stats(MUTMUT))
    kept = _kept_digests()
    for function, digest in now.items():
        if modules is None or module_of(f"{function}__mutmut_0") in modules:
            kept[function] = digest
    written = {"form": DIGEST_FORM, "functions": kept}
    if (MUTMUT / "mutants").is_dir():  # none: mutmut has run nothing here
        (MUTMUT / "mutants" / DIGESTS).write_text(
            json.dumps(written, indent=1, sort_keys=True) + "\n"
        )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--full", action="store_true", help="every module, not the changed")
    parser.add_argument("--modules", help="these modules (comma-separated), not the changed")
    parser.add_argument("--raise-baseline", action="store_true")
    parser.add_argument("--report", action="store_true", help="read the last run, run none")
    parser.add_argument("--write-selection", action="store_true")
    parser.add_argument("--check-selection", action="store_true")
    args = parser.parse_args(argv)
    if args.write_selection or args.check_selection:
        text = CONFIG.read_text()
        derived, listed = selection(), written_selection(text)
        if args.write_selection:
            CONFIG.write_text(with_selection(text, derived))
            print(f"mutation: {len(derived)} test modules selected")
            return 0
        if derived != listed:
            for t in sorted(set(derived) - set(listed)):
                print(f"mutation: {t} imports the plan and is not in [mutmut]")
            for t in sorted(set(listed) - set(derived)):
                print(f"mutation: {t} is in [mutmut] and does not import the plan")
            print("mutation: the selection is derived; run: mise run mutation --write-selection")
            return 1
        return 0
    baseline = json.loads(BASELINE.read_text())["modules"] if BASELINE.exists() else {}
    modules: set[str] | None = None
    if args.modules:
        modules = {m.strip() for m in args.modules.split(",") if m.strip()}
    elif not args.full:
        modules = changed_modules(git_changed())
        if not modules:
            print("mutation: no plan module differs from main; --full runs every one")
            return 0
        print(f"mutation: the plan modules changed from main: {', '.join(sorted(modules))}")
    if not args.report:
        if modules is None:
            # A full run keeps every verdict mutmut has: those whose tests changed are
            # judged again (modules named are run again whole by mutmut itself).
            again = tests_changed(_kept_digests(), digests(MUTMUT, _stats(MUTMUT)))
            if again:
                n = reset(MUTMUT, again)
                print(f"mutation: {len(again)} functions' tests changed: {n} mutants run again")
        if _run(None if modules is None else sorted(modules)) != 0:
            print("mutation: mutmut run failed (a test failing unmutated fails it too)")
            return 2
        _keep_digests(modules)
    mutants = _mutants(modules)
    if not mutants:
        print("mutation: no results; run it without --report first")
        return 2
    unchecked = [m.name for m in mutants if m.status == "not checked"]
    if unchecked:
        # A run cut short: its mutants not run would count as nothing.
        print(f"mutation: {len(unchecked)} mutants not checked, e.g. {unchecked[0]}")
        return 2
    run = modules or {m.module for m in mutants}
    named, stale = equivalents_of(mutants, read_equivalents(EQUIVALENTS.read_text()), run)
    scores = tally(mutants, named)
    print(f"{'module':<12} {'killed':>7} {'lived':>6} {'equiv':>6} {'score':>8} {'baseline':>9}")
    for module, c in sorted(scores.items()):
        floor = baseline.get(module, {}).get("score")
        shown = f"{floor:.2f}%" if floor is not None else "-"
        print(
            f"{module:<12} {c.killed:>7} {c.lived:>6} {c.equivalent:>6} {c.score:>7.2f}% {shown:>9}"
        )
    total = Counts(
        killed=sum(c.killed for c in scores.values()),
        lived=sum(c.lived for c in scores.values()),
        equivalent=sum(c.equivalent for c in scores.values()),
    )
    print(
        f"{'all run':<12} {total.killed:>7} {total.lived:>6} {total.equivalent:>6}"
        f" {total.score:>7.2f}%"
    )
    groups = tally(mutants, named, key="group")
    for name in GROUPS:
        if name in groups:
            g = groups[name]
            print(f"group {name:<10} {g.killed:>5} killed {g.lived:>5} lived {g.score:>7.2f}%")
    survivors = sorted(s for c in scores.values() for s in c.survivors)
    kept = MUTMUT / "mutants" / "survivors.txt"
    kept.write_text("\n".join(survivors) + "\n")
    print(f"mutation: {len(survivors)} survivors in {kept.relative_to(ROOT)} (mutmut show)")
    for s in stale:
        print(f"mutation: stale equivalent: {s}")
    if args.raise_baseline:
        new, said = raised(baseline, scores)
        for line in said:
            print(f"mutation: baseline {line}")
        written = {"target": TARGET, "modules": new}
        BASELINE.write_text(json.dumps(written, indent=2, sort_keys=True) + "\n")
        baseline = new
    failed = verdict(scores, baseline)
    for line in failed:
        print(f"mutation: {line}")
    if failed or stale:
        return 1
    print(f"mutation: every module run holds its baseline; all run {total.score:.2f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
