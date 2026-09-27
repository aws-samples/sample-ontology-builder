"""The model smoke's checks of what the model answers, beyond whether it is accepted."""

import sys
from pathlib import Path

from knoria_core.analysis.interpret import ColumnMeaning, TableInterpretation

sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
try:
    from model_smoke import named
finally:
    sys.path.pop(0)


def _meaning(label: str, column_label: str) -> TableInterpretation:
    return TableInterpretation(
        label=label,
        description="게임별 결제 거래 한 건씩.",
        role="event",
        grain="1건",
        grain_columns=[],
        concepts=[],
        columns=[
            ColumnMeaning(column="amt", label=column_label, description="결제 금액", role="measure")
        ],
    )


def test_an_interpretation_leaving_a_name_empty_or_its_description_fails_the_smoke():
    assert named(_meaning("매출 거래", "결제 금액(원)")) == ""
    assert "unnamed ['table']" in named(_meaning("", "결제 금액(원)"))
    assert "named by the description ['table']" in named(_meaning("게임별 결제 거래 한 건씩.", "x"))
    assert "unnamed ['amt']" in named(_meaning("매출 거래", " "))
