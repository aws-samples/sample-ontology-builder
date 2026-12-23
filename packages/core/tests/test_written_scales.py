"""A permutation cannot be caught by checking labels and numbers independently."""

import pytest

from core.knowledge.written_scales import swapped


@pytest.mark.parametrize(
    "words",
    [
        "Band: Central=1, Outer Ring=3.",
        r"\text{band (Outer Ring = 3.00, Central = +1)}",
        r"\begin{cases} 1 & \text{if } band=Central \\ 3 & \text{if } band=Outer Ring\end{cases}",
        """10 * (band == "Central" ? 1 : band == 'Outer Ring' ? 3 : 0)""",
        "(band == 'Central' ? 1 : 3)",
    ],
)
def test_explicit_scale_for_a_field(words):
    assert swapped("attributes.band", {"Central": 3, "Outer Ring": 1}, [words])
    assert not swapped("band", {"Central": 1, "Outer Ring": 3}, [words])
    assert not swapped("area", {"Central": 3, "Outer Ring": 1}, [words])
    assert not swapped("band", {"Central": 6, "Outer Ring": 2}, [words])


@pytest.mark.parametrize(
    "words",
    [
        "subband: Central=1, Outer Ring=3",
        "band: Central=1, Central=3",
        "band: Central=1, Outer Ring=3 * 2",
        "band: Central=1, Outer Ring=3%, Interior=1",
        "band: Central=1, Outer Ring=30e-1",
        "band: Central=1, Outer Ring=3, Other=4",
        "band: Central=1, Outer Ring=3; band: Central=3, Outer Ring=1",
        "band: Central=1, outer ring=3",
        "(band == 'Central' ? 1 : subband == 'Outer Ring' ? 3 : 1)",
        "(band == 'Central' ? 1 : 3 / factor)",
        r"\begin{cases} 1 & \text{if } band=Central \\ 3 & \text{if } area=Outer Ring\end{cases}",
        r"\begin{cases} 1 & \text{if } band=Central \\ 3 & \text{if } band!=Outer Ring\end{cases}",
    ],
)
def test_one_complete_scale_is_required(words):
    assert not swapped("band", {"Central": 3, "Outer Ring": 1}, [words])


def test_repeated_evidence_and_distinct_scales():
    text = "Band: Central=1, Outer Ring=3."
    scores = {"Central": 3, "Outer Ring": 1}
    assert swapped("band", scores, [text, text, "type: Central=3, Outer Ring=1"])
    assert not swapped("band", scores, [text, "band: Central=3, Outer Ring=1"])
    assert not swapped("band", {"Central": 1, "Outer Ring": 1}, [text])
    assert swapped("구간", {"외부": 0.5, "내부": -1}, ["구간(외부=-1, 내부=.5)"])
    assert swapped("地区", {"東": 0, "西": 1}, ["地区\uff1a東\uff1d1\uff0c西\uff1d0。"])
