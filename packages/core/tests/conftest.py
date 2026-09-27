"""Every query the compiler makes in these tests is checked for what no one test asks:
that no two relations share a name where one can see the other (aliases.py)."""

import sys
from pathlib import Path

import knoria_core.query.compiler as compiler

sys.path.insert(0, str(Path(__file__).parent))
from aliases import repeated_checks, shared_aliases

_compile = compiler._compile


def _checked(*args, **kwargs):
    compiled = _compile(*args, **kwargs)
    shared = shared_aliases(compiled.sql)
    assert not shared, f"{sorted(shared)} name two relations one scope sees: {compiled.sql}"
    repeated = repeated_checks(compiled.sql)
    assert not repeated, f"the same check made twice where one sees the other: {repeated[0]}"
    return compiled


compiler._compile = _checked
