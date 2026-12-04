"""A figure the same in every group while another figure of the answer varies is read
once more (answer.constant_figure): a condition or window that tells no rows apart
leaves it so ("before" 0 in all 143 countries beside an "after" that varied). Never
refused: the second reading answers, or the first stands with a note saying the figure
was the same everywhere. A single figure all 0 (nothing happened), or fewer than five
groups, is left as it is."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel, QueryResult, ask, by_country

from core.query.spec import Condition, Measure

SPEC = by_country()
# A figure of rows of its own (its conditions) beside a plain count.
OWN = Measure(
    table="dw.sales",
    aggregation="count",
    label="환불 건수",
    filters=[Condition(table="dw.sales", column="expt_yn", op="=", value="Y")],
)
TWO = SPEC.model_copy(
    update={"measures": [OWN, Measure(table="dw.sales", aggregation="count", label="건수")]}
)


def rows_of(*figures: list) -> QueryResult:
    """One row per group (country), the figures in order."""
    width = len(figures)
    names = ["d0", "d0_name", *(f"m{i}" for i in range(width))]
    rows = [[f"C{g}", f"나라{g}", *(str(f[g]) for f in figures)] for g in range(len(figures[0]))]
    return QueryResult(columns=names, rows=rows, scanned_bytes=0)


class Readings(FakeModel):
    """Each call answers the next spec of `specs` (the last again after that)."""

    def __init__(self, *specs):
        super().__init__(specs[0])
        self.specs = list(specs)

    def converse(self, **request):
        self.spec = self.specs.pop(0) if len(self.specs) > 1 else self.specs[0]
        return super().converse(**request)


def codes(result) -> list[str]:
    return [n.code for n in result.notes]


def test_a_figure_the_same_in_every_group_beside_one_that_varies_is_read_again():
    first = rows_of([0] * 6, [3, 1, 4, 1, 5, 9])
    second = rows_of([2, 7, 1, 8, 2, 8], [3, 1, 4, 1, 5, 9])
    ran = iter([first, second])
    model = Readings(TWO.model_dump(mode="json"), TWO.model_dump(mode="json"))
    result = ask(model, lambda *_: next(ran))
    assert result.status == "answered"
    assert "answer.retried_constant_figure" in codes(result)
    assert len(model.calls) >= 2
    # The last reading is told it (a value nothing said, expt_yn = Y, is sent back first,
    # on a reading of its own: untold_values).
    told = str(model.calls[-1]["messages"])
    assert "모든 그룹" in told and "환불 건수" in told


def test_the_first_reading_stands_with_a_note_when_the_second_is_the_same():
    same = rows_of([0] * 6, [3, 1, 4, 1, 5, 9])
    result = ask(Readings(TWO.model_dump(mode="json")), lambda *_: same)
    assert result.status == "answered"
    assert "answer.constant_figure_kept" in codes(result)


def test_one_figure_all_zero_or_few_groups_or_a_figure_of_no_rows_of_its_own_is_left_alone():
    alone = rows_of([0] * 6)
    result = ask(Readings(SPEC.model_dump(mode="json")), lambda *_: alone)
    assert result.status == "answered"
    assert not [c for c in codes(result) if "constant_figure" in c]
    few = rows_of([0] * 4, [3, 1, 4, 1])
    result = ask(Readings(TWO.model_dump(mode="json")), lambda *_: few)
    assert not [c for c in codes(result) if "constant_figure" in c]
    # A figure of all the rows, 1 in each of fine groups beside one that varies.
    plain = SPEC.model_copy(
        update={
            "measures": [
                Measure(table="dw.sales", aggregation="count", label="건수"),
                Measure(table="dw.sales", aggregation="sum", column="amt", label="합"),
            ]
        }
    )
    ones = rows_of([1] * 6, [3, 1, 4, 1, 5, 9])
    result = ask(Readings(plain.model_dump(mode="json")), lambda *_: ones)
    assert not [c for c in codes(result) if "constant_figure" in c]


def test_the_live_shape_143_groups_before_zero_after_varied_is_read_again():
    """The 5.1 answer's shape, synthetic: 143 groups, the first figure 0 in each."""
    first = rows_of([0] * 143, [(g * 37) % 101 + 1 for g in range(143)])
    fixed = rows_of([(g * 13) % 7 for g in range(143)], [(g * 37) % 101 + 1 for g in range(143)])
    ran = iter([first, fixed])
    result = ask(Readings(TWO.model_dump(mode="json")), lambda *_: next(ran))
    assert "answer.retried_constant_figure" in codes(result)
