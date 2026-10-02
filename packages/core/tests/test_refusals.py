"""The refusal codes' table (query/refusals.py): blocks by who keeps them, none sharing a
code, each sorted by code, the codes both compilers raise listed by name and in a block.
Each of phase 1's own codes is made by a spec through compile_spec, and each shared code
by a spec both compilers refuse with it (the plan's block: test_plan_check)."""

import ast
from datetime import date
from pathlib import Path

import pytest

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query import refusals
from knoria_core.query.compiler import compile_spec
from knoria_core.query.compiler.result import CompileError
from knoria_core.query.plan import compile_plan
from knoria_core.query.plan.errors import CODES, PlanRefusal
from knoria_core.query.spec import QuerySpec

TODAY = date(2026, 7, 30)

# Each of phase 1's own codes: the knowledge and the spec that make it, by name.
PHASE1_MADE: dict[str, tuple[KnowledgeSnapshot, QuerySpec]] = {}

# Each shared code: one spec both compilers refuse with it, by name.
SHARED_MADE: dict[str, tuple[KnowledgeSnapshot, QuerySpec]] = {}

BLOCKS = ("PLAN", "SNAPSHOT", "PHASE1")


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


def _phase1_code(knowledge: KnowledgeSnapshot, spec: QuerySpec) -> str | None:
    with pytest.raises(CompileError) as refused:
        compile_spec(knowledge, spec)
    return getattr(refused.value, "code", None)


def _plan_code(knowledge: KnowledgeSnapshot, spec: QuerySpec) -> str:
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(knowledge, spec, today_is=TODAY)
    return refused.value.code


def test_the_specs_name_every_phase1_and_shared_code():
    assert set(PHASE1_MADE) == set(refusals.PHASE1)
    assert set(SHARED_MADE) == refusals.SHARED


@pytest.mark.parametrize("code", sorted(PHASE1_MADE))
def test_each_phase1_code_is_made_through_compile_spec(code):
    assert _phase1_code(*PHASE1_MADE[code]) == code


@pytest.mark.parametrize("code", sorted(SHARED_MADE))
def test_each_shared_code_is_made_by_both(code):
    knowledge, spec = SHARED_MADE[code]
    assert (_phase1_code(knowledge, spec), _plan_code(knowledge, spec)) == (code, code)
