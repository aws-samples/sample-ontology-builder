"""What the plan says, as approved against each synthetic spec and world: refusal
codes and values, every note's code and values and words, the explain tree and its words.
No rows or knowledge from a customer are read. The initial review is beside the corpus.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query import plan
from knoria_core.query.spec import PlanSpec

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE / "golden"))
from approval import outcome  # noqa: E402

CORPUS = json.loads((HERE / "golden" / "approval.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CORPUS["cases"], ids=lambda c: c["id"])
def test_the_plan_says_the_approved_codes_values_and_words(case):
    # Each call starts from its own world, even when several cases share its stored data.
    snapshot = KnowledgeSnapshot.model_validate(CORPUS["snapshots"][case["snapshot"]])
    spec = PlanSpec.model_validate(case["spec"])
    got = outcome(snapshot, spec, case["options"], plan.compile_plan)
    assert got == case["expect"]


def test_new_expectations_are_written_only_when_asked(tmp_path):
    # One refusal's words changed, its code and values left as before: not approved.
    case = next(c for c in CORPUS["cases"] if "refusal" in c["expect"])
    small = {
        "snapshots": {case["snapshot"]: CORPUS["snapshots"][case["snapshot"]]},
        "cases": [case],
    }
    original = json.dumps(small, ensure_ascii=False, indent=1) + "\n"
    changed = json.loads(original)
    changed["cases"][0]["expect"]["refusal"]["text"] = "not reviewed"
    path = tmp_path / "approval.json"
    before = json.dumps(changed, ensure_ascii=False)
    path.write_text(before)
    build = [sys.executable, str(HERE / "golden" / "approval.py"), str(path)]
    checked = subprocess.run(build, capture_output=True, text=True, check=False)
    assert checked.returncode == 1 and "not written" in checked.stdout
    assert path.read_text() == before
    output = tmp_path / "not-approved.json"
    refused = subprocess.run([*build, "--output", str(output)], capture_output=True, text=True)
    assert refused.returncode == 2 and not output.exists()
    written = subprocess.run([*build, "--write"], capture_output=True, text=True, check=False)
    assert written.returncode == 0, written.stdout + written.stderr
    assert path.read_text() == original


def test_a_plan_bug_is_never_recorded_as_a_refusal():
    case = CORPUS["cases"][0]
    snapshot = KnowledgeSnapshot.model_validate(CORPUS["snapshots"][case["snapshot"]])
    spec = PlanSpec.model_validate(case["spec"])

    def broken(*args, **kwargs):
        raise plan.PlanBug("bug.unconsumed", fields="example")

    with pytest.raises(plan.PlanBug, match="example"):
        outcome(snapshot, spec, case["options"], broken)


def test_mutations_try_approval_first_without_dropping_or_reordering_other_tests(
    request, monkeypatch
):
    from types import SimpleNamespace

    plugin = next(
        p
        for p in request.config.pluginmanager.get_plugins()
        if getattr(p, "__file__", None) == str(HERE / "conftest.py")
    )
    a, approval, b = [
        SimpleNamespace(path=HERE / name)
        for name in (
            "test_plan_compile.py",
            "test_plan_approval.py",
            "test_query_semantics.py",
        )
    ]
    items = [a, approval, b]
    monkeypatch.delenv("MUTANT_UNDER_TEST", raising=False)
    plugin.pytest_collection_modifyitems(items)
    assert items == [a, approval, b]
    monkeypatch.setenv("MUTANT_UNDER_TEST", "stats")
    plugin.pytest_collection_modifyitems(items)
    assert items == [approval, a, b]
