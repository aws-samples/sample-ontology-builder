"""Constructs only the plan answers (query/plan_only.py, e5 2026-10-02): registered once,
refused by phase 1 with their key, never switched as a shape, and no spec field left
that phase 1 reads nowhere unless it is one of them or carries no figure (I1, phase 1's)."""

import inspect
import re
import sys
import typing
from pathlib import Path

import pytest
from pydantic import BaseModel

from knoria_core.query import plan_only as registry
from knoria_core.query.compiler import CompileError, compile_spec
from knoria_core.query.plan.shadow import named_shapes
from knoria_core.query.plan_only import CONSTRUCTS, PlanOnly, plan_only, register
from knoria_core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_resolve import SHOP
from test_plan_routed import PER_DAY

COMPILER = Path(registry.__file__).parent / "compiler"
# Spec fields no compiler reads, for they carry no figure: the answer path reads them
# (what to say, what to ask back, the parts of a split question), or settle does before
# either compiler (the sense of time).
NO_FIGURE = {
    "QuerySpec.chat": "the answer's words to the person",
    "QuerySpec.unsupported": "the shape a question cannot be said in (a fall-through)",
    "QuerySpec.time_sense": "read by settle.by_sense before either compiler",
    # Found as `period` before either compiler (relative_days.resolved); a spec still
    # carrying one is refused by both ([period.relative_unresolved]).
    "RelativePeriod.relative": "resolved into period before either compiler",
    "RelativePeriod.to_month": "resolved into period before either compiler",
    "RelativePeriod.to_day": "resolved into period before either compiler",
    "Period.quote": "the words the period was read from",
    "AssumedTerm.term": "a term assumed, said in the answer",
    "AssumedTerm.meaning": "a term assumed, said in the answer",
    "AssumedTerm.refers": "a term assumed, said in the answer",
    "Clarification.kind": "asked back, not computed",
    "Clarification.term": "asked back, not computed",
    "Clarification.options": "asked back, not computed",
    "Option.description": "asked back, not computed",
    "Option.meaning": "asked back, not computed",
    "Option.refers": "asked back, not computed",
}
# Spec fields phase 1 reads through a property of the spec, not by their name.
READ_AS = {"Top.lowest": "QuerySpec.order"}


def _fields() -> list[str]:
    seen: set[type] = set()
    found: list[str] = []

    def models(t: object):
        for a in typing.get_args(t):
            yield from models(a)
        if inspect.isclass(t) and issubclass(t, BaseModel) and t.__module__.startswith("knoria"):
            yield t

    def walk(model: type[BaseModel]) -> None:
        if model in seen:
            return
        seen.add(model)
        for name, field in model.model_fields.items():
            found.append(f"{model.__name__}.{name}")
            for sub in models(field.annotation):
                walk(sub)

    walk(QuerySpec)
    return found


def test_a_spec_field_phase_1_reads_nowhere_is_plan_only_or_carries_no_figure():
    source = "\n".join(p.read_text(encoding="utf-8") for p in COMPILER.glob("*.py"))
    owned = {f for c in CONSTRUCTS.values() for f in c.fields}
    unread = {
        f
        for f in _fields()
        if not re.search(rf"\.{f.split('.')[1]}\b|[\"']{f.split('.')[1]}[\"']", source)
    }
    assert unread - owned - NO_FIGURE.keys() - READ_AS.keys() == set()
    assert READ_AS.keys() <= unread
    assert all(re.search(rf"\.{p.split('.')[1]}\b", source) for p in READ_AS.values())
    # And none listed beside it is read after all, or owned twice.
    assert NO_FIGURE.keys() <= unread | owned
    assert not owned & NO_FIGURE.keys()


def test_phase_1_refuses_a_plan_only_construct_with_its_key():
    assert plan_only(PER_DAY) == "over.inner_calendar"
    with pytest.raises(CompileError, match=r"^\[spec\.plan_only\] over\.inner_calendar"):
        compile_spec(SHOP, PER_DAY)


def test_a_plan_only_key_is_no_shape_to_switch():
    with pytest.raises(ValueError, match="plan-only"):
        named_shapes("single,over.inner_calendar")
    assert named_shapes("single") == frozenset({"single"})


def test_a_construct_is_registered_once():
    with pytest.raises(ValueError, match="twice"):
        register(PlanOnly("over.inner_calendar", (), lambda spec: False))
