"""The refusal codes' table (query/refusals.py): blocks by who keeps them, none sharing a
code, each sorted by code, the codes both compilers raise listed by name and in a block.
Each of phase 1's own codes is made by a spec through compile_spec, and each shared code
by a spec both compilers refuse with it (the plan's block: test_plan_check)."""

import ast
import json
import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query import refusals
from knoria_core.query.compiler import compile_spec
from knoria_core.query.compiler.result import CompileError
from knoria_core.query.plan import compile_plan
from knoria_core.query.plan.errors import CODES, PlanRefusal
from knoria_core.query.spec import (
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
from test_plan_check import MADE_BY, plan_refusals
from test_plan_resolve import SHOP
from test_plan_routed import PER_DAY
from test_query_semantics import column, join, snapshot, table
from test_row_identity import SALES, _known_with_identity, knowing
from test_tie_counted_subject import MASTERS, REGIONS, VISITS, _members

BLOCKS = ("PLAN", "SNAPSHOT", "PHASE1", "REVIEW")


def _met_on_who() -> tuple[KnowledgeSnapshot, QuerySpec]:
    """Sales and returns by an account reference its table knows another identifier for
    (test_row_identity): figures of two tables met on it would meet two persons."""
    from knoria_core.knowledge.model import SharedAxis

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


# Each of phase 1's own codes: the knowledge and the spec that make it, by name.
PHASE1_MADE: dict[str, tuple[KnowledgeSnapshot, QuerySpec]] = {
    "derive.no_base": (
        SHOP,
        _asked(
            measures=[Measure(label="직전", derive=Derived(op="previous", of=0))],
            dimensions=[_ON_DAY],
        ),
    ),
    "dimension.no_column": (
        SHOP,
        _asked(measures=[_amount()], dimensions=[Dimension(table=ORDERS, label="x")]),
    ),
    "filter.literal_empty": (SHOP, _asked(measures=[_amount()], filters=[_status("in", [])])),
    "filter.literal_many": (
        SHOP,
        _asked(
            measures=[_amount()],
            filters=[Condition(table=ORDERS, column="amt", op=">", value=["1", "2"])],
        ),
    ),
    "filter.literal_type": (
        SHOP,
        _asked(
            measures=[_amount()],
            filters=[Condition(table=ORDERS, column="amt", op="=", value="많이")],
        ),
    ),
    "filter.other_table": (
        SHOP,
        _asked(
            measures=[_count()],
            rows_in=[RowsIn(table="dw.logs", filters=[_status("=", "OK")])],
        ),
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
    ),
    "measure.ratio_metrics": (SHOP, _asked(measures=[_amount(divide_by="dw.orders.ordered")])),
    "meet.row_identity": _met_on_who(),
    "over.fields_unsupported": (
        SHOP,
        _asked(
            over=_INNER,
            measures=[Measure(table="over", column="m0", aggregation="avg", label="평균")],
            windows=[_WINDOW],
        ),
    ),
    "over.rows_unsupported": (
        SHOP,
        _asked(over=_INNER, dimensions=[Dimension(table="over", column="d0", label="u")]),
    ),
    "rows_in.no_key": (_ALONE, _asked(measures=[_count()], rows_in=[RowsIn(table="dw.notes")])),
    "shift.over_unsupported": (
        SHOP,
        _asked(
            over=_INNER,
            period=JULY,
            measures=[
                Measure(
                    table="over",
                    column="m0",
                    aggregation="avg",
                    label="평균",
                    period_shift="previous",
                )
            ],
        ),
    ),
    "spec.clarify_answerable": (
        SHOP,
        _asked(
            measures=[_amount()],
            clarify=Clarification(term="매출", question="어느 매출인가요?"),
        ),
    ),
    "spec.plan_only": (SHOP, PER_DAY),
    "subject.untied": (
        _two_ways(),
        _asked(
            measures=[Measure(table="t.plays", aggregation="count", label="n")],
            rows_in=[RowsIn(table="t.logins", within="ever")],
        ),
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
    ),
}

# The shared codes whose plan spec (test_plan_check) phase 1 does not refuse alike: its
# own spec of the code, by name. Every other shared code: the one plan spec, both held to.
PHASE1_OF_SHARED: dict[str, tuple[KnowledgeSnapshot, QuerySpec]] = {
    # A member count tied through a region code both tables join (test_tie_counted_subject).
    "rows_in.tie": (
        snapshot(
            [VISITS, MASTERS, REGIONS],
            [
                join("club.visits", "club.regions", ("region_cd", "region_cd")),
                join("club.masters", "club.regions", ("home_region_cd", "region_cd")),
            ],
        ),
        _members(),
    ),
    "column.unknown": (
        SHOP,
        _asked(
            measures=[_amount()], dimensions=[Dimension(table=ORDERS, column="nope", label="x")]
        ),
    ),
    "dimension.bins": (
        SHOP,
        _asked(
            measures=[_count()],
            dimensions=[
                Dimension(
                    table=ORDERS,
                    column="ordered_on",
                    label="일",
                    time_grain="day",
                    bins=[10.0, 20.0],
                )
            ],
        ),
    ),
    # The question's window on the orders' day, a figure of the logs beside: its rows
    # reach no order.
    "window.unreachable": (SHOP, _asked(measures=[_count(), _count("dw.logs")], windows=[_WINDOW])),
}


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


def test_the_codes_both_compilers_raise_are_listed_by_name_and_held_by_a_block():
    assert set(refusals.KO) >= refusals.SHARED
    assert not refusals.SHARED & set(refusals.PHASE1)  # phase 1's own are its alone


def test_the_reviewer_s_block_holds_a_code_for_each_difference_it_refuses():
    """The gate (answer.refused_by_doubt) refuses as review.<difference>, nothing else."""
    from knoria_core.query.review import REFUSED_KINDS

    assert set(refusals.REVIEW) == {f"review.{kind}" for kind in REFUSED_KINDS}
    assert not refusals.SHARED & set(refusals.REVIEW)
    for words in refusals.REVIEW.values():
        assert "{problem}" in words


def _phase1_code(knowledge: KnowledgeSnapshot, spec: QuerySpec) -> str:
    with pytest.raises(CompileError) as refused:
        compile_spec(knowledge, spec)
    return refused.value.code


def _plan_code(knowledge: KnowledgeSnapshot, spec: QuerySpec, **options) -> str:
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(knowledge, spec, today_is=TODAY, **options)
    return refused.value.code


def _plan_made() -> dict[str, tuple]:
    plan_refusals()
    return MADE_BY


def test_the_specs_name_every_phase1_code_and_the_shared_ones_have_a_plan_spec():
    assert set(PHASE1_MADE) == set(refusals.PHASE1)
    assert set(PHASE1_OF_SHARED) <= refusals.SHARED
    assert set(_plan_made()) >= refusals.SHARED


@pytest.mark.parametrize("code", sorted(PHASE1_MADE))
def test_each_phase1_code_is_made_through_compile_spec(code):
    assert _phase1_code(*PHASE1_MADE[code]) == code


@pytest.mark.parametrize("code", sorted(refusals.SHARED))
def test_each_shared_code_is_made_by_both(code):
    knowledge, spec, options = _plan_made()[code]
    assert _plan_code(knowledge, spec, **options) == code
    if code in PHASE1_OF_SHARED:
        knowledge, spec = PHASE1_OF_SHARED[code]
    assert _phase1_code(knowledge, spec) == code


def _answered(spec: QuerySpec, *, run_sql=None, later=()):
    from knoria_core.query.answer import answer
    from knoria_core.query.engines import ReplayEngine

    def never(*_):
        raise AssertionError("a refused spec ran")

    return answer(
        "질문",
        SHOP,
        client=None,
        model_id="m",
        run_sql=run_sql or never,
        today=TODAY,
        engine=ReplayEngine(spec),
        later=list(later),
    )


def test_an_answer_a_compiler_refused_carries_the_code_and_its_values():
    _, ratio = PHASE1_MADE["measure.ratio_metrics"]
    found = _answered(ratio)
    assert found.refusal is not None and found.refusal.code == "measure.ratio_metrics"
    assert found.message == CompileError("measure.ratio_metrics").text
    _, unknown = PHASE1_OF_SHARED["column.unknown"]
    found = _answered(unknown)
    assert found.refusal is not None
    assert (found.refusal.code, found.refusal.params) == (
        "column.unknown",
        {"table": ORDERS, "column": "nope"},
    )


def test_the_plan_s_refusal_of_a_routed_spec_is_carried_alike(monkeypatch):
    from knoria_core.query import plan as plan_compiler
    from knoria_core.query.plan import Unsupported

    def refused(*_, **__):
        raise Unsupported("plan.unplanned", field="over")

    monkeypatch.setattr(plan_compiler, "compile_plan", refused)
    found = _answered(PER_DAY)
    assert found.refusal is not None
    assert (found.refusal.code, found.refusal.params) == ("plan.unplanned", {"field": "over"})


def test_an_answer_not_refused_by_a_compiler_carries_no_refusal():
    from knoria_core.analysis.athena import QueryFailed
    from knoria_core.query.path import Path as LaterPath
    from knoria_core.query.path import PathAnswer

    def failing(*_):
        raise QueryFailed("boom")

    # It compiled and failed to run: no compiler refused it.
    assert _answered(_asked(measures=[_amount()]), run_sql=failing).refusal is None
    # Refused, then a later path answered: the answer is that path's.
    _, ratio = PHASE1_MADE["measure.ratio_metrics"]
    later = LaterPath(
        "direct",
        lambda q, s, p: PathAnswer(status="answered", sql="SELECT 1", columns=["n"], rows=[["1"]]),
    )
    found = _answered(ratio, later=[later])
    assert found.status == "answered" and found.refusal is None


# What phase 1 says of every spec above and of the plan's coverage specs, recorded: before
# its refusals were codes (744c21bf) and now. A change of its words is a change of this
# file, seen in review.
WORDS = json.loads((Path(__file__).parent / "golden" / "refusal_words.json").read_text())


def _every_spec() -> dict[str, tuple[KnowledgeSnapshot, QuerySpec]]:
    plan = {f"plan:{c}": (k, s) for c, (k, s, _) in _plan_made().items()}
    return {
        **{f"phase1:{c}": v for c, v in PHASE1_MADE.items()},
        **{f"shared-p1:{c}": v for c, v in PHASE1_OF_SHARED.items()},
        **plan,
    }


def test_the_recorded_words_are_of_every_spec():
    assert set(WORDS) == set(_every_spec())


@pytest.mark.parametrize("key", sorted(WORDS))
def test_phase_1_says_the_words_recorded(key):
    knowledge, spec = _every_spec()[key]
    try:
        compile_spec(knowledge, spec)
        said = None
    except CompileError as error:
        said = error.text
    except Exception as error:  # phase 1 not refusing it: recorded as what it raised
        said = f"<{type(error).__name__}>"
    assert said == WORDS[key]["after"]


def test_parts_beside_a_figure_are_sent_back_and_the_second_reading_answered():
    """2026-10-05, customer-018: an answerable spec carrying parts, phase 1 reading it with
    the parts dropped and the plan raising. Both refuse it (spec.parts_answerable); the
    answer path sends it back once with the words, as any compile refusal."""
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
