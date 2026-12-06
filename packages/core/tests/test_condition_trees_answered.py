"""A condition tree (cond.tree), a case and labels asked through the answer path itself
(core.query.answer.answer: every reader of a spec's conditions on the way, the definitions,
the defaults, the key days, the value checks, the service and metric choices), not only the
plan compiler: each answered with the rows worked out by hand, never failed on the way by a
reader that took a tree for a condition on one column (a live run's spec_path_failed: a
tree has no `defined`)."""

import sys
from pathlib import Path
from typing import Any

import pytest

from core.analysis.athena import QueryResult
from core.query.answer import answer
from core.query.engines import Authored
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_defined_concepts import KNOWN as FILMS_KNOWN
from test_defined_concepts import ROWS as FILMS_ROWS
from test_defined_concepts import T as FILMS_DAY
from test_plan_resolve import SHOP, T
from test_plan_shapes import ROWS
from test_query_semantics import _plain, _ran, loaded


class Written:
    """The spec as the model would have written it (no model): every step after it runs."""

    name = "written"

    def __init__(self, spec: QuerySpec) -> None:
        self.spec = spec

    def author(self, request: Any) -> Authored:
        return Authored(self.spec, {})


def asked(spec: dict[str, Any], question: str, known=SHOP, rows=ROWS, today=T):
    db = loaded(known, rows)

    def run_sql(base_table: str, sql: str, *checked: str, **_: Any) -> QueryResult:
        got = [[None if v is None else str(_plain(v)) for v in r] for r in _ran(db, sql)]
        return QueryResult(columns=[], rows=got, scanned_bytes=1)

    return answer(
        question,
        known,
        client=None,
        model_id="m",
        run_sql=run_sql,
        today=today,
        engine=Written(QuerySpec.model_validate({"answerable": True, "reason": "-", **spec})),
        later=(),
        check=False,
    )


ORDERS = "dw.orders"
JULY = {
    "start": "2026-07-01",
    "end": "2026-07-31",
    "quote": "2026년 7월",
    "column": {"table": ORDERS, "column": "ordered_on"},
}
COUNT = {"table": ORDERS, "aggregation": "count", "label": "건수"}


def on(column: str, op: str, value: Any) -> dict[str, Any]:
    return {"table": ORDERS, "column": column, "op": op, "value": value}


def amt() -> dict[str, Any]:
    return {"column": {"table": ORDERS, "column": "amt"}}


def times(e: dict[str, Any], n: str) -> dict[str, Any]:
    return {"op": "*", "left": e, "right": {"number": n}}


# July's orders (test_plan_shapes.ROWS): 7/5 u1 CANCEL (left out by its rule), 7/10 u1 OK,
# 7/12 no user OK; each of amount 1.
ANSWERED = {
    # An alternative of two columns: the two OK orders.
    "any_of": (
        {"filters": [{"any_of": [on("status", "=", "OK"), on("amt", ">=", "60")]}]},
        "2026년 7월 상태가 OK이거나 금액이 60 이상인 주문 건수",
        [["2"]],
    ),
    # Not u1's: the order of no user is kept (a NULL leaf holds nothing, its NOT holds).
    "none_of": (
        {"filters": [{"none_of": [on("user_id", "=", "u1")]}]},
        "2026년 7월 u1이 아닌 주문 건수",
        [["1"]],
    ),
    # A measure's own numbers compared: distinct users of 2*amt + amt >= 1, u1 alone.
    "measure_compared": (
        {
            "measures": [
                {
                    "table": ORDERS,
                    "aggregation": "count_distinct",
                    "column": "user_id",
                    "label": "사람",
                    "filters": [
                        {
                            "compared": {
                                "expression": {
                                    "op": "+",
                                    "left": times(amt(), "2"),
                                    "right": amt(),
                                },
                                "op": ">=",
                                "value": "1",
                            }
                        }
                    ],
                }
            ]
        },
        "2026년 7월 금액의 2배와 금액을 더한 값이 1 이상인 사람 수",
        [["1"]],
    ),
    # The question's numbers compared.
    "compared": (
        {"filters": [{"compared": {"expression": times(amt(), "2"), "op": ">=", "value": "1"}}]},
        "2026년 7월 금액의 2배가 1 이상인 주문 건수",
        [["2"]],
    ),
    # A metric beside a tree: its own rows within the tree's.
    "metric": (
        {
            "filters": [{"any_of": [on("status", "=", "OK"), on("user_id", "=", "u1")]}],
            "measures": [{"metric": "dw.orders.ordered", "label": "주문액"}],
        },
        "2026년 7월 상태가 OK이거나 u1의 주문액",
        [["2.0"]],
    ),
    # A day inside an alternative is no period of the question (key_days reads its own).
    "day_in_a_tree": (
        {"filters": [{"any_of": [on("ordered_on", "=", "2026-07-10"), on("user_id", "=", "u9")]}]},
        "2026년 7월 2026-07-10에 주문했거나 u9의 주문 건수",
        [["1"]],
    ),
    "row_labels": (
        {
            "dimensions": [
                {
                    "table": ORDERS,
                    "label": "크기",
                    "labels": {
                        "branches": [{"when": on("amt", ">=", "1"), "label": "큰"}],
                        "otherwise": "작은",
                    },
                }
            ]
        },
        "2026년 7월 금액 1 이상은 큰, 아니면 작은 주문 건수",
        [["큰", "2"]],
    ),
    "case": (
        {
            "measures": [
                {
                    "table": ORDERS,
                    "aggregation": "sum",
                    "label": "점수",
                    "expression": {
                        "case": {
                            "branches": [
                                {
                                    "when": {"any_of": [on("status", "=", "OK")]},
                                    "then": {"number": "1"},
                                }
                            ],
                            "otherwise": {"number": "0"},
                        }
                    },
                }
            ]
        },
        "2026년 7월 상태가 OK면 1 아니면 0인 점수의 합",
        [["2"]],
    ),
    "group_labels": (
        {
            "dimensions": [{"table": ORDERS, "column": "user_id", "label": "사람"}],
            "measures": [
                COUNT,
                {
                    "label": "규모",
                    "labels": {
                        "branches": [
                            {
                                "when": {"figure": {"measure": 0, "op": ">=", "value": 2}},
                                "label": "많음",
                            }
                        ],
                        "otherwise": "적음",
                    },
                },
            ],
        },
        "2026년 7월 사람별 주문 건수, 2건 이상은 많음 아니면 적음",
        [["u1", "1", "적음"], ["(값 없음)", "1", "적음"]],
    ),
}


@pytest.mark.parametrize("kind", ANSWERED)
def test_a_tree_a_case_and_labels_are_answered_through_the_answer_path(kind):
    spec, question, rows = ANSWERED[kind]
    got = asked({"period": JULY, "measures": [COUNT], **spec}, question)
    assert (got.status, got.message) == ("answered", "")
    assert sorted(got.rows, key=str) == sorted(rows, key=str)
    assert not [f for f in got.fallthrough if f.kind == "spec_path_failed"]


def test_a_tree_beside_a_defined_concept_is_kept_and_the_concept_is_placed_beside_it():
    # 장편 영화: length >= 120 (f1 130 R, f2 120 G, f4 150 R); within it, rated G or rented
    # for under 1: f2 alone. The definition reads the spec's conditions (with_definitions):
    # a tree is the question's own, never one a definition placed.
    tree = {
        "any_of": [
            {"table": "x.films", "column": "rating", "op": "=", "value": "G"},
            {"table": "x.films", "column": "rate", "op": "<", "value": "1"},
        ]
    }
    spec = {
        "measures": [{"table": "x.films", "aggregation": "count", "label": "영화 수"}],
        "filters": [tree],
        "used_terms": ["장편 영화"],
    }
    got = asked(
        spec,
        "장편 영화 중 관람 등급이 G이거나 대여 요금이 1 미만인 영화는 몇 편?",
        known=FILMS_KNOWN,
        rows=FILMS_ROWS,
        today=FILMS_DAY,
    )
    assert (got.status, got.rows) == ("answered", [["1"]])
    assert got.spec is not None
    held = got.spec.filters
    assert held[0].model_dump(exclude_defaults=True) == tree
    assert [(c.column, c.op, c.value, c.defined) for c in held[1:]] == [
        ("length", ">=", "120", "장편 영화")
    ]
