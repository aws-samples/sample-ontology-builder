"""Whether a condition is so, as Trino can be asked it: `x IS NOT TRUE` holds where x is false
and where x is unknown (no value, a comparison with none). Trino has no such test; the SQL the
parser's Trino writes in its place, `NOT x`, holds for neither of the unknown rows, and leaves
them out in silence. `x IS DISTINCT FROM TRUE` is the same test, and Trino's."""

import sqlglot
from sqlglot import exp

from core.sqltree import UNREAD

# What does not read as one value beside another test: a comparison or an AND needs its own
# parentheses.
_NOT_ONE_VALUE = (exp.Predicate, exp.Connector, exp.Not)


def one_value(value: exp.Expr) -> exp.Expr:
    """What is tested or compared, in parentheses where it is a test itself: Trino reads no
    `a = b IS NULL`."""
    return exp.paren(value, copy=False) if isinstance(value, _NOT_ONE_VALUE) else value


def truth_tests(sql: str) -> str:
    """`sql` with each IS [NOT] TRUE and IS [NOT] FALSE written as Trino has it; as it was when
    it does not parse or holds none."""
    try:
        tree = sqlglot.parse_one(sql, read="trino")
    except UNREAD:
        return sql
    tests = [n for n in tree.find_all(exp.Is) if isinstance(n.expression, exp.Boolean)]
    # The inner ones first: a test of a test is written over what it tests, already written.
    for test in reversed(tests):
        value = one_value(test.this.copy())
        turned = isinstance(test.parent, exp.Not)
        kind = exp.NullSafeNEQ if turned else exp.NullSafeEQ
        (test.parent if turned else test).replace(
            kind(this=value, expression=test.expression.copy())
        )
    return tree.sql("trino") if tests else sql
