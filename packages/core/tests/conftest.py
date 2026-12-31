"""Every query the plan compiler makes in these tests is checked for what no one test asks:
that no two relations share a name where one can see the other (aliases.py). The check of
EXISTS made twice (repeated_checks) ran here on phase 1's SQL; on the plan's it finds the
empty-value guard repeating a figure's own condition (CASE WHEN COUNT(c) = 0 ... ELSE
COUNT(c), a cost, not a number: backlog) and is asked by the tests of the rules' shapes."""

import os
import sys
from pathlib import Path

import pytest
from hypothesis import settings

import core.query.plan as plan

sys.path.insert(0, str(Path(__file__).parent))
from aliases import shared_aliases

# The suite runs every property test on the same examples each time: a random example
# failing now and then is no gate. Exploring anew is the oracle's (KNORIA_ORACLE=1).
settings.register_profile("suite", derandomize=True, database=None)
settings.register_profile("explore")
settings.load_profile("explore" if os.environ.get("KNORIA_ORACLE") == "1" else "suite")

_compile = plan.compile_plan


def _checked(*args, **kwargs):
    compiled = _compile(*args, **kwargs)
    shared = shared_aliases(compiled.sql)
    assert not shared, f"{sorted(shared)} name two relations one scope sees: {compiled.sql}"
    return compiled


plan.compile_plan = _checked


_ended = [0]


def pytest_sessionfinish(session, exitstatus):
    _ended[0] = int(exitstatus)


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config):
    # A process that has loaded both aborts as the interpreter ends, or hangs, with every test
    # passed (CPython 3.14: gilstate_tss_set, a thread of theirs after the threads are gone).
    # It is ended here, with what the session came to.
    if {"duckdb", "pyarrow"} <= sys.modules.keys():
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(_ended[0])


def pytest_collection_modifyitems(items):
    # A wrong code, value or explanation is refused by the approval cases without
    # executing SQL. Mutations try those first; every other test remains selected.
    if os.environ.get("MUTANT_UNDER_TEST"):
        items.sort(key=lambda item: item.path.name != "test_plan_approval.py")


@pytest.fixture(autouse=True)
def _probes_measured_anew():
    """A value probe's answers kept across questions (value_probe, by project, version and
    value) never carry from one test's knowledge to another's."""
    from core.query.value_probe import forget_measured

    forget_measured()
    yield
    forget_measured()
