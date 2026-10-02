"""The refusal codes' table (query/refusals.py): blocks by who keeps them, none sharing a
code, each sorted by code, the codes both compilers raise listed by name and in a block."""

import ast
from pathlib import Path

from knoria_core.query import refusals
from knoria_core.query.plan.errors import CODES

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
