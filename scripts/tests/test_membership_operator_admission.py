"""Operator verification uses the deployed switch and immutable activation history."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
import deployed_commit
import identifier_migrate
import knoria_ops
import membership_activation

from application.knowledge.identifier_verification import BenchmarkCase
from application.questions.membership_writes import MembershipWritesDisabled
from application.settings import Settings
from core.query.spec import QuerySpec
from packages.application.tests.test_answer_membership_scope import membership_question


@pytest.mark.parametrize("deployed", [{}, {"KNORIA_MEMBERSHIP_WRITES": "0"}])
def test_local_or_cached_true_cannot_enable_an_operator_on_a_reader_only_release(
    monkeypatch, deployed
):
    cached = Settings(auth_mode="dev", membership_writes=True)
    monkeypatch.setenv("KNORIA_MEMBERSHIP_WRITES", "1")
    monkeypatch.setattr(deployed_commit, "deployed_env", lambda: deployed)
    monkeypatch.setattr(knoria_ops, "deployed_settings", lambda: cached)
    monkeypatch.setattr(
        membership_activation, "activated", lambda *_: pytest.fail("off needs no tag enablement")
    )
    assert not identifier_migrate.write_settings().membership_writes
    assert cached.membership_writes  # the cached object is not mutated either


def test_live_true_overrides_cached_false_only_with_a_confirmed_activation(monkeypatch):
    monkeypatch.setattr(
        deployed_commit,
        "deployed_env",
        lambda: {"KNORIA_MEMBERSHIP_WRITES": "1", "KNORIA_MEMBERSHIP_READER_VERSION": "1"},
    )
    monkeypatch.setattr(
        knoria_ops, "deployed_settings", lambda: Settings(auth_mode="dev", membership_writes=False)
    )
    monkeypatch.setattr(membership_activation, "read", lambda *_: "a" * 40)
    assert identifier_migrate.write_settings().membership_writes


@pytest.mark.parametrize("tag", ["", None])
def test_enabled_operator_refuses_missing_or_unreadable_activation_history(monkeypatch, tag):
    monkeypatch.setattr(deployed_commit, "deployed_env", lambda: {"KNORIA_MEMBERSHIP_WRITES": "1"})
    monkeypatch.setattr(
        knoria_ops, "deployed_settings", lambda: pytest.fail("unverified switch reached settings")
    )

    def read(*_):
        if tag is None:
            raise membership_activation.Unknown("origin unavailable")
        return tag

    monkeypatch.setattr(membership_activation, "read", read)
    with pytest.raises(membership_activation.Unknown):
        identifier_migrate.write_settings()


@pytest.mark.parametrize("value", ["true", "yes", "on", " 1 ", "", None])
def test_an_unidentifiable_live_write_flag_is_not_treated_as_false(monkeypatch, value):
    raw = {"KNORIA_MEMBERSHIP_READER_VERSION": "1"}
    if value is not None:
        raw["KNORIA_MEMBERSHIP_WRITES"] = value
    monkeypatch.setattr(deployed_commit, "deployed_env", lambda: raw)
    with pytest.raises(membership_activation.Unknown):
        identifier_migrate.write_settings()


@pytest.mark.parametrize(
    "marker", [None, "membership.event_time", "membership.invalid", "membership.unsupported"]
)
def test_benchmark_executor_rejects_before_compilation_and_sql(monkeypatch, marker):
    import adapters.execution.deployed_runner
    import core.query.plan

    monkeypatch.setattr(
        adapters.execution.deployed_runner,
        "deployed_runner",
        lambda *_, **__: SimpleNamespace(sql_runner=lambda *_: pytest.fail("SQL reached")),
    )
    monkeypatch.setattr(
        core.query.plan, "compile_plan", lambda *_, **__: pytest.fail("compiler reached")
    )
    spec = (
        membership_question().answer.spec
        if marker is None
        else QuerySpec(answerable=False, unsupported=marker)
    )
    execute = identifier_migrate.executor(Settings(auth_mode="dev", membership_writes=False))
    with pytest.raises(MembershipWritesDisabled):
        execute(None, BenchmarkCase(id="case", title="case", spec=spec), 1)
