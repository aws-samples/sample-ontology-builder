"""A changed helper or product module reaches all of its test consumers."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
from precommit import tests_for as select_tests


def write(root, path, text):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)
    return path


def test_product_changes_follow_transitive_test_imports(tmp_path):
    helper = write(
        tmp_path,
        "packages/core/tests/fixtures/catalog.py",
        "from core.query.spec import QuerySpec\n",
    )
    shared = write(
        tmp_path,
        "packages/core/tests/test_shared.py",
        "from fixtures.catalog import QuerySpec\n",
    )
    consumer = write(
        tmp_path,
        "packages/core/tests/test_consumer.py",
        "from test_shared import QuerySpec\n",
    )
    write(tmp_path, "packages/core/tests/test_unrelated.py", "import json\n")
    assert select_tests(["packages/core/query/spec.py"], tmp_path) == [consumer, shared]
    assert select_tests([helper], tmp_path) == [consumer, shared]


def test_changed_test_is_followed_through_relative_imports_and_cycles(tmp_path):
    first = write(
        tmp_path, "packages/application/tests/test_first.py", "from .test_second import factory\n"
    )
    second = write(
        tmp_path, "packages/application/tests/test_second.py", "from .test_first import factory\n"
    )
    assert select_tests([first], tmp_path) == [first, second]


def test_multiline_product_import_and_app_tests_are_selected(tmp_path):
    selected = write(
        tmp_path,
        "packages/apps/api/tests/test_endpoint.py",
        "from core.query import (\n    spec as query_spec,\n)\n",
    )
    assert select_tests(["packages/core/query/spec.py"], tmp_path) == [selected]
    assert select_tests(["docs/operations/runbook.md"], tmp_path) == []


def test_fully_qualified_test_imports_are_followed(tmp_path):
    helper = write(tmp_path, "packages/adapters/tests/test_streaming.py", "factory = object()\n")
    consumer = write(
        tmp_path,
        "packages/apps/answerer/tests/test_history.py",
        "from packages.adapters.tests.test_streaming import factory\n",
    )
    assert select_tests([helper], tmp_path) == [helper, consumer]


def test_conftest_selects_its_descendants_only(tmp_path):
    child = write(tmp_path, "packages/core/tests/oracle/test_case.py", "pass\n")
    sibling = write(tmp_path, "packages/core/tests/test_other.py", "pass\n")
    assert select_tests(["packages/core/tests/oracle/conftest.py"], tmp_path) == [child]
    assert select_tests(["conftest.py"], tmp_path) == [child, sibling]


def test_product_change_reaches_implicit_fixture_consumers(tmp_path):
    write(
        tmp_path,
        "packages/apps/api/tests/conftest.py",
        "from knoria_api.auth import principal\n",
    )
    selected = write(tmp_path, "packages/apps/api/tests/test_projects.py", "pass\n")
    write(tmp_path, "packages/core/tests/test_unrelated.py", "pass\n")
    assert select_tests(["packages/apps/api/src/knoria_api/auth.py"], tmp_path) == [selected]


def test_mutation_selection_keeps_direct_plan_tests_separate_from_commit_fixture_checks(tmp_path):
    write(tmp_path, "packages/core/tests/conftest.py", "from core.query.plan import compile_plan\n")
    direct = write(
        tmp_path, "packages/core/tests/test_plan.py", "from core.query.plan import compile_plan\n"
    )
    unrelated = write(tmp_path, "packages/core/tests/test_other.py", "pass\n")
    plan = ["packages/core/query/plan/__init__.py"]
    assert select_tests(plan, tmp_path) == [unrelated, direct]
    assert select_tests(plan, tmp_path, transitive=False) == [direct]
