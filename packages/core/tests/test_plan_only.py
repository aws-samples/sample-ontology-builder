"""Constructs only the plan answers (query/plan_only.py, e5 2026-10-02): registered once,
each found by its detector (a later path never answers one: answer._held)."""

import sys
from pathlib import Path

import pytest

from knoria_core.query.plan_only import PlanOnly, register

sys.path.insert(0, str(Path(__file__).parent))


def test_a_construct_is_registered_once():
    with pytest.raises(ValueError, match="twice"):
        register(PlanOnly("over.inner_calendar", (), lambda spec: False))
