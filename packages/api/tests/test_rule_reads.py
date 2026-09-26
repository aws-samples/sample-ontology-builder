"""A compiled query may read what its row rules read, and only that, beyond the scope."""

import sys
from pathlib import Path

import pytest

from knoria_api.questions import _with_rules
from knoria_core.query.compiler import compile_spec
from knoria_core.query.firewall import Refused, guard_sql, source_columns, visible

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_scope_rules import KEPT, REVENUE, WHOLE


@pytest.mark.parametrize("kept", list(KEPT))
def test_the_rules_are_read_and_nothing_else_the_person_may_not_see(kept):
    scope = KEPT[kept]
    seen = visible(WHOLE, scope)
    compiled = compile_spec(seen, REVENUE)
    columns = source_columns(seen, "s")
    guard_sql(compiled.checked_sql, columns, scope)
    widened = _with_rules(seen, "s", columns, scope)
    guard_sql(compiled.sql, *widened)
    # The rule's columns are for the rule: the rest of the user table stays unseen.
    with pytest.raises(Refused):
        guard_sql("SELECT * FROM dw.daily_users", *widened)
    with pytest.raises(Refused):
        guard_sql("SELECT secret FROM dw.daily_users", *widened)
