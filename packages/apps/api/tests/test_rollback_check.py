"""scripts/rollback_check.py: the question it stores is answered by the plan compiler on the
answer path (the only compiler since 2026-10-07), with its columns and notes, for the
release read back to read as stored."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[4] / "scripts"))
try:
    import mapping_format
    import rollback_check
finally:
    sys.path.pop(0)


def test_the_question_it_stores_is_answered_by_the_plan_with_its_columns():
    planned = rollback_check._plan_answered()
    assert planned.status == "answered" and planned.engine == "queryspec"
    assert planned.columns[0] == "국가" and planned.columns[-1] == "매출"


def test_the_other_tree_s_sources_are_found_in_each_layout(tmp_path):
    """A release from before the apps moved (packages/api/src), one after it
    (packages/apps/api/src) and one after core became its folder (packages/core, found from
    packages/) each put knoria_api and core on the path; the older core is read as `core`."""
    first, apps, flat = tmp_path / "first", tmp_path / "apps", tmp_path / "flat"
    for folder in ("packages/core/src/knoria_core", "packages/api/src", "packages/steward/src"):
        (first / folder).mkdir(parents=True)
    for folder in ("packages/core/src/knoria_core", "packages/apps/api/src"):
        (apps / folder).mkdir(parents=True)
    for folder in ("packages/core", "packages/apps/api/src", "packages/apps/web/src"):
        (flat / folder).mkdir(parents=True)
    (flat / "packages/core/__init__.py").write_text("")
    assert rollback_check.source_paths(first) == [
        str(first / f"packages/{name}/src") for name in ("api", "core", "steward")
    ]
    assert rollback_check.source_paths(apps) == [
        str(apps / "packages/apps/api/src"),
        str(apps / "packages/core/src"),
    ]
    found = rollback_check.source_paths(flat)
    assert str(flat / "packages") in found and str(flat / "packages/apps/api/src") in found
    assert rollback_check.old_core(first) and rollback_check.old_core(apps)
    assert not rollback_check.old_core(flat)


def test_the_mapping_form_is_read_in_either_layout_of_core(tmp_path):
    for name, rows in (("flat", mapping_format.ROWS), ("older", mapping_format.OLD_ROWS)):
        tree = tmp_path / name
        (tree / rows).parent.mkdir(parents=True)
        (tree / rows).write_text("MAPPING_FORMAT = 3\nREADS_MAPPING_FORMATS = (2, 3)\n")
        assert mapping_format.written(tree) == 3 and mapping_format.readable(tree) == (2, 3)
