"""An evaluation's EX by the comparison by type, for each path, told apart by who wrote
the gold: two blind writers that agree, a reviewer's ruling, the builder. Every number
says its independence and its Wilson interval (knoria_ops.py evaluate)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    from knoria_ops import independence_lines
finally:
    sys.path.pop(0)


def case(gold_by, queryspec, direct, status="answered", id=""):
    return {
        "id": id,
        "gold_by": gold_by,
        "status": status,
        "match_v2": queryspec,
        "direct": {"match_v2": direct},
        "ontop": None,
    }


def test_each_path_s_ex_is_said_by_the_independence_of_its_gold():
    report = {
        "cases": [
            case("derived:2-blind", True, True),
            case("derived:2-blind", True, False),
            case("reviewer:knoria-e5", False, True),
            case("", True, True),
            case("derived:2-blind", False, False, status="no_gold"),  # not scored
        ]
    }
    lines = independence_lines(report)
    assert lines == [
        "v2 QuerySpec EX 3/4 (95% 30%-95%): "
        "derived:2-blind 2/2, reviewer:knoria-e5 0/1, builder 1/1",
        "v2 Direct EX 3/4 (95% 30%-95%): derived:2-blind 1/2, reviewer:knoria-e5 1/1, builder 1/1",
    ]


def test_the_cascade_s_ex_by_type_is_said_the_same_way_when_the_worker_gives_it():
    report = {
        "cases": [
            case("derived:2-blind", True, True, id="a"),
            case("", False, True, id="b"),
            case("", False, False, status="no_gold", id="c"),
        ],
        "cascade_v2": {"a": True, "b": True, "c": None},
    }
    assert independence_lines(report)[-1] == (
        "v2 Cascade EX 2/2 (95% 34%-100%): derived:2-blind 1/1, builder 1/1"
    )
