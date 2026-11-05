"""Offline comparison uses identical private inputs and emits only anonymous evidence."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
try:
    import compile_impact
    import compile_impact_worker as worker
finally:
    sys.path.pop(0)


def table(name):
    return {
        "id": name,
        "key_columns": ["id"],
        "key_verified": True,
        "unique_sets": [],
        "temporal_partition_keys": [],
        "latest_partition": {},
    }


def join(name, child, parent, column="id", cardinality="1:1"):
    return {
        "id": name,
        "child_table": child,
        "parent_table": parent,
        "pairs": [[column, "id"]],
        "parent_conditions": [],
        "aligned_on": None,
        "cardinality": cardinality,
    }


def snapshot():
    return {
        "project_id": "private-project",
        "version": 1,
        "tables": [table("private.child"), table("private.parent")],
        "metrics": [],
        "joins": [
            join("origin", "private.child", "private.parent", "from_id", "N:1"),
            join("destination", "private.child", "private.parent", "to_id", "N:1"),
        ],
    }


def report():
    return {
        "project_id": "private-project",
        "knowledge_version": 1,
        "today": "2026-10-01",
        "cases": [
            {"question": "PRIVATE CUSTOMER QUESTION", "spec": {"change": change}}
            for change in (
                "ambiguous",
                "still_ambiguous",
                "refuse",
                "recover",
                "rewrite",
                "format",
                "stable",
            )
        ],
    }


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def git(repo, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        {
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.invalid",
        }
    )
    return subprocess.run(
        ["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def compiler_repo(tmp_path):
    repo = tmp_path / "repo"
    core = repo / "packages/core"
    for package in ("", "query", "knowledge"):
        directory = core / package
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "__init__.py").write_text("")
    (core / "knowledge/model.py").write_text(
        "from types import SimpleNamespace\n"
        "STORED = {}\n"
        "class KnowledgeSnapshot:\n"
        "    @classmethod\n"
        "    def model_validate(cls, value, context=None):\n"
        "        return SimpleNamespace(tables=[SimpleNamespace(**x) for x in value['tables']], "
        "joins=[SimpleNamespace(**x) for x in value['joins']], table_aliases={})\n"
    )
    (core / "query/spec.py").write_text(
        "from types import SimpleNamespace\n"
        "class QuerySpec:\n"
        "    @classmethod\n"
        "    def model_validate(cls, value, context=None):\n"
        "        return SimpleNamespace(**value)\n"
    )
    (core / "query/settle.py").write_text(
        "from types import SimpleNamespace\n"
        "def by_sense(snapshot, spec):\n"
        "    return SimpleNamespace(spec=spec, refused=False, read=())\n"
    )
    plan = core / "query/plan"
    plan.mkdir()
    (plan / "__init__.py").write_text(
        "from types import SimpleNamespace\n"
        "CURRENT = False\n"
        "class PlanRefusal(Exception):\n"
        "    def __init__(self, code):\n"
        "        self.code = code\n"
        "        self.params = {'start': 'private.child', 'goal': 'private.parent'}\n"
        "def compile_plan(snapshot, spec, today_is, question, sense_read):\n"
        "    assert today_is.isoformat() == '2026-10-01'\n"
        "    assert question == 'PRIVATE CUSTOMER QUESTION'\n"
        "    if spec.change == 'refuse' or (spec.change == 'recover' and not CURRENT):\n"
        "        raise PlanRefusal('example.refused')\n"
        "    if spec.change == 'still_ambiguous' or (spec.change == 'ambiguous' and CURRENT):\n"
        "        raise PlanRefusal('path.ambiguous')\n"
        "    sql = 'SELECT 1 AS n'\n"
        "    if spec.change == 'rewrite' and CURRENT: sql = 'SELECT 2 AS n'\n"
        "    if spec.change == 'format' and CURRENT: sql = 'select 1 as n'\n"
        "    return SimpleNamespace(sql=sql)\n"
    )
    (plan / "resolve_tables.py").write_text(
        "def candidate_paths(snapshot, start, goal):\n    return [('origin',), ('destination',)]\n"
    )
    (core / "query/join_choice.py").write_text(
        "from types import SimpleNamespace\n"
        "def offer(snapshot, spec, params):\n"
        "    option = lambda: SimpleNamespace(join_path=SimpleNamespace(field='dimensions.0'))\n"
        "    return SimpleNamespace(options=[option(), option()])\n"
    )
    git(repo, "init", "-q")
    git(repo, "add", ".")
    git(repo, "update-ref", "HEAD", git(repo, "commit-tree", git(repo, "write-tree"), "-m", "base"))
    code = plan / "__init__.py"
    code.write_text(code.read_text().replace("CURRENT = False", "CURRENT = True"))
    return repo


def test_head_and_worktree_are_isolated_and_transitions_are_anonymous(
    compiler_repo, tmp_path, capsys
):
    inputs = tmp_path / "evaluation"
    write(inputs / "PRIVATE_REPORT.json", report())
    write(inputs / "snapshot.json", snapshot())
    out = tmp_path / "result.json"
    full = tmp_path / "local" / "full.json"
    assert (
        compile_impact.main(
            [
                "--repo",
                str(compiler_repo),
                "--roots",
                str(inputs),
                "--base",
                "HEAD",
                "--full-out",
                str(full),
                "--summary-out",
                str(out),
            ]
        )
        == 0
    )
    result = json.loads(out.read_text())
    assert result["artifact_type"] == "compile-impact-summary"
    assert result["full_report"]["sha256"] == hashlib.sha256(full.read_bytes()).hexdigest()
    assert result["full_report"]["bytes"] == full.stat().st_size
    full_result = json.loads(full.read_text())
    assert full_result["artifact_type"] == "compile-impact-full"
    assert len(full_result["cases"]) == 7
    assert "cases" not in result and "excluded" not in result
    assert result["base_commit"] == git(compiler_repo, "rev-parse", "HEAD")
    assert result["base_fingerprint"] != result["current_fingerprint"]
    assert result["status_transitions"] == {
        "compiled->ambiguous": 1,
        "ambiguous->ambiguous": 1,
        "refused->refused": 1,
        "refused->compiled": 1,
        "compiled->compiled": 3,
    }
    assert result["behavior_transitions"] == {
        "compiled->clarification": 1,
        "clarification->clarification": 1,
        "refused->refused": 1,
        "refused->compiled": 1,
        "compiled->compiled": 3,
    }
    assert result["current_ambiguity_dispositions"] == {"clarification": 2}
    assert result["current_ambiguity_structural_causes"] == {"different_role_keys": 2}
    assert result["both_compiled_sql"] == {
        "identical": 1,
        "normalized_changed": 1,
        "formatting_only": 1,
    }
    shown = out.read_text() + capsys.readouterr().out
    for private in (
        "PRIVATE_REPORT",
        "PRIVATE CUSTOMER QUESTION",
        "private.child",
        "private-project",
        "SELECT",
    ):
        assert private not in shown


def test_source_freeze_and_fingerprint_ignore_caches_on_both_sides(compiler_repo, tmp_path):
    core = compiler_repo / "packages/core"
    first = compile_impact.freeze(compiler_repo, "HEAD", tmp_path / "first")
    cache_files = [
        ".mypy_cache/state.json",
        ".pytest_cache/v/cache/nodeids",
        ".hypothesis/examples/entry",
        ".ruff_cache/state",
        "query/.mypy_cache/nested.json",
        "__pycache__/module.pyc",
        "module.pyo",
        ".coverage",
        ".coverage.worker",
        ".DS_Store",
        "build/generated.py",
        "dist/output.json",
        "node_modules/dependency/index.js",
        ".venv/pyvenv.cfg",
    ]
    for name in cache_files:
        path = core / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("first cached state")
    second = compile_impact.freeze(compiler_repo, "HEAD", tmp_path / "second")
    assert second == first
    assert compile_impact.fingerprint(core) == first["current_fingerprint"]
    for name in cache_files:
        assert not (tmp_path / "second/current/packages/core" / name).exists()
        (core / name).write_text("different cached state")
    # Even accidentally committed caches must not change the base source fingerprint.
    git(compiler_repo, "add", *(f"packages/core/{name}" for name in cache_files))
    parent = git(compiler_repo, "rev-parse", "HEAD")
    commit = git(
        compiler_repo, "commit-tree", git(compiler_repo, "write-tree"), "-p", parent, "-m", "cache"
    )
    git(compiler_repo, "update-ref", "HEAD", commit)
    third = compile_impact.freeze(compiler_repo, "HEAD", tmp_path / "third")
    assert third["base_fingerprint"] == first["base_fingerprint"]
    assert third["current_fingerprint"] == first["current_fingerprint"]
    for name in cache_files:
        assert not (tmp_path / "third/base/packages/core" / name).exists()
    (core / "compiler-config.json").write_text('{"setting": 1}')
    assert compile_impact.fingerprint(core) != first["current_fingerprint"]


def test_inventory_deduplicates_exact_inputs_and_does_not_guess_a_snapshot(tmp_path):
    root = tmp_path / "evaluation"
    write(root / "one.json", report())
    write(root / "same.json", report())
    write(root / "snapshot.json", snapshot())
    manifest, counts, excluded = compile_impact.inventory([root, root])
    assert len(manifest["cases"]) == 7 and counts["duplicate_compile_inputs"] == 7
    assert not excluded
    altered = snapshot()
    altered["metrics"] = [{"id": "different"}]
    write(root / "other-snapshot.json", altered)
    manifest, counts, excluded = compile_impact.inventory([root])
    assert not manifest["cases"]
    assert counts["excluded_occurrences_conflicting_snapshot"] == 14
    assert len(excluded) == 7
    assert {row["excluded"] for row in excluded} == {"conflicting_snapshot"}


def test_inventory_counts_missing_snapshots_and_dates(tmp_path):
    root = tmp_path / "evaluation"
    value = report()
    write(root / "report.json", value)
    manifest, counts, excluded = compile_impact.inventory([root])
    assert not manifest["cases"] and len(excluded) == 7
    assert counts["missing_snapshot_keys"] == 1
    write(root / "snapshot.json", snapshot())
    value.pop("today")
    write(root / "report.json", value)
    manifest, counts, excluded = compile_impact.inventory([root])
    assert not manifest["cases"]
    assert {row["excluded"] for row in excluded} == {"missing_or_invalid_day"}


def test_key_path_classification_requires_verified_composed_key_mappings():
    tables = [SimpleNamespace(**table(name)) for name in ("a", "b", "c", "d")]
    joins = [
        SimpleNamespace(**join(name, left, right))
        for name, left, right in (
            ("ab", "a", "b"),
            ("bd", "b", "d"),
            ("ac", "a", "c"),
            ("cd", "c", "d"),
        )
    ]
    known = SimpleNamespace(tables=tables, joins=joins)
    paths = [["ab", "bd"], ["ac", "cd"]]
    assert worker.ambiguity_cause(known, paths) == "equivalent_key_path_candidate"
    tables[1].key_verified = False
    assert worker.ambiguity_cause(known, paths) == "unknown"


def test_network_calls_are_refused_without_exposing_destinations():
    with pytest.raises(RuntimeError, match="network is disabled"):
        worker.block_network(("private.example", 443))


def test_failure_diagnostic_names_code_location_without_private_values():
    try:
        compile_impact.compare([{"case_hash": "PRIVATE CUSTOMER CASE", "status": "compiled"}], [])
    except ValueError as error:
        diagnostic = compile_impact.failure_location(error)
    assert diagnostic.startswith("ValueError at compare:")
    assert "PRIVATE" not in diagnostic
    assert "compiler results" not in diagnostic  # Exception text stays private.


@pytest.mark.parametrize(
    ("count", "fields", "expected"),
    [
        (1, 1, "refusal"),
        (2, 1, "clarification"),
        (8, 1, "clarification"),
        (9, 1, "refusal"),
        (2, 2, "refusal"),
    ],
)
def test_clarification_requires_a_bounded_offer_for_one_reference(
    count, fields, expected, monkeypatch
):
    known = SimpleNamespace(
        tables=[SimpleNamespace(**value) for value in snapshot()["tables"]],
        joins=[SimpleNamespace(**value) for value in snapshot()["joins"]],
    )
    options = [
        SimpleNamespace(join_path=SimpleNamespace(field=f"dimensions.{index % fields}"))
        for index in range(count)
    ]
    choice = SimpleNamespace(offer=lambda *args: SimpleNamespace(options=options))
    resolver = SimpleNamespace(candidate_paths=lambda *args: [["origin"], ["destination"]])
    monkeypatch.setattr(
        worker.importlib,
        "import_module",
        lambda name: choice if name.endswith("join_choice") else resolver,
    )
    result = worker.ambiguity(known, object(), {"start": "private.child", "goal": "private.parent"})
    assert result["disposition"] == expected
