import pytest
from pydantic import ValidationError

from application.settings import Settings


def test_cognito_mode_requires_its_configuration(monkeypatch):
    for name in ("REGION", "USER_POOL_ID", "CLIENT_ID"):
        monkeypatch.delenv(f"KNORIA_COGNITO_{name}", raising=False)
    monkeypatch.delenv("KNORIA_AUTH_MODE", raising=False)

    with pytest.raises(ValidationError, match="cognito_user_pool_id"):
        Settings()


def test_dev_mode_needs_no_cognito():
    assert Settings(auth_mode="dev").auth_mode == "dev"


def test_a_trusted_role_is_admitted_for_one_project(monkeypatch):
    monkeypatch.setenv("KNORIA_AUTH_MODE", "dev")
    monkeypatch.setenv(
        "KNORIA_TRUSTED_ROLES", "arn:aws:iam::1:role/a=project-a, arn:aws:iam::2:role/b=project-b"
    )
    assert Settings().trusted_roles == {
        "arn:aws:iam::1:role/a": "project-a",
        "arn:aws:iam::2:role/b": "project-b",
    }
    # A role named without its project admits none.
    monkeypatch.setenv("KNORIA_TRUSTED_ROLES", "arn:aws:iam::1:role/a")
    with pytest.raises(ValueError):
        Settings()


def test_the_estimate_refuses_a_question_over_the_scan_limit_athena_stops_it_at():
    from core.query.scan_estimate import QUESTION_SCAN_BUDGET_BYTES

    assert Settings(auth_mode="dev").question_scan_limit_bytes == QUESTION_SCAN_BUDGET_BYTES


def test_the_plan_switch_left_in_an_environment_is_read_as_nothing(monkeypatch):
    """Phase 1 is gone: a worker still given KNORIA_PLAN_SHADOW or
    KNORIA_PLAN_SHAPES (a value no release reads now) starts as any other."""
    monkeypatch.setenv("KNORIA_AUTH_MODE", "dev")
    monkeypatch.setenv("KNORIA_PLAN_SHADOW", "1")
    monkeypatch.setenv("KNORIA_PLAN_SHAPES", "over,everything")
    settings = Settings()
    assert not hasattr(settings, "plan") and not hasattr(settings, "plan_shapes")


def test_document_calculations_default_on_with_explicit_opt_out(monkeypatch):
    key = "KNORIA_DOCUMENT_CALCULATIONS"
    monkeypatch.delenv(key, raising=False)
    assert Settings(auth_mode="dev").document_calculations
    monkeypatch.setenv(key, "0")
    assert not Settings(auth_mode="dev").document_calculations


def test_references_are_read_by_default_with_explicit_opt_out(monkeypatch):
    key = "KNORIA_READ_REFERENCES"
    monkeypatch.delenv(key, raising=False)
    assert Settings(auth_mode="dev").read_references
    monkeypatch.setenv(key, "0")
    assert not Settings(auth_mode="dev").read_references


def test_document_bearings_default_on_with_explicit_opt_out(monkeypatch):
    key = "KNORIA_DOCUMENT_BEARINGS"
    monkeypatch.delenv(key, raising=False)
    assert Settings(auth_mode="dev").document_bearings
    monkeypatch.setenv(key, "0")
    assert not Settings(auth_mode="dev").document_bearings
