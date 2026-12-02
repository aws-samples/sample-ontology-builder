"""An answer made over some rows is shown to a reader whose rows those cover: one made
over store 3's to a reader of store 3's, not to one of store 4's, nor one made over
every row to a reader kept to store 3's (answer_scope._covers, B2)."""

import pytest

from application.questions.answer_scope import _covers
from application.questions.question_store import AnsweredScope
from core.query.firewall import EVERYTHING, DataScope
from core.query.row_scope import RowScope


def _of(*values, concept="store"):
    return DataScope(rows=(RowScope(values=frozenset(values), concept=concept),))


@pytest.mark.parametrize(
    "now, then, shown",
    [
        (_of("3"), _of("3"), True),
        (_of("3", "4"), _of("3"), True),
        (_of("3"), _of("3", "4"), False),
        (_of("4"), _of("3"), False),
        (_of("3"), EVERYTHING, False),
        (EVERYTHING, _of("3"), True),
        (_of("3"), _of("3", concept="region"), False),
        (
            DataScope(rows=(RowScope(values=frozenset({"1"}), table="DW.Sales", column="Staff"),)),
            DataScope(rows=(RowScope(values=frozenset({"1"}), table="dw.sales", column="staff"),)),
            True,
        ),
    ],
)
def test_rows_made_within_are_shown_to_a_reader_they_are_within(now, then, shown):
    assert _covers(now, then) is shown


def test_a_pinned_scope_keeps_its_rows():
    scope = DataScope(tables=frozenset({"dw.sales"}), rows=_of("3", "4").rows)
    pinned = AnsweredScope.of(scope)
    assert AnsweredScope.model_validate_json(pinned.model_dump_json()).as_scope() == scope
    assert "rows" not in AnsweredScope.of(EVERYTHING).model_dump()
