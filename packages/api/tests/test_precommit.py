"""The commit hook's warning that a prompt changed with no prompt A/B run over it."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
try:
    import precommit
finally:
    sys.path.pop(0)

DIRECT = "packages/core/src/knoria_core/query/direct.py"
SPEC = "packages/core/src/knoria_core/query/spec.py"


def _report(folder: Path, head: str, compared: list[str], files: dict | None = None) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"20260928T000000Z-{head[:12]}-{'-'.join(compared)}.json"
    found = {"head": head, "compared": compared, "files": files or {}}
    path.write_text(json.dumps(found), encoding="utf-8")


def test_a_staged_prompt_module_with_no_report_warns(tmp_path):
    said = precommit.prompt_warning([DIRECT, "scripts/x.py"], tmp_path / "none", {"h1", "h0"})
    assert said.startswith("WARNING")
    assert "prompt changed" in said and "mise run prompt-ab" in said and "direct" in said


def test_a_report_for_head_or_its_parent_comparing_the_path_silences_the_warning(tmp_path):
    _report(tmp_path, "h0", ["direct", "intent"])
    assert precommit.prompt_warning([DIRECT, SPEC], tmp_path, {"h1", "h0"}) == ""


def test_a_report_of_an_older_commit_or_of_other_paths_does_not(tmp_path):
    _report(tmp_path, "older", ["direct"])
    _report(tmp_path, "h1", ["intent"])
    said = precommit.prompt_warning([DIRECT, SPEC], tmp_path, {"h1", "h0"})
    assert "prompt changed (direct)" in said


def test_no_prompt_module_staged_says_nothing(tmp_path):
    assert (
        precommit.prompt_warning(["scripts/x.py", "packages/core/src/a.py"], tmp_path, set()) == ""
    )


def test_an_unreadable_report_is_passed_over(tmp_path):
    tmp_path.mkdir(exist_ok=True)
    (tmp_path / "broken.json").write_text("{", encoding="utf-8")
    _report(tmp_path, "h1", ["direct"])
    assert precommit.prompt_warning([DIRECT], tmp_path, {"h1"}) == ""


def test_a_report_over_other_content_of_the_staged_file_does_not_silence_the_warning(tmp_path):
    _report(tmp_path, "h1", ["direct"], {DIRECT: "blob-before"})
    assert "direct" in precommit.prompt_warning([DIRECT], tmp_path, {"h1"}, {DIRECT: "blob-after"})
    assert precommit.prompt_warning([DIRECT], tmp_path, {"h1"}, {DIRECT: "blob-before"}) == ""
