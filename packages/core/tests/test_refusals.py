"""The refusal codes' table (query/refusals.py): blocks by who keeps them, none sharing a
code, each sorted by code (the plan's block, each code made by a spec: test_plan_check).
The specs phase 1 refused with codes of its own are kept, each with what the plan does
with it: refused by a code of the plan's, or answered as the definition reads it."""

import ast
import sys
from datetime import date
from pathlib import Path

import pytest

from core.knowledge.model import KnowledgeSnapshot
from core.query import refusals
from core.query.plan import compile_plan
from core.query.plan.errors import CODES, PlanRefusal
from core.query.spec import (
    Clarification,
    ColumnRef,
    Condition,
    Derived,
    Dimension,
    Gap,
    InnerQuery,
    Measure,
    Period,
    QuerySpec,
    RowsIn,
    Window,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_resolve import SHOP
from test_plan_routed import CODED, ON, PER_DAY, ROUTED
from test_query_semantics import column, join, snapshot, table
from test_row_identity import SALES, _known_with_identity, knowing

BLOCKS = ("PLAN", "SNAPSHOT", "SPEC", "SENSE", "REVIEW")


def _met_on_who() -> tuple[KnowledgeSnapshot, QuerySpec]:
    """Sales and returns by an account reference its table knows another identifier for
    (test_row_identity): figures of two tables met on it would meet two persons."""
    from core.knowledge.model import SharedAxis

    returns = SALES.model_copy(update={"id": "dw.returns", "name": "returns"})
    axis = SharedAxis(
        id="a", table="dw.sales", column="account_ref", other_table="dw.returns",
        other_column="account_ref", shared=2, overlap=1.0,
    )  # fmt: skip
    sales = _known_with_identity().table("dw.sales")
    known = knowing(sales, returns).model_copy(update={"shared_axes": [axis]})
    spec = _asked(
        measures=[
            Measure(table="dw.sales", aggregation="count", label="paid"),
            Measure(table="dw.returns", aggregation="count", label="returned"),
        ],
        dimensions=[Dimension(table="dw.sales", column="account_ref", label="who")],
    )
    return known, spec


TODAY = date(2026, 7, 30)
JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
ORDERS = "dw.orders"


def _amount(**fields) -> Measure:
    return Measure(table=ORDERS, aggregation="sum", column="amt", label="매출", **fields)


def _count(table: str = ORDERS, **fields) -> Measure:
    return Measure(table=table, aggregation="count", label="수", **fields)


def _asked(**fields) -> QuerySpec:
    return QuerySpec(answerable=True, **fields)


def _status(op: str, value) -> Condition:
    return Condition(table=ORDERS, column="status", op=op, value=value)


_ON_DAY = Dimension(table=ORDERS, column="ordered_on", label="일", time_grain="day")
_INNER = InnerQuery(
    measures=[_amount()], dimensions=[Dimension(table=ORDERS, column="user_id", label="u")]
)
_WINDOW = Window(
    column=ColumnRef(table=ORDERS, column="ordered_on"),
    anchor=ColumnRef(table="dw.users", column="signup_on"),
    start_days=0,
    end_days=30,
)
# A table tied to nothing, beside the shop.
_ALONE = SHOP.model_copy(
    update={
        "tables": [*SHOP.tables, table("dw.notes", [column("note_id", "string", "identifier")])]
    }
)


def _two_ways() -> KnowledgeSnapshot:
    """Plays and logins, each of a player and a game: a login's rows reach the plays by
    either, equally near."""
    tables = [
        table(
            "t.players",
            [column("player_id", "string", "identifier")],
            role="dimension",
            key_columns=["player_id"],
            key_verified=True,
        ),
        table(
            "t.games",
            [column("game_id", "string", "identifier")],
            role="dimension",
            key_columns=["game_id"],
            key_verified=True,
        ),
        *(
            table(
                t,
                [
                    column("player_id", "string", "identifier"),
                    column("game_id", "string", "identifier"),
                ],
            )
            for t in ("t.plays", "t.logins")
        ),
    ]
    joins = [
        join(t, parent, (key, key))
        for t in ("t.plays", "t.logins")
        for parent, key in (("t.players", "player_id"), ("t.games", "game_id"))
    ]
    return snapshot(tables, joins)


# Each spec phase 1 refused with a code of its own, by that code: the plan's code for it,
# or None where the plan answers it (each checked against the oracle's interpreter on
# rows of the shop: the window's rows before their gaps, any figure over a metric).
# A figure moved in time over an inner query (shift.over_unsupported), the other one
# phase 1 refused alone, is test_query's (it needs a period of one date to reach the shift).
FORMERLY_REFUSED: dict[str, tuple[KnowledgeSnapshot, QuerySpec, str | None]] = {
    "derive.no_base": (
        SHOP,
        _asked(
            measures=[Measure(label="직전", derive=Derived(op="previous", of=0))],
            dimensions=[_ON_DAY],
        ),
        "derive.cycle",
    ),
    "dimension.no_column": (
        SHOP,
        _asked(measures=[_amount()], dimensions=[Dimension(table=ORDERS, label="x")]),
        "column.unknown",
    ),
    "filter.literal_empty": (
        SHOP,
        _asked(measures=[_amount()], filters=[_status("in", [])]),
        "filter.empty_list",
    ),
    "filter.literal_many": (
        SHOP,
        _asked(
            measures=[_amount()],
            filters=[Condition(table=ORDERS, column="amt", op=">", value=["1", "2"])],
        ),
        "filter.one_value",
    ),
    "filter.literal_type": (
        SHOP,
        _asked(
            measures=[_amount()],
            filters=[Condition(table=ORDERS, column="amt", op="=", value="많이")],
        ),
        "filter.value_type",
    ),
    "filter.other_table": (
        SHOP,
        _asked(
            measures=[_count()],
            rows_in=[RowsIn(table="dw.logs", filters=[_status("=", "OK")])],
        ),
        "rows_in.filter_table",
    ),
    "gap.with_during_window": (
        SHOP,
        _asked(
            measures=[
                Measure(
                    table=ORDERS,
                    aggregation="avg",
                    label="간격",
                    gap=Gap(by="ordered_on", per="user_id"),
                )
            ],
            windows=[_WINDOW],
        ),
        None,
    ),
    "measure.ratio_metrics": (
        SHOP,
        _asked(measures=[_amount(divide_by="dw.orders.ordered")]),
        None,
    ),
    "meet.row_identity": (*_met_on_who(), "plan.unplanned"),
    "over.fields_unsupported": (
        SHOP,
        _asked(
            over=_INNER,
            measures=[Measure(table="over", column="m0", aggregation="avg", label="평균")],
            windows=[_WINDOW],
        ),
        "window.unreachable",
    ),
    "over.rows_unsupported": (
        SHOP,
        _asked(over=_INNER, dimensions=[Dimension(table="over", column="d0", label="u")]),
        "measures.none",
    ),
    "rows_in.no_key": (
        _ALONE,
        _asked(measures=[_count()], rows_in=[RowsIn(table="dw.notes")]),
        "rows_in.subject",
    ),
    "spec.clarify_answerable": (
        SHOP,
        _asked(
            measures=[_amount()], clarify=Clarification(term="매출", question="어느 매출인가요?")
        ),
        # Answered: the spec says it is answerable, and its clarify is left unread. Sending it
        # back lost right answers live (the model then wrote no valid spec, 2 runs of 3).
        None,
    ),
    "spec.plan_only": (SHOP, PER_DAY, None),
    "subject.untied": (
        _two_ways(),
        _asked(
            measures=[Measure(table="t.plays", aggregation="count", label="n")],
            rows_in=[RowsIn(table="t.logins", within="ever")],
        ),
        "rows_in.subject",
    ),
    "time.ambiguous_grain": (
        SHOP,
        _asked(
            measures=[_count()],
            period=JULY,
            dimensions=[
                _ON_DAY,
                Dimension(table=ORDERS, column="shipped_on", label="발송일", time_grain="day"),
            ],
        ),
        "time.ambiguous",
    ),
}


@pytest.mark.parametrize("former", sorted(FORMERLY_REFUSED))
def test_a_spec_phase_1_refused_alone_is_refused_by_a_code_of_the_plan_or_answered(former):
    known, spec, code = FORMERLY_REFUSED[former]
    if code is None:
        assert compile_plan(known, spec, today_is=TODAY).sql
        return
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, spec, today_is=TODAY)
    assert refused.value.code == code


# A spec the plan refuses: a breakdown on a column the table does not have.
UNKNOWN_COLUMN = _asked(
    measures=[_amount()], dimensions=[Dimension(table=ORDERS, column="nope", label="x")]
)


def _written_order() -> dict[str, list[str]]:
    """Each block's codes in the order the file writes them."""
    tree = ast.parse(Path(refusals.__file__).read_text(encoding="utf-8"))
    found: dict[str, list[str]] = {}
    for node in tree.body:
        target = (
            node.target
            if isinstance(node, ast.AnnAssign)
            else (node.targets[0] if isinstance(node, ast.Assign) else None)
        )
        if isinstance(target, ast.Name) and target.id in BLOCKS:
            assert isinstance(node.value, ast.Dict)
            found[target.id] = [k.value for k in node.value.keys if isinstance(k, ast.Constant)]
    return found


def test_the_blocks_share_no_code_and_make_the_table():
    blocks = [getattr(refusals, b) for b in BLOCKS]
    assert sum(len(b) for b in blocks) == len(refusals.KO) == len(CODES)
    assert set().union(*blocks) == set(refusals.KO) == CODES


def test_each_block_is_written_sorted_by_code():
    written = _written_order()
    assert set(written) == set(BLOCKS)
    for block, codes in written.items():
        assert codes == sorted(codes), block


def test_the_reviewer_s_block_holds_a_code_for_each_difference_it_refuses():
    """Hard differences, relationship preservation, and empty answers have distinct codes."""
    from core.query.review import REFUSED_KINDS

    assert set(refusals.REVIEW) == {
        *(f"review.{kind}" for kind in REFUSED_KINDS),
        "review.relationship_unconfirmed",
        "review.unresolved_empty",
    }
    for code, words in refusals.REVIEW.items():
        if code == "review.relationship_unconfirmed":
            continue  # No confirmed difference is available to quote for a selected relation.
        assert "{problem}" in words


def _answered(spec: QuerySpec, *, run_sql=None, later=(), known=SHOP, today=TODAY):
    from core.query.answer import answer
    from core.query.engines import ReplayEngine

    def never(*_):
        raise AssertionError("a refused spec ran")

    return answer(
        "질문",
        known,
        client=None,
        model_id="m",
        run_sql=run_sql or never,
        today=today,
        engine=ReplayEngine(spec),
        later=list(later),
    )


def test_an_answer_the_plan_refused_carries_the_code_its_values_and_its_words():
    unknown = UNKNOWN_COLUMN
    found = _answered(unknown)
    assert found.refusal is not None
    assert (found.refusal.code, found.refusal.params) == (
        "column.unknown",
        {"table": ORDERS, "column": "nope"},
    )
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(SHOP, unknown, today_is=TODAY, question="질문")
    assert found.message == refused.value.text


def test_the_plan_s_refusal_of_a_routed_spec_is_carried_alike(monkeypatch):
    from core.query import plan as plan_compiler
    from core.query.plan import Unsupported

    def refused(*_, **__):
        raise Unsupported("plan.unplanned", field="over")

    monkeypatch.setattr(plan_compiler, "compile_plan", refused)
    found = _answered(ROUTED, known=CODED, today=ON)
    assert found.refusal is not None
    assert (found.refusal.code, found.refusal.params) == ("plan.unplanned", {"field": "over"})


def test_an_answer_not_refused_by_a_compiler_carries_no_refusal():
    from core.analysis.athena import QueryFailed
    from core.query.path import Path as LaterPath
    from core.query.path import PathAnswer

    def failing(*_):
        raise QueryFailed("boom")

    # It compiled and failed to run: no compiler refused it.
    assert _answered(_asked(measures=[_amount()]), run_sql=failing).refusal is None
    # Refused, then a later path answered: the answer is that path's.
    unknown = UNKNOWN_COLUMN
    later = LaterPath(
        "direct",
        lambda q, s, p: PathAnswer(status="answered", sql="SELECT 1", columns=["n"], rows=[["1"]]),
    )
    found = _answered(unknown, later=[later])
    assert found.status == "answered" and found.refusal is None


def test_parts_beside_a_figure_are_sent_back_and_the_second_reading_answered():
    """An answerable spec carrying parts, phase 1 reading it with the parts
    dropped and the plan raising. Refused (spec.parts_answerable); the answer path sends
    it back once with the words, as any compile refusal."""
    import json as _json
    from datetime import date

    sys.path.insert(0, str(Path(__file__).parent))
    from test_query import SNAPSHOT, FakeModel, answer, by_country, result_rows

    both = by_country(parts=["국가별 매출은?", "국가별 건수는?"]).model_dump(mode="json")
    plain = by_country().model_dump(mode="json")
    answers = [both, plain]

    class Twice(FakeModel):
        def converse(self, **request):
            self.spec = answers.pop(0) if len(answers) > 1 else answers[0]
            return super().converse(**request)

    model = Twice(both)
    found = answer(
        "국가별 매출",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=lambda *a: result_rows(),
        today=date(2026, 9, 24),
    )
    assert found.status == "answered" and len(model.calls) == 2
    assert "parts" in _json.dumps(model.calls[1]["messages"], ensure_ascii=False)


# Refused by the plan where phase 1 refused alone, as the oracle's interpreter defines it:
# the two agree (a strict Undefined of the same code).
_ON_ORDERED = JULY.model_copy(update={"column": ColumnRef(table=ORDERS, column="ordered_on")})
INTERPRETER_REFUSES = {
    "measures.none": FORMERLY_REFUSED["over.rows_unsupported"][1],
    "shift.over_unsupported": _asked(
        over=_INNER.model_copy(update={"period": _ON_ORDERED}),
        period=_ON_ORDERED,
        measures=[
            Measure(table="over", aggregation="count", label="n"),
            Measure(table="over", aggregation="count", label="전", period_shift="previous"),
        ],
    ),
}


@pytest.mark.parametrize("code", sorted(INTERPRETER_REFUSES))
def test_the_plan_and_the_interpreter_refuse_it_by_one_code(code):
    from oracle.interpreter import Undefined, interpret

    spec = INTERPRETER_REFUSES[code]
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(SHOP, spec, today_is=TODAY)
    assert refused.value.code == code
    with pytest.raises(Undefined) as undefined:
        interpret(SHOP, spec, {t.id: [] for t in SHOP.tables})
    assert (undefined.value.code, undefined.value.strict) == (code, True)
