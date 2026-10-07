"""Every query the compiler makes in these tests is checked for what no one test asks:
that no two relations share a name where one can see the other (aliases.py)."""

import os
import sys
from pathlib import Path

from hypothesis import settings

import knoria_core.query.compiler as compiler

sys.path.insert(0, str(Path(__file__).parent))
from aliases import repeated_checks, shared_aliases

# The suite runs every property test on the same examples each time: a random example
# failing now and then is no gate. Exploring anew is the oracle's (KNORIA_ORACLE=1).
settings.register_profile("suite", derandomize=True, database=None)
settings.register_profile("explore")
settings.load_profile("explore" if os.environ.get("KNORIA_ORACLE") == "1" else "suite")

_compile = compiler._compile


def _checked(*args, **kwargs):
    compiled = _compile(*args, **kwargs)
    shared = shared_aliases(compiled.sql)
    assert not shared, f"{sorted(shared)} name two relations one scope sees: {compiled.sql}"
    repeated = repeated_checks(compiled.sql)
    assert not repeated, f"the same check made twice where one sees the other: {repeated[0]}"
    return compiled


compiler._compile = _checked


def pytest_collection_modifyitems(items):
    # A wrong code, value or explanation is refused by the approval cases without
    # executing SQL. Mutations try those first; every other test remains selected.
    if os.environ.get("MUTANT_UNDER_TEST"):
        items.sort(key=lambda item: item.path.name != "test_plan_approval.py")
