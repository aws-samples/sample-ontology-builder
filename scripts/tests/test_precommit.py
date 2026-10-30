"""The commit hook's warning that what an answer path sends the model changed with no
prompt A/B run over it."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    import precommit
finally:
    sys.path.pop(0)

ROOT = Path(__file__).parents[2]
CORE = "packages/core"
SQL = f"{CORE}/knowledge/sql.py"
# A change to the SQL a metric is shown as: none of the answer paths' own modules, yet
# the direct path's catalog holds each metric's SQL.
RESHAPED = """

_metric_sql = metric_sql


def metric_sql(snapshot, metric):
    return _metric_sql(snapshot, metric) + " LIMIT 1"
"""


def _report(folder: Path, head: str, digests: dict[str, str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"20260928T000000Z-{head[:12]}-{len(list(folder.iterdir()))}.json"
    path.write_text(json.dumps({"head": head, "digests": digests}), encoding="utf-8")


def test_a_changed_request_with_no_report_warns(tmp_path):
    said = precommit.warning_for({"direct": "d1"}, tmp_path / "none")
    assert said.startswith("WARNING")
    assert "prompt changed (direct)" in said and "mise run prompt-ab" in said


def test_a_report_that_measured_the_same_requests_silences_it_from_whichever_commit(tmp_path):
    # The branch's commit, measured, then merged or rewritten: the requests are the same.
    _report(tmp_path, "branch", {"direct": "d1", "intent": "i1"})
    assert precommit.warning_for({"direct": "d1", "intent": "i1"}, tmp_path) == ""


def test_a_report_of_other_requests_does_not(tmp_path):
    _report(tmp_path, "h1", {"direct": "d0", "intent": "i1"})
    said = precommit.warning_for({"direct": "d1", "intent": "i1"}, tmp_path)
    assert "prompt changed (direct)" in said and "intent" not in said


def test_the_reports_are_ones_every_worktree_shares_and_git_never_holds():
    common = Path(_git(ROOT, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    assert precommit.reports(ROOT) == common / "knoria" / "prompt-ab"


def test_a_partial_report_a_ceiling_stopped_does_not_silence_it(tmp_path):
    tmp_path.mkdir(exist_ok=True)
    stopped = {"head": "h1", "digests": {"direct": "d1"}, "partial": True}
    (tmp_path / "stopped.json").write_text(json.dumps(stopped), encoding="utf-8")
    assert "prompt changed (direct)" in precommit.warning_for({"direct": "d1"}, tmp_path)


def test_no_changed_request_says_nothing(tmp_path):
    assert precommit.warning_for({}, tmp_path) == ""


def test_an_unreadable_report_is_passed_over(tmp_path):
    tmp_path.mkdir(exist_ok=True)
    (tmp_path / "broken.json").write_text("{", encoding="utf-8")
    _report(tmp_path, "h1", {"direct": "d1"})
    assert precommit.warning_for({"direct": "d1"}, tmp_path) == ""


def test_a_staged_change_outside_the_core_package_asks_nothing(tmp_path):
    assert precommit.prompt_warning(["scripts/x.py"], tmp_path, tmp_path) == ""


@pytest.fixture(autouse=True)
def _no_git_of_the_commit(monkeypatch):
    """Run inside the commit hook, git's environment (GIT_DIR, GIT_INDEX_FILE) names the
    repository being committed: a temporary repository's git would write to that one.
    Every git these tests start, their own and the hook's comparison, sees none of it."""
    for name in [n for n in os.environ if n.startswith("GIT_")]:
        monkeypatch.delenv(name)


def _git(root: Path, *args: str) -> str:
    identity = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t"}
    clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env = clean | identity | {"GIT_COMMITTER_EMAIL": "t@t"}
    done = subprocess.run(
        ["git", *args], cwd=root, env=env, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def _repo(tmp_path: Path) -> Path:
    """A repository holding this tree's core package at HEAD (a commit made with plumbing,
    so no hook runs), for a change to be staged over it."""
    root = tmp_path / "repo"
    shutil.copytree(
        ROOT / CORE,
        root / CORE,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "tests", "mutants"),
    )
    _git(root, "init", "-q")
    # Nothing is written before git is known to be this repository's own.
    assert Path(_git(root, "rev-parse", "--absolute-git-dir")) == (root / ".git").resolve()
    _git(root, "add", "-A")
    _git(root, "update-ref", "HEAD", _git(root, "commit-tree", _git(root, "write-tree"), "-m", "b"))
    return root


def _staged(root: Path, added: str) -> None:
    path = root / SQL
    path.write_text(path.read_text(encoding="utf-8") + added, encoding="utf-8")
    _git(root, "add", SQL)


def test_a_staged_change_outside_the_prompt_modules_that_reshapes_the_direct_catalog_warns(
    tmp_path,
):
    root = _repo(tmp_path)
    _staged(root, RESHAPED)
    said = precommit.prompt_warning([SQL], tmp_path / "none", root)
    assert "prompt changed (direct)" in said


def test_a_staged_change_that_alters_no_request_says_nothing(tmp_path):
    root = _repo(tmp_path)
    _staged(root, "\n# A comment changes no request.\n")
    assert precommit.prompt_warning([SQL], tmp_path / "none", root) == ""


def _bare(tmp_path: Path) -> Path:
    root = tmp_path / "bare"
    root.mkdir()
    _git(root, "init", "-q")
    assert Path(_git(root, "rev-parse", "--absolute-git-dir")) == (root / ".git").resolve()
    return root


def test_a_staged_line_naming_a_listed_identifier_is_refused_by_where_it_is(tmp_path):
    root = _bare(tmp_path)
    listed = tmp_path / "identifiers.txt"
    listed.write_text("# local only\nacme_dw\n고객사\n", encoding="utf-8")
    (root / "notes.md").write_text("kept\nthe acme_dw tables\n고객사는 둘\n", encoding="utf-8")
    (root / "fine.py").write_text("my_acme_dw_x = 1  # a longer word is another word\n")
    _git(root, "add", "-A")

    said = precommit.identifier_problems(listed, root)

    assert said == ["notes.md:2", "notes.md:3"]
    assert "acme" not in " ".join(said)  # where, never what


def test_an_integrity_hash_is_no_word_but_a_name_beside_it_still_is(tmp_path):
    """A lockfile's integrity hashes are base64, whose + / and = the guard reads as word
    breaks: letters of a hash are not a name (pnpm-lock.yaml, 2026-09-30)."""
    root = _bare(tmp_path)
    listed = tmp_path / "identifiers.txt"
    listed.write_text("abc\n", encoding="utf-8")
    (root / "pnpm-lock.yaml").write_text(
        "    resolution: {integrity: sha512-Qx+abc/Zy9=}\n"
        "    resolution: {integrity: sha256-abc+q/w==, name: abc}\n",
        encoding="utf-8",
    )
    _git(root, "add", "-A")

    assert precommit.identifier_problems(listed, root) == ["pnpm-lock.yaml:2"]


def test_a_commit_message_naming_a_listed_identifier_is_refused_by_its_line(tmp_path):
    """History keeps a message as it keeps a file: the commit-msg hook holds a message to
    the same list, in any case, by line alone; git's comment lines are not kept."""
    listed = tmp_path / "identifiers.txt"
    listed.write_text("acme_dw\n고객사\n", encoding="utf-8")
    message = tmp_path / "COMMIT_EDITMSG"
    message.write_text(
        "fix: the reads\n\nfrom ACME_DW\nas 고객사는 asked\nmy_acme_dw_x stays\n# acme_dw\n",
        encoding="utf-8",
    )
    said = precommit.message_problems(listed, message)
    assert said == ["line 3", "line 4"]
    assert precommit.main(["--message", str(message)]) in (0, 1)  # reads the shared list
    message.write_text("fix: the reads\n", encoding="utf-8")
    assert precommit.message_problems(listed, message) == []
    assert precommit.message_problems(tmp_path / "absent.txt", message) == []


def test_the_hooks_task_installs_the_message_hook_beside_the_commit_hook():
    hooks = (ROOT / "mise.toml").read_text(encoding="utf-8")
    assert "hooks/commit-msg" in hooks and 'precommit.py --message "$1"' in hooks


def test_with_no_identifier_list_nothing_is_checked(tmp_path):
    root = _bare(tmp_path)
    (root / "notes.md").write_text("acme_dw\n", encoding="utf-8")
    _git(root, "add", "-A")
    assert precommit.identifier_problems(tmp_path / "absent.txt", root) == []


def test_the_identifier_list_is_one_every_worktree_shares_and_git_never_holds():
    listed = precommit.identifier_list(ROOT)
    common = Path(_git(ROOT, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    assert listed.parent.parent == common


def test_a_staged_binary_is_refused_unless_it_is_listed():
    read = {
        "packages/core/tests/golden/corpus.json.gz": b"\x1f\x8b\x08\x00",
        "docs/diagram.bin": b"PNG\x00\x01",
        "packages/core/tests/golden/corpus.jsonl": b'{"sql": "SELECT 1"}\n',
        "docs/archive.zip": b"PK text only",
    }.__getitem__
    problems = precommit.binary_problems(list(read.__self__), read)
    assert [p.split(":")[0] for p in problems] == [
        "packages/core/tests/golden/corpus.json.gz",
        "docs/diagram.bin",
        "docs/archive.zip",
    ]
    allowed = precommit.binary_problems(
        ["docs/diagram.bin"], read, allowed={"docs/diagram.bin": "the diagram's image"}
    )
    assert allowed == []


def test_every_allowed_binary_is_one_path_with_why():
    for path, why in precommit.BINARY_ALLOWED.items():
        assert why.strip() and not path.endswith("/") and not set("*?[") & set(path)


def test_the_whole_tree_is_checked_for_binaries_as_ci_runs_it(tmp_path):
    root = tmp_path / "tree"
    root.mkdir()
    _git(root, "init", "-q")
    (root / "fixture.jsonl").write_text('{"a": 1}\n', encoding="utf-8")
    (root / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00")
    _git(root, "add", "fixture.jsonl", "icon.png")
    assert [p.split(":")[0] for p in precommit.tree_problems(root)] == ["icon.png"]
    assert precommit.tree_problems(root, allowed={"icon.png": "the tab icon"}) == []


def test_a_commit_message_crediting_an_authoring_tool_is_refused_by_its_line(tmp_path):
    message = tmp_path / "COMMIT_EDITMSG"
    message.write_text(
        "fix: a thing\n\nwhy it changed\n\nCo-Authored-By: Claude Opus <noreply@anthropic.com>\n"
        "🤖 Generated with [Claude Code](https://claude.com/claude-code)\n"
        "co-authored-by: CLAUDE <x@example.com>\n"
        "# Co-Authored-By: Claude (a git comment line, never kept)\n",
        encoding="utf-8",
    )
    assert precommit.attribution_problems(message) == ["line 5", "line 6", "line 7"]
    assert precommit.main(["--message", str(message)]) == 1


def test_a_commit_message_with_no_credit_line_passes_the_credit_check(tmp_path):
    message = tmp_path / "COMMIT_EDITMSG"
    message.write_text(
        "fix: a thing\n\nCo-Authored-By: A Person <person@example.com>\nclaude is a word here\n",
        encoding="utf-8",
    )
    assert precommit.attribution_problems(message) == []


def _scratch_repo(tmp_path):
    """A throwaway repository (never the shared one): two commits, the second made past
    the hooks with a credit trailer and a listed name in a file."""
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    git("config", "core.hooksPath", "/dev/null")
    (repo / "a.txt").write_text("one\n")
    git("add", "a.txt")
    git("commit", "-q", "-m", "first")
    (repo / "a.txt").write_text("one\nacmeco here\n")
    git("add", "a.txt")
    git(
        "commit",
        "-q",
        "--no-verify",
        "-m",
        "second\n\nCo-Authored-By: Claude <noreply@anthropic.com>",
    )
    listed = tmp_path / "identifiers.txt"
    listed.write_text("acmeco\n")
    return repo, listed


def test_a_range_finds_a_commit_made_past_the_hooks(tmp_path):
    repo, listed = _scratch_repo(tmp_path)
    found, read = precommit.range_problems("HEAD~1..HEAD", listed, root=repo)
    assert read == 1
    assert any("credits an authoring tool" in f for f in found)
    assert any("a.txt:2: names a listed identifier" in f for f in found)
    # The first commit alone is clean; with no list, only the credit is checked.
    assert precommit.range_problems("HEAD~1", listed, root=repo) == ([], 1)
    found, _ = precommit.range_problems("HEAD~1..HEAD", tmp_path / "none.txt", root=repo)
    assert len(found) == 1 and "credits" in found[0]


def test_a_merge_s_message_is_read_and_a_range_not_in_the_clone_is_an_error(tmp_path):
    repo, listed = _scratch_repo(tmp_path)

    def git(*args):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    git("checkout", "-q", "-b", "side", "HEAD~1")
    (repo / "b.txt").write_text("b\n")
    git("add", "b.txt")
    git("commit", "-q", "-m", "side")
    git("checkout", "-q", "-")
    git(
        "merge",
        "-q",
        "--no-ff",
        "side",
        "-m",
        "Merge side\n\nCo-Authored-By: Claude <x@anthropic.com>",
    )
    found, read = precommit.range_problems("HEAD~1..HEAD", listed, root=repo)
    assert read == 2 and any("credits an authoring tool" in f for f in found)
    with pytest.raises(precommit.RangeUnresolved):
        precommit.range_problems("0" * 40 + "..HEAD", listed, root=repo)


def test_a_change_to_what_the_api_types_are_made_from_has_them_checked():
    """No test module imports the models the schema reads: a QuerySpec field reached main
    with stale web types (2026-10-03)."""
    assert precommit.api_types_due(["packages/core/query/spec.py"])
    assert precommit.api_types_due(["packages/apps/api/src/knoria_api/app.py"])
    assert precommit.api_types_due(["packages/apps/web/src/lib/api/schema.gen.ts"])
    assert precommit.api_types_due(["scripts/api_types.py"])
    assert not precommit.api_types_due(["packages/apps/web/src/pages/Home.tsx", "docs/BRIEF.md"])


class Ran:
    """subprocess.run as prettier answers: the files it would write, listed."""

    def __init__(self, listed: str = "", code: int = 0):
        self.calls: list[list[str]] = []
        self.listed, self.code, self.err = listed, code, ""

    def __call__(self, command, **_):
        self.calls.append(command)
        return subprocess.CompletedProcess(command, self.code, self.listed, self.err)


def test_a_staged_web_source_prettier_would_write_is_refused():
    ran = Ran("src/i18n/locales/ko/notes.ts\n", code=1)
    staged = [
        "packages/apps/web/src/i18n/locales/ko/notes.ts",
        "packages/apps/web/src/app.tsx",
        "a.py",
    ]
    assert precommit.prettier_problems(staged, run=ran) == [
        "packages/apps/web/src/i18n/locales/ko/notes.ts"
    ]
    # Run as CI's lint is, over the web's sources only (paths from packages/apps/web).
    assert ran.calls == [
        [
            "pnpm", "--dir", "packages/apps/web", "exec", "prettier", "--list-different",
            "src/i18n/locales/ko/notes.ts", "src/app.tsx",
        ]
    ]  # fmt: skip
    assert precommit.prettier_problems(staged, run=Ran()) == []


def test_prettier_that_cannot_run_refuses_and_says_how_to_install_it():
    ran = Ran(code=1)
    ran.err = 'ERR_PNPM_RECURSIVE_EXEC_FIRST_FAIL  Command "prettier" not found'
    [said] = precommit.prettier_problems(["packages/apps/web/src/app.tsx"], run=ran)
    assert 'Command "prettier" not found' in said
    assert "the web app's dependencies are not installed in this worktree" in said
    assert said.endswith("run: pnpm install --frozen-lockfile")


def test_no_staged_web_source_runs_no_prettier():
    ran = Ran()
    staged = [
        "scripts/precommit.py",
        "packages/apps/web/package.json",
        "packages/apps/web/e2e/a.spec.ts",
    ]
    assert precommit.prettier_problems(staged, run=ran) == [] and ran.calls == []


@pytest.mark.skipif(shutil.which("pnpm") is None, reason="the web's tools are not installed")
def test_prettier_itself_lists_a_mis_formatted_web_source(tmp_path):
    web = ROOT / "packages" / "apps" / "web"
    if not (web / "node_modules").exists():
        pytest.skip("the web's dependencies are not installed in this worktree")
    bad = web / "src" / "zz_precommit_probe.ts"
    bad.write_text("export const  a = {b:1}\n", encoding="utf-8")
    try:
        found = precommit.prettier_problems(["packages/apps/web/src/zz_precommit_probe.ts"])
    finally:
        bad.unlink()
    assert found == ["packages/apps/web/src/zz_precommit_probe.ts"]


def test_agent_only_change_is_flagged_when_all_core_requests_are_unchanged(tmp_path):
    import prompt_ab

    root = _repo(tmp_path)
    source = "packages/adapters/models/agent_streaming.py"
    path = root / source
    path.parent.mkdir(parents=True)
    path.write_text("# changed streaming request policy\n")
    _git(root, "add", source)
    candidate = _git(root, "write-tree")
    assert prompt_ab.detect("HEAD", candidate, root) == {}
    assert prompt_ab.agent_source_changes("HEAD", candidate, root) == [source]
    said = precommit.prompt_warning([source], tmp_path / "none", root)
    assert "outside the measured prompt-ab paths" in said
    assert source in said and "separate measurement" in said


def test_measured_core_report_cannot_silence_unmeasured_agent_advisory(tmp_path, monkeypatch):
    source = "packages/application/questions/agent_loop.py"
    _report(tmp_path, "head", {"direct": "same"})
    monkeypatch.setattr(precommit, "staged_changes", lambda _root: {"direct": "same"})
    said = precommit.prompt_warning([SQL, source], tmp_path)
    assert "ADVISORY" in said and source in said
    assert "WARNING: prompt changed" not in said
