"""The checks a commit runs before it is made: ruff on the staged Python files, and the
test modules of what they change (a test module itself, or every test module importing
a changed source module). While no one watches, this is the net under each commit.
A staged change to the core package that alters what an answer path sends the model (its
request on the prompt A/B's fixture, built with no model call) is warned about unless a
prompt A/B report measured that request; the warning never fails the commit. A staged
binary file (compressed, archived, or holding a NUL byte) is refused: no scanner reads
one, ours or Code Defender, so a fixture is kept as text.
A run of test modules that passed is remembered for the content it ran on (the whole
working tree git sees, uv.lock with it, the interpreter, the KNORIA_* settings), in git's
own folder like prompt-ab's reports: the same modules over the same content are not run
again (a retried or amended commit, a merge whose tree a branch commit already had). A
failed run is never remembered; KNORIA_HOOK_NO_CACHE=1 runs them whatever is remembered.
KNORIA_HOOK_SKIP_TESTS=1 runs none of them, said each time (2026-12-04 user: while a run
of fixes is made, the full suites run on a remote worker instead and once more over the
whole range before a push); every other check here still runs.
A staged line naming an identifier of the local list (a customer's names: identifier_list,
kept in git's own folder, so no commit holds it and every worktree shares it) fails it,
said by where alone; with no list, nothing is checked. So does a commit message naming
one (the commit-msg hook, `--message`): history keeps a message as it keeps a file.

    uv run python scripts/precommit.py                 (the pre-commit hook: mise run hooks)
    uv run python scripts/precommit.py --message FILE  (the commit-msg hook)
    uv run python scripts/precommit.py --range A..B    (each commit of a range: CI, merge-one)
"""

import ast
import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from prompt_ab import CORE, agent_coverage_advisory, reports, staged_changes

ROOT = Path(__file__).resolve().parents[1]
# The run and deploy entry points (web, api, answerer, steward, mcp, ocr, ontop).
APPS = "packages/apps"
# The binary files a commit may hold: each one path (no folder, no pattern) and why it
# is binary (a web icon, a font).
BINARY_ALLOWED: dict[str, str] = {
    "docs/architecture/architecture.png": (
        "the architecture diagram's image, exported from knoria-architecture-dark.drawio"
    ),
    # The screenshots of the README and the docs site, taken from a local build of the web
    # app over made-up data.
    "docs/src/content/docs/assets/add-documents.png": (
        "a docs screenshot: the Add documents dialog"
    ),
    "docs/src/content/docs/assets/agent-turn.png": (
        "a docs screenshot: a conversation while an agent turn runs"
    ),
    "docs/src/content/docs/assets/analysis-progress.png": (
        "a docs screenshot: the Analysis tab of a source while an analysis runs"
    ),
    "docs/src/content/docs/assets/answer.png": (
        "a docs screenshot: an answer with how it was made"
    ),
    "docs/src/content/docs/assets/app-connections.png": (
        "a docs screenshot: the page that lists a person's app connections"
    ),
    "docs/src/content/docs/assets/before-connecting.png": (
        "a docs screenshot: the checklist before a database is connected"
    ),
    "docs/src/content/docs/assets/clarification.png": (
        "a docs screenshot: a question asked back with its choices"
    ),
    "docs/src/content/docs/assets/connect-source.png": (
        "a docs screenshot: the Connect data dialog"
    ),
    "docs/src/content/docs/assets/define-concept.png": (
        "a docs screenshot: the Define a concept window with a sentence laid out"
    ),
    "docs/src/content/docs/assets/documents.png": (
        "a docs screenshot: a document with its definitions and rules"
    ),
    "docs/src/content/docs/assets/evaluation.png": (
        "a docs screenshot: an evaluation run over the reference questions"
    ),
    "docs/src/content/docs/assets/knoria-ai-proposal.png": (
        "a docs screenshot: the Knoria AI panel with a proposal"
    ),
    "docs/src/content/docs/assets/knowledge-detail.png": (
        "a docs screenshot: the columns of a table grouped by role"
    ),
    "docs/src/content/docs/assets/knowledge-graph.png": (
        "a docs screenshot: the knowledge graph with a concept selected"
    ),
    "docs/src/content/docs/assets/knowledge-review.png": (
        "a docs screenshot: a candidate knowledge version under review"
    ),
    "docs/src/content/docs/assets/knowledge-version-list.png": (
        "a docs screenshot: the version list of the knowledge"
    ),
    "docs/src/content/docs/assets/knowledge-versions.png": (
        "a docs screenshot: the changes of an earlier knowledge version"
    ),
    "docs/src/content/docs/assets/landing.png": (
        "a docs screenshot: the landing a visitor sees before signing in"
    ),
    "docs/src/content/docs/assets/main-screen.png": (
        "a docs screenshot: a project page with a conversation"
    ),
    "docs/src/content/docs/assets/mcp-connections.png": (
        "a docs screenshot: the dialog that connects another app over MCP"
    ),
    "docs/src/content/docs/assets/overview-flow-en.png": (
        "a docs diagram: sources, the ontology and questions, in English"
    ),
    "docs/src/content/docs/assets/overview-flow-ja.png": (
        "a docs diagram: sources, the ontology and questions, in Japanese"
    ),
    "docs/src/content/docs/assets/overview-flow-ko.png": (
        "a docs diagram: sources, the ontology and questions, in Korean"
    ),
    "docs/src/content/docs/assets/projects.png": (
        "a docs screenshot: the project list after sign-in"
    ),
    "docs/src/content/docs/assets/registration-assistant.png": (
        "a docs screenshot: reference questions prepared from a file"
    ),
    "docs/src/content/docs/assets/scope-selection.png": (
        "a docs screenshot: the card that confirms what to query"
    ),
    "docs/src/content/docs/assets/search-content.png": (
        "a docs screenshot: a content search in a document collection"
    ),
}
_PACKED = (".gz", ".tgz", ".zip", ".bz2", ".xz", ".zst", ".7z", ".tar", ".jar", ".whl", ".pkl")


def staged() -> list[str]:
    out = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [p for p in out.splitlines() if p.endswith(".py")]


def _shared(root: Path) -> Path:
    """<git common dir>/knoria: every worktree's, never in git."""
    common = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return Path(common) / "knoria"


def identifier_list(root: Path = ROOT) -> Path:
    """<git common dir>/knoria/identifiers.txt: one identifier a line, `#` a comment."""
    return _shared(root) / "identifiers.txt"


def passed_runs(root: Path = ROOT) -> Path:
    """<git common dir>/knoria/test-cache: the passed runs every worktree reuses."""
    return _shared(root) / "test-cache"


NO_CACHE = "KNORIA_HOOK_NO_CACHE"
SKIP_TESTS = "KNORIA_HOOK_SKIP_TESTS"


def tests_skipped(tests: list[str], env: Mapping[str, str] = os.environ) -> str | None:
    """What the hook says when it is told to run none of the staged change's tests."""
    if env.get(SKIP_TESTS, "") in ("", "0"):
        return None
    return (
        f"precommit: {SKIP_TESTS} set: {len(tests)} test module(s) not run here; "
        "the full suites are owed on a remote worker before a push"
    )


def content_key(
    tests: list[str],
    root: Path = ROOT,
    env: Mapping[str, str] = os.environ,
    python: str = sys.version,
) -> str:
    """What a passed run of `tests` stands for: the modules, the interpreter, the
    settings a test reads (KNORIA_*, CI), and every file of the working tree git sees,
    tracked or not yet (uv.lock among them), as the tests read it, not as staged."""
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=root,
        capture_output=True,
        check=True,
    ).stdout.split(b"\0")
    digest = hashlib.sha256(f"python {python}\n".encode())
    for test in sorted(set(tests)):
        digest.update(f"test {test}\n".encode())
    for name in sorted(env):
        if (name.startswith("KNORIA_") and name != NO_CACHE) or name == "CI":
            digest.update(f"env {name}={env[name]}\n".encode())
    for raw in sorted(set(listed) - {b""}):
        file = root / os.fsdecode(raw)
        if file.is_symlink():
            data = b"link " + os.fsencode(os.readlink(file))
        elif file.is_file():
            data = file.read_bytes()
        else:
            data = b"absent"  # deleted from the working tree, or a folder (a submodule)
        digest.update(b"%d:%s:%d:" % (len(raw), raw, len(data)) + data)
    return digest.hexdigest()


def run_tests(
    tests: list[str],
    root: Path = ROOT,
    cache: Path | None = None,
    env: Mapping[str, str] = os.environ,
    run: Callable[..., Any] = subprocess.run,
) -> int:
    """pytest over `tests`, unless the same modules passed over this same content."""
    cache = passed_runs(root) if cache is None else cache
    key = content_key(tests, root, env)
    record = cache / f"{key}.json"
    if env.get(NO_CACHE, "") in ("", "0") and record.is_file():
        try:
            passed = json.loads(record.read_text(encoding="utf-8"))["passed_at"]
        except ValueError, KeyError, TypeError:
            passed = None
        if passed:
            print(f"precommit: reused: {len(tests)} module(s) passed for this content at {passed}")
            return 0
    print(f"precommit: {len(tests)} test module(s) of the staged change", flush=True)
    code = int(run(["uv", "run", "pytest", "-q", "-x", *tests], cwd=root).returncode)
    # Remembered only when it passed over what is still there: a file changed while the
    # tests ran was maybe not what they read.
    if code == 0 and content_key(tests, root, env) == key:
        cache.mkdir(parents=True, exist_ok=True)
        when = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        written = record.with_suffix(f".{os.getpid()}.tmp")
        written.write_text(json.dumps({"passed_at": when, "tests": sorted(tests)}), "utf-8")
        written.replace(record)
    return code


# A subresource integrity hash (a lockfile's sha512-<base64>): base64's + / = break its
# letters into what reads as words, and a listed name of three letters is found in them.
_INTEGRITY = re.compile(r"\bsha(?:1|256|384|512)-[A-Za-z0-9+/]+=*")


def _named(listed: Path) -> re.Pattern[str] | None:
    """An identifier of the list as a word, in any case; None with no list or no name."""
    if not listed.is_file():
        return None
    names = [
        n.strip()
        for n in listed.read_text(encoding="utf-8").splitlines()
        if n.strip() and not n.lstrip().startswith("#")
    ]
    if not names:
        return None
    return re.compile(
        r"(?<![A-Za-z0-9_])(" + "|".join(map(re.escape, names)) + r")(?![A-Za-z0-9_])",
        re.IGNORECASE,
    )


# An authoring tool's attribution: the history keeps none, so a tool's default trailer or
# footer is refused, not written.
_ATTRIBUTION = re.compile(
    r"^\s*(co-authored-by:.*(claude|anthropic)|.*generated with \[?claude code)", re.IGNORECASE
)


def attribution_problems(message: Path) -> list[str]:
    """The lines of a commit message (line numbers) that credit an authoring tool."""
    lines = message.read_text(encoding="utf-8", errors="replace").splitlines()
    return [
        f"line {i}"
        for i, text in enumerate(lines, 1)
        if not text.startswith("#") and _ATTRIBUTION.search(text)
    ]


def message_problems(listed: Path, message: Path) -> list[str]:
    """The lines of a commit message (line numbers) that name an identifier of the list:
    a message is kept in the history as a file is. Git's comment lines are not kept."""
    named = _named(listed)
    if named is None:
        return []
    lines = message.read_text(encoding="utf-8", errors="replace").splitlines()
    return [
        f"line {i}"
        for i, text in enumerate(lines, 1)
        if not text.startswith("#") and named.search(_INTEGRITY.sub("", text))
    ]


def identifier_problems(listed: Path, root: Path = ROOT) -> list[str]:
    """The staged lines (path:line) that name an identifier of the list, as a word."""
    named = _named(listed)
    if named is None:
        return []
    diff = subprocess.run(
        ["git", "diff", "--cached", "-U0", "--no-color", "--no-ext-diff", "--diff-filter=ACMR"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    found, path, line = [], "", 0
    for text in diff.splitlines():
        if text.startswith("+++ "):
            path = text.removeprefix("+++ b/")
        elif hunk := re.match(r"@@ -\S+ \+(\d+)", text):
            line = int(hunk.group(1))
        elif text.startswith("+"):
            if named.search(_INTEGRITY.sub("", text)):
                found.append(f"{path}:{line}")
            line += 1
    return found


class RangeUnresolved(ValueError):
    """A range whose ends are not in this clone: checked partly, it would read as passed."""


def range_problems(revisions: str, listed: Path, root: Path = ROOT) -> tuple[list[str], int]:
    """What the commit hooks refuse, in every commit of `revisions` (`before..after`), and
    how many commits were read: a message that credits an authoring tool or names a listed
    identifier (a merge's message too: merge-one writes them, a hand merge can carry one),
    and a line a non-merge commit adds that names one. A commit made past the hooks
    (--no-verify) is found here, by CI on the pushed range and by merge-one before it merges.
    Both ends must be in the clone (RangeUnresolved): a shallow one would check fewer."""

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, check=True
        ).stdout

    for end in [e for e in revisions.split("..") if e]:
        known = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"{end}^{{commit}}"],
            cwd=root,
            capture_output=True,
        )
        if known.returncode != 0:
            raise RangeUnresolved(f"{end} is not a commit of this clone")
    named = _named(listed)
    found = []
    commits = git("rev-list", "--parents", revisions).splitlines()
    for row in commits:
        commit, *parents = row.split()
        short = commit[:12]
        message = git("log", "-1", "--format=%B", commit).splitlines()
        for i, text in enumerate(message, 1):
            if text.startswith("#"):
                continue
            if _ATTRIBUTION.search(text):
                found.append(f"{short} message line {i}: credits an authoring tool")
            elif named and named.search(_INTEGRITY.sub("", text)):
                found.append(f"{short} message line {i}: names a listed identifier")
        if named is None or len(parents) > 1:
            continue  # a merge's lines are its parents' commits', read on their own
        diff = git("show", "--format=", "-U0", "--no-color", "--no-ext-diff", commit)
        path, line = "", 0
        for text in diff.splitlines():
            if text.startswith("+++ "):
                path = text.removeprefix("+++ b/")
            elif hunk := re.match(r"@@ -\S+ \+(\d+)", text):
                line = int(hunk.group(1))
            elif text.startswith("+"):
                if named.search(_INTEGRITY.sub("", text)):
                    found.append(f"{short} {path}:{line}: names a listed identifier")
                line += 1
    return found, len(commits)


def staged_files(root: Path = ROOT) -> list[str]:
    out = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return out.splitlines()


def staged_bytes(path: str, root: Path = ROOT) -> bytes:
    """The file as it is staged (the index), not as the working tree has it."""
    return subprocess.run(
        ["git", "show", f":{path}"], cwd=root, capture_output=True, check=True
    ).stdout


def binary_problems(
    paths: list[str],
    read: Callable[[str], bytes],
    allowed: Mapping[str, str] = BINARY_ALLOWED,
) -> list[str]:
    """A line for each staged binary file not in `allowed`: packed by its name, or a NUL
    byte in its first 8 KiB."""
    return [
        f"{p}: a binary file no scanner reads; keep it as text (or name it in BINARY_ALLOWED)"
        for p in paths
        if p not in allowed and (p.lower().endswith(_PACKED) or b"\0" in read(p)[:8192])
    ]


def tree_problems(root: Path = ROOT, allowed: Mapping[str, str] = BINARY_ALLOWED) -> list[str]:
    """binary_problems over every file the tree tracks (CI: what no one commit staged)."""
    tracked = subprocess.run(
        ["git", "ls-files", "-z"], cwd=root, capture_output=True, text=True, check=True
    ).stdout.split("\0")
    return binary_problems(
        [p for p in tracked if p and (root / p).is_file()],
        lambda p: (root / p).read_bytes()[:8192],
        allowed,
    )


def module_of(path: str) -> str | None:
    """packages/core/analysis/link.py -> core.analysis.link (a package that is its folder,
    its tests aside), and an app's (packages/apps/api/src/knoria_api/app.py ->
    knoria_api.app)"""
    found = re.match(
        r"packages/(?:apps/[^/]+/src/(.+)"
        r"|((?:core|application|adapters|mcp_contract)/(?!tests/).+))\.py$",
        path,
    )
    if not found:
        return None
    return (found.group(1) or found.group(2)).replace("/", ".").removesuffix(".__init__")


def tests_for(paths: list[str], root: Path = ROOT, *, transitive: bool = True) -> list[str]:
    """Changed tests and consumers of changed code, including shared test helpers.

    The mutation runner requests direct imports: its per-function reachability
    determines what each mutant executes. Commit checks include fixture consumers.
    """
    chosen = {p for p in paths if re.search(r"/tests/(.*/)?test_[^/]+\.py$", p)}
    modules = {m for m in (module_of(p) for p in paths) if m}
    files = sorted(
        {
            *root.glob("packages/*/tests/**/*.py"),
            *root.glob(f"{APPS}/*/tests/**/*.py"),
            *root.glob("scripts/tests/**/*.py"),
        }
    )

    def names(path: str) -> set[str]:
        parts = Path(path).with_suffix("").parts
        if "tests" not in parts:
            return set()
        local = parts[parts.index("tests") + 1 :]
        if local and local[-1] == "__init__":
            local = local[:-1]
        # Tests use both bare helper names (test_query) and package-relative imports.
        return {
            ".".join(local),
            ".".join(parts),
            ".".join(parts[1:]) if parts[0] == "packages" else "",
            parts[-1],
        } - {"", "__init__"}

    for path in paths:
        modules.update(names(path))
        if transitive and Path(path).name == "conftest.py":
            folder = root / Path(path).parent
            chosen.update(
                str(file.relative_to(root))
                for file in files
                if file.is_relative_to(folder) and file.name.startswith("test_")
            )
    if not modules:
        return sorted(chosen)
    pending: dict[str, set[str]] = {}
    for file in files:
        path = str(file.relative_to(root))
        dependencies: set[str] = set()
        tree = ast.parse(file.read_text(encoding="utf-8"), filename=path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                dependencies.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                parent = node.module or ""
                if parent:
                    dependencies.add(parent)
                dependencies.update(
                    f"{parent}.{alias.name}" if parent else alias.name for alias in node.names
                )
        pending[path] = dependencies

    if not transitive:
        return sorted(
            chosen
            | {
                path
                for path, dependencies in pending.items()
                if re.search(r"/tests/(.*/)?test_[^/]+\.py$", path)
                and any(
                    dependency == module or dependency.startswith(module + ".")
                    for dependency in dependencies
                    for module in modules
                )
            }
        )

    # A changed fixture can affect another fixture and then a test. Walk to a fixed
    # point; conservative bare-name matches are preferable to silently missing tests.
    affected = set(paths)
    while True:
        reached = {
            path
            for path, dependencies in pending.items()
            if path not in affected
            and any(
                dependency == module or dependency.startswith(module + ".")
                for dependency in dependencies
                for module in modules
            )
        }
        fixture_folders = [
            Path(path).parent for path in affected | reached if Path(path).name == "conftest.py"
        ]
        reached.update(
            path
            for path in pending
            if path not in affected
            and any(Path(path).is_relative_to(folder) for folder in fixture_folders)
        )
        if not reached:
            break
        affected.update(reached)
        for path in reached:
            modules.update(names(path))
    chosen.update(path for path in affected if re.search(r"/tests/(.*/)?test_[^/]+\.py$", path))
    return sorted(chosen)


# What the web app's API types are made from: the API's models and the core's they serve.
_API_TYPES_FROM = re.compile(
    r"^(packages/apps/api/src/|packages/(core|application|adapters)/(?!tests/)|scripts/api_types\.py$"
    r"|packages/apps/web/src/lib/api/)"
)


# What the mutation gate's tests are derived from: the core's tests, the selection itself.
_SELECTION_FROM = re.compile(
    r"^(packages/core/tests/.*\.py$|packages/setup\.cfg$|scripts/mutation_gate\.py$)"
)


def selection_due(paths: list[str]) -> bool:
    """Whether the staged change may make the mutation gate's tests other than derived."""
    return any(_SELECTION_FROM.match(p) for p in paths)


# The web's sources CI formats with prettier (`mise run lint`: prettier --check src).
WEB = f"{APPS}/web"
WEB_SRC = f"{WEB}/src/"
FORMATTED = frozenset({".ts", ".tsx", ".js", ".jsx", ".css", ".json", ".md", ".html"})


def prettier_problems(
    paths: list[str], run: Callable[..., Any] = subprocess.run, root: Path = ROOT
) -> list[str]:
    """The staged web sources prettier would write otherwise, a merge's too (what it
    stages is staged): CI's lint refuses them, so the commit does. None staged: no run."""
    web = [p.removeprefix(f"{WEB}/") for p in paths if p.startswith(WEB_SRC)]
    web = [p for p in web if Path(p).suffix in FORMATTED]
    if not web:
        return []
    out = run(
        ["pnpm", "--dir", WEB, "exec", "prettier", "--list-different", *web],
        cwd=root,
        capture_output=True,
        text=True,
    )
    if out.returncode == 0:
        return []
    listed = [f"{WEB}/{line.strip()}" for line in out.stdout.splitlines() if line.strip()]
    if listed:
        return listed
    # Prettier itself did not run (no node_modules here): refused, saying how to fix it.
    said = (out.stderr or "prettier did not run").strip()[:300]
    return [
        f"{said}; the web app's dependencies are not installed in this worktree; "
        "run: pnpm install --frozen-lockfile"
    ]


def api_types_due(paths: list[str]) -> bool:
    """A staged change the committed API types are made from: they are checked (no test
    module imports what the schema reads)."""
    return any(_API_TYPES_FROM.match(p) for p in paths)


def warning_for(changed: dict[str, str], folder: Path) -> str:
    """A warning naming the changed paths (path -> its requests' digest) no prompt A/B
    report measured those requests of; '' when there are none. The digest is the
    requests themselves: a report of them, from whichever commit or worktree, measured
    what is committed (a merge of the measured branch, the branch rewritten since)."""
    measured: set[tuple[str, str]] = set()
    for report in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            read = json.loads(report.read_text(encoding="utf-8"))
        except ValueError:
            continue
        # A run its cost ceiling stopped measured nothing (prompt_ab.partial).
        if isinstance(read, dict) and not read.get("partial"):
            measured.update((read.get("digests") or {}).items())
    missing = [p for p, d in changed.items() if (p, d) not in measured]
    if not missing:
        return ""
    return (
        f"WARNING: prompt changed ({', '.join(missing)}): run `mise run prompt-ab` before merging"
    )


def prompt_warning(paths: list[str], folder: Path, root: Path = ROOT) -> str:
    """Warn about changed measured requests and separately flag uncovered agent sources.
    Neither advisory calls a model or changes the commit's acceptance policy."""
    notes = [agent_coverage_advisory(paths)]
    if any(p.startswith(f"{CORE}/") and not p.startswith(f"{CORE}/tests/") for p in paths):
        notes.append(warning_for(staged_changes(root), folder))
    return "\n".join(note for note in notes if note)


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "--message":
        # The commit-msg hook: the message credits no authoring tool,
        if credited := attribution_problems(Path(argv[1])):
            print(f"precommit: the commit message credits an authoring tool: {', '.join(credited)}")
            print("precommit: leave out the Co-Authored-By trailer and the generated-with line")
            return 1
        # and names no identifier of the list either.
        listed = identifier_list()
        if named := message_problems(listed, Path(argv[1])):
            print(
                f"precommit: the commit message names an identifier of {listed}: {', '.join(named)}"
            )
            print("precommit: put a neutral name in its place (the list itself is never committed)")
            return 1
        return 0
    if len(argv) == 2 and argv[0] == "--range":
        # CI on a push, and merge-one before a merge: every commit of the range, as the
        # hooks would have read it (a commit made with --no-verify is refused here).
        listed = identifier_list()
        checks = (
            "credits and identifiers" if listed.is_file() else "credit only: no identifier list"
        )
        try:
            problems, read = range_problems(argv[1], listed)
        except RangeUnresolved as error:
            print(f"precommit --range {argv[1]}: cannot be checked whole: {error}")
            return 1
        print(
            "\n".join(problems) or f"precommit --range {argv[1]}: {read} commit(s) pass ({checks})"
        )
        if problems:
            print(f"precommit --range: {len(problems)} problem(s) in {read} commit(s) ({checks})")
        return 1 if problems else 0
    if argv == ["--tree"]:
        # CI: the checks a commit makes of what it stages, over every tracked file.
        problems = tree_problems()
        print("\n".join(problems) or "precommit --tree: no binary file")
        return 1 if problems else 0
    # Said every time: a hook a hooks path stopped reaching would be silent otherwise.
    print("precommit ran", flush=True)
    binaries = binary_problems(staged_files(), staged_bytes)
    if binaries:
        print("\n".join(binaries))
        return 1
    listed = identifier_list()
    if named := identifier_problems(listed):
        print(f"precommit: a line names an identifier of {listed}: {', '.join(named)}")
        print("precommit: put a neutral name in its place (the list itself is never committed)")
        return 1
    if unformatted := prettier_problems(staged_files()):
        print(f"precommit: prettier would write {', '.join(unformatted)}")
        print(f"precommit: run `pnpm --dir {WEB} exec prettier --write` on them")
        return 1
    paths = staged()
    if not paths:
        return 0
    warning = prompt_warning(paths, reports())
    if warning:
        print(warning)
    for command in (["ruff", "check", *paths], ["ruff", "format", "--check", *paths]):
        if subprocess.run(["uv", "run", *command], cwd=ROOT).returncode:
            return 1
    if api_types_due(paths):
        check = ["uv", "run", "python", "scripts/api_types.py", "--check"]
        if subprocess.run(check, cwd=ROOT).returncode:
            return 1
    if selection_due(paths):
        check = ["uv", "run", "python", "scripts/mutation_gate.py", "--check-selection"]
        if subprocess.run(check, cwd=ROOT).returncode:
            return 1
    tests = tests_for(paths)
    if not tests:
        return 0
    if said := tests_skipped(tests):
        print(said)
        return 0
    return run_tests(tests)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
